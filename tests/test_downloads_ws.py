import time


def _wait_for_status(client, job_id: str, targets: set[str], timeout: float = 12.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/v1/downloads/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in targets:
            return last
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not reach {targets}; last={last}")


def test_full_download_with_websocket_events(local_client, sample_video_server):
    base_url, mp4_size, _ = sample_video_server

    analysis = local_client.post("/api/v1/analyze", json={"url": f"{base_url}/sample-clip.mp4"}).json()
    token = analysis["qualities"][0]["download_token"]

    events: list[str] = []
    with local_client.websocket_connect("/api/v1/ws/downloads") as ws:
        ready = ws.receive_json()
        assert ready["event"] == "connection.ready"
        ws.send_text("ping")
        assert ws.receive_text() == "pong"

        create = local_client.post(
            "/api/v1/downloads",
            json={"url": f"{base_url}/sample-clip.mp4", "quality_id": "original", "download_token": token},
        )
        assert create.status_code == 201
        job = create.json()
        job_id = job["id"]

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            msg = ws.receive_json()
            events.append(msg["event"])
            if msg["event"] == "job.completed" and msg["payload"]["id"] == job_id:
                assert msg["payload"]["progress_percent"] == 100.0
                assert msg["payload"]["bytes_downloaded"] == mp4_size
                assert msg["payload"]["library_item_id"]
                break

    assert "job.created" in events
    assert "job.completed" in events

    finished = local_client.get(f"/api/v1/downloads/{job_id}").json()
    assert finished["status"] == "completed"
    assert finished["bytes_downloaded"] == mp4_size


def test_pause_resume_via_range_and_priority(local_client, sample_video_server):
    base_url, _, slow_size = sample_video_server

    create = local_client.post(
        "/api/v1/downloads",
        json={"url": f"{base_url}/slow-clip.mp4", "priority": 5},
    )
    assert create.status_code == 201
    job_id = create.json()["id"]

    # Wait until actively downloading then pause
    _wait_for_status(local_client, job_id, {"downloading", "completed"}, timeout=5.0)
    pause_resp = local_client.post(f"/api/v1/downloads/{job_id}/pause")
    if pause_resp.status_code == 200:
        paused = pause_resp.json()
        assert paused["status"] == "paused"
        assert paused["bytes_downloaded"] <= slow_size

        # Adjust priority while paused
        prio = local_client.patch(f"/api/v1/downloads/{job_id}/priority", json={"priority": 50})
        assert prio.status_code == 200
        assert prio.json()["priority"] == 50

        # Resume and wait for completion
        resume_resp = local_client.post(f"/api/v1/downloads/{job_id}/resume")
        assert resume_resp.status_code == 200
        assert resume_resp.json()["status"] == "queued"

    done = _wait_for_status(local_client, job_id, {"completed"}, timeout=15.0)
    assert done["bytes_downloaded"] == slow_size
    assert done["progress_percent"] == 100.0
