import os
import time
from pathlib import Path

from app.core.config import Settings
from app.services.platforms.ytdlp_provider import (
    _build_quality_options,
    _extract_subtitles,
    is_playlist_url,
)
from app.services.storage import StorageService


def test_health_exposes_runtime_diagnostics(secure_client):
    resp = secure_client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["python_version"]
    assert body["ytdlp_available"] is True
    assert body["ytdlp_version"]
    assert body["ytdlp_extractors_working"] >= 1000
    assert body["ytdlp_extractors_total"] >= body["ytdlp_extractors_working"]


def test_audio_only_platform_returns_audio_options_only():
    cfg = Settings(token_secret="test-secret-audio")
    info = {
        "duration": 180.0,
        "ext": "m4a",
        "vcodec": "none",
        "formats": [
            {
                "format_id": "http_mp3_128",
                "ext": "mp3",
                "vcodec": "none",
                "acodec": "mp3",
                "abr": 128,
            },
        ],
    }
    qualities, res, w, h, fmt, size = _build_quality_options(
        info, "https://soundcloud.com/artist/track", "unknown", "SoundCloud", "Track", None, cfg
    )
    assert len(qualities) > 0
    assert all(q.kind == "audio" for q in qualities)
    assert res is None
    assert fmt in ("mp3", "m4a")


def test_unicode_filename_streaming_and_download(local_client, sample_video_server):
    base_url, mp4_size, _ = sample_video_server
    job_id = local_client.post(
        "/api/v1/downloads",
        json={"url": f"{base_url}/sample-clip.mp4"},
    ).json()["id"]

    deadline = time.monotonic() + 10.0
    lib_id = None
    while time.monotonic() < deadline:
        j = local_client.get(f"/api/v1/downloads/{job_id}").json()
        if j["status"] == "completed":
            lib_id = j["library_item_id"]
            break
        time.sleep(0.1)
    assert lib_id

    # Rename with Hindi Unicode characters and emoji (previously crashed with HTTP 500!)
    renamed = local_client.patch(
        f"/api/v1/library/{lib_id}",
        json={"title": "सीतामढ़ी जिला 🇮🇳 test"},
    )
    assert renamed.status_code == 200

    stream = local_client.get(
        f"/api/v1/library/{lib_id}/stream",
        headers={"Range": "bytes=0-1023"},
    )
    assert stream.status_code == 206
    assert "filename*=UTF-8''" in stream.headers["content-disposition"]
    assert len(stream.content) == 1024

    dl = local_client.get(f"/api/v1/library/{lib_id}/stream?download=1")
    assert dl.status_code == 200
    assert len(dl.content) == mp4_size
    assert dl.headers["content-disposition"].startswith("attachment;")


def test_playlist_url_detection():
    assert is_playlist_url("https://www.youtube.com/playlist?list=PL123456789") is True
    assert is_playlist_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is False


def test_audio_options_and_subtitles_extraction():
    cfg = Settings(token_secret="test-secret-enh")
    info = {
        "duration": 120.0,
        "formats": [
            {
                "format_id": "137",
                "ext": "mp4",
                "vcodec": "avc1.640028",
                "acodec": "none",
                "width": 1920,
                "height": 1080,
                "filesize": 12_000_000,
                "tbr": 800,
            },
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128,
                "filesize": 2_000_000,
            },
        ],
        "subtitles": {"en": [{"ext": "vtt"}], "hi": [{"ext": "vtt"}]},
        "automatic_captions": {"es": [{"ext": "vtt"}]},
    }
    qualities, res, w, h, fmt, size = _build_quality_options(
        info, "https://youtube.com/watch?v=abc", "youtube", "YouTube", "Demo", None, cfg
    )
    video_q = [q for q in qualities if q.kind == "video"]
    audio_q = [q for q in qualities if q.kind == "audio"]
    assert len(video_q) >= 1 and video_q[0].label == "1080p"
    assert any(q.format == "mp3" for q in audio_q)
    assert any(q.format == "m4a" for q in audio_q)
    assert res == "1920x1080"
    assert fmt == "mp4"
    assert size == 14_000_000

    subs = _extract_subtitles(info)
    assert any(s.lang == "en" and not s.is_auto for s in subs)
    assert any(s.lang == "hi" and not s.is_auto for s in subs)
    assert any(s.lang == "es" and s.is_auto for s in subs)


def test_orphaned_temp_cleanup(tmp_path: Path):
    cfg = Settings(storage_dir=str(tmp_path / "storage"))
    storage = StorageService(cfg)
    old_orphan = cfg.tmp_path / "old-job.f137.mp4.part"
    active_file = cfg.tmp_path / "active-job.f137.mp4.part"
    old_orphan.write_bytes(b"123")
    active_file.write_bytes(b"456")

    ancient = time.time() - (48 * 3600)
    os.utime(old_orphan, (ancient, ancient))
    os.utime(active_file, (ancient, ancient))

    removed = storage.cleanup_orphaned_temp_files({"active-job"}, ttl_hours=24)
    assert removed == 1
    assert not old_orphan.exists()
    assert active_file.exists()


def test_library_bulk_delete_and_batch_validation(local_client, sample_video_server):
    base_url, _, _ = sample_video_server
    batch = local_client.post(
        "/api/v1/downloads/batch",
        json={"urls": [f"{base_url}/sample-clip.mp4", "not-a-valid-url"]},
    )
    assert batch.status_code == 201
    bdata = batch.json()
    assert len(bdata["created"]) == 1
    assert len(bdata["failed"]) == 1

    job_id = bdata["created"][0]["id"]
    deadline = time.monotonic() + 10.0
    lib_id = None
    while time.monotonic() < deadline:
        j = local_client.get(f"/api/v1/downloads/{job_id}").json()
        if j["status"] == "completed":
            lib_id = j["library_item_id"]
            break
        time.sleep(0.1)
    assert lib_id

    del_resp = local_client.post("/api/v1/library/bulk/delete", json={"ids": [lib_id]})
    assert del_resp.status_code == 200
    assert del_resp.json()["affected_count"] == 1
    assert local_client.get("/api/v1/library").json()["total"] == 0
