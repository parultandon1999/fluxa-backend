import time


def _wait_completed(client, job_id: str, timeout: float = 12.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/downloads/{job_id}").json()
        if job["status"] == "completed":
            return job
        if job["status"] == "failed":
            raise AssertionError(f"Download failed unexpectedly: {job}")
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for completion")


def test_library_stream_rename_delete_history_analytics_settings(local_client, sample_video_server):
    base_url, mp4_size, _ = sample_video_server

    # Verify empty analytics first (zero fake stats!)
    empty_analytics = local_client.get("/api/v1/analytics").json()
    assert empty_analytics["total_downloads"] == 0
    assert empty_analytics["successful_downloads"] == 0
    assert empty_analytics["total_bytes_downloaded"] == 0
    assert empty_analytics["average_speed_bytes_per_sec"] is None

    # Update settings
    updated = local_client.put(
        "/api/v1/settings",
        json={
            "max_concurrent_downloads": 2,
            "default_quality": "720p",
            "filename_format": "{platform}_{title}",
            "auto_retry": False,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["max_concurrent_downloads"] == 2
    assert updated.json()["filename_format"] == "{platform}_{title}"

    # Download real MP4
    job_id = local_client.post(
        "/api/v1/downloads",
        json={"url": f"{base_url}/sample-clip.mp4"},
    ).json()["id"]
    job = _wait_completed(local_client, job_id)
    lib_id = job["library_item_id"]
    assert lib_id

    # Library listing
    lib = local_client.get("/api/v1/library?sort=size&order=desc").json()
    assert lib["total"] == 1
    assert lib["total_size_bytes"] == mp4_size
    item = lib["items"][0]
    assert item["id"] == lib_id
    assert item["filename"].startswith("direct_mp4_")

    # HTTP Range streaming (206 Partial Content) for HTML5 video player seeking
    stream_resp = local_client.get(
        f"/api/v1/library/{lib_id}/stream",
        headers={"Range": "bytes=0-1023"},
    )
    assert stream_resp.status_code == 206
    assert len(stream_resp.content) == 1024
    assert stream_resp.headers["Accept-Ranges"] == "bytes"
    assert stream_resp.headers["Content-Range"].startswith(f"bytes 0-1023/{mp4_size}")

    # Thumbnail served if ffmpeg extracted it
    if item["thumbnail_available"]:
        thumb = local_client.get(f"/api/v1/library/{lib_id}/thumbnail")
        assert thumb.status_code == 200
        assert thumb.headers["content-type"].startswith("image/jpeg")

    # Rename
    renamed = local_client.patch(f"/api/v1/library/{lib_id}", json={"title": "My Renamed Clip"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "My Renamed Clip"
    assert renamed.json()["filename"] == "My Renamed Clip.mp4"

    # Real analytics updated
    analytics = local_client.get("/api/v1/analytics").json()
    assert analytics["total_downloads"] == 1
    assert analytics["successful_downloads"] == 1
    assert analytics["total_bytes_downloaded"] == mp4_size
    assert analytics["average_speed_bytes_per_sec"] is not None

    # History populated & clearable without deleting library file
    history = local_client.get("/api/v1/history").json()
    assert history["total"] == 1
    assert history["items"][0]["status"] == "completed"
    cleared = local_client.delete("/api/v1/history").json()
    assert cleared["affected_count"] == 1
    assert local_client.get("/api/v1/history").json()["total"] == 0

    # Delete library file
    del_resp = local_client.delete(f"/api/v1/library/{lib_id}")
    assert del_resp.status_code == 204
    assert local_client.get("/api/v1/library").json()["total"] == 0
