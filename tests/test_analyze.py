import pytest

from app.services.platforms.detector import detect_platform


@pytest.mark.parametrize(
    "url,expected_id,expected_name",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube", "YouTube"),
        ("https://youtu.be/dQw4w9WgXcQ", "youtube", "YouTube"),
        ("https://www.instagram.com/reel/abc123/", "instagram", "Instagram"),
        ("https://www.facebook.com/watch/?v=123456", "facebook", "Facebook"),
        ("https://www.tiktok.com/@user/video/123456", "tiktok", "TikTok"),
        ("https://x.com/user/status/123456", "x", "X"),
        ("https://vimeo.com/123456789", "vimeo", "Vimeo"),
        ("https://www.reddit.com/r/videos/comments/abc/test/", "reddit", "Reddit"),
        ("https://www.twitch.tv/videos/123456", "twitch", "Twitch"),
        ("https://cdn.example.com/movie.mp4", "direct_mp4", "Direct MP4"),
        ("https://cdn.example.com/movie.webm", "direct_webm", "Direct WebM"),
    ],
)
def test_platform_detector_all_10_targets(url, expected_id, expected_name):
    result = detect_platform(url)
    assert result.id == expected_id
    assert result.name == expected_name
    assert result.recognized is True


def test_analyze_direct_mp4_and_webm(local_client, sample_video_server):
    base_url, mp4_size, _ = sample_video_server

    mp4_resp = local_client.post("/api/v1/analyze", json={"url": f"{base_url}/sample-clip.mp4"})
    assert mp4_resp.status_code == 200
    data = mp4_resp.json()
    assert data["platform"]["id"] == "direct_mp4"
    assert data["downloadable"] is True
    assert data["availability_status"] == "available"
    assert data["accept_ranges"] is True
    assert data["file_size_bytes"] == mp4_size
    assert len(data["qualities"]) == 1
    assert data["qualities"][0]["download_token"]

    webm_resp = local_client.post("/api/v1/analyze", json={"url": f"{base_url}/sample-clip.webm"})
    assert webm_resp.status_code == 200
    wdata = webm_resp.json()
    assert wdata["platform"]["id"] == "direct_webm"
    assert wdata["downloadable"] is True


def test_analyze_non_video_html_is_unsupported(local_client, sample_video_server):
    base_url, _, _ = sample_video_server
    resp = local_client.post("/api/v1/analyze", json={"url": f"{base_url}/not-a-video.html"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["downloadable"] is False
    assert body["availability_status"] == "unsupported"
    assert body["qualities"] == []


def test_analyze_social_platform_is_honestly_restricted(secure_client):
    # With enable_oembed_metadata=False in secure_client, public host check still runs.
    # Test directly against restricted providers via unit test to avoid external DNS dependency.
    import asyncio
    from app.core.config import Settings
    from app.services.platforms.social import build_social_providers
    from app.services.platforms.youtube import YouTubeProvider

    cfg = Settings(enable_oembed_metadata=False)
    yt = asyncio.run(YouTubeProvider().analyze("https://www.youtube.com/watch?v=dQw4w9WgXcQ", cfg))
    assert yt.downloadable is False
    assert yt.availability_status == "restricted"
    assert yt.qualities == []

    ig = asyncio.run(build_social_providers()["instagram"].analyze("https://instagram.com/reel/xyz", cfg))
    assert ig.downloadable is False
    assert ig.availability_status == "restricted"
    assert "never bypasses" in ig.availability_message.lower()
