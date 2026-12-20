from pathlib import Path

import pytest

from app.core.errors import FluxaError
from app.core.security import ensure_safe_child, sanitize_filename


@pytest.mark.parametrize(
    "bad_url,expected_status,expected_code",
    [
        ("http://127.0.0.1/video.mp4", 403, "SSRF_BLOCKED"),
        ("http://localhost/video.mp4", 403, "SSRF_BLOCKED"),
        ("http://169.254.169.254/latest/meta-data/", 403, "SSRF_BLOCKED"),
        ("http://10.0.0.1/secret.mp4", 403, "SSRF_BLOCKED"),
        ("http://192.168.1.50/cam.mp4", 403, "SSRF_BLOCKED"),
        ("http://[::1]/video.mp4", 403, "SSRF_BLOCKED"),
        ("http://[::ffff:127.0.0.1]/video.mp4", 403, "SSRF_BLOCKED"),
        ("file:///etc/passwd", 400, "INVALID_URL"),
        ("javascript:alert(1)", 400, "INVALID_URL"),
        ("https://user:secret@example.com/v.mp4", 400, "INVALID_URL"),
        ("not-a-url", 400, "INVALID_URL"),
    ],
)
def test_ssrf_and_url_validation(secure_client, bad_url, expected_status, expected_code):
    resp = secure_client.post("/api/v1/analyze", json={"url": bad_url})
    assert resp.status_code == expected_status
    body = resp.json()
    assert body["error"]["code"] == expected_code
    assert body["error"]["recovery"]


def test_security_headers_present(secure_client):
    resp = secure_client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert resp.headers["X-Request-ID"].startswith("req_")


def test_filename_sanitization_and_path_traversal(tmp_path: Path):
    assert ".." not in sanitize_filename("../../etc/passwd")
    assert sanitize_filename("CON") == "media_CON"
    assert sanitize_filename('bad<>:"/\\|?*name') == "bad_name"

    base = tmp_path / "library"
    base.mkdir()
    with pytest.raises(FluxaError) as exc_info:
        ensure_safe_child(base, "../escape.mp4")
    assert exc_info.value.code == "INVALID_PATH"
