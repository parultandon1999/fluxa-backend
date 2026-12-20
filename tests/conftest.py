import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def _build_sample_mp4(target: Path) -> None:
    if shutil.which("ffmpeg"):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=320x240:rate=15",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(target),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        # Fallback deterministic payload (~256 KB) when ffmpeg is absent
        target.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"\x00" * 262144))


@pytest.fixture(scope="session")
def sample_video_server(tmp_path_factory):
    media_dir = tmp_path_factory.mktemp("fluxa_media_origin")
    mp4_path = media_dir / "sample-clip.mp4"
    webm_path = media_dir / "sample-clip.webm"
    slow_path = media_dir / "slow-clip.mp4"

    _build_sample_mp4(mp4_path)
    mp4_bytes = mp4_path.read_bytes()
    webm_path.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 40960)
    # Larger padded MP4 payload for deterministic Range pause/resume verification
    slow_path.write_bytes(mp4_bytes + (b"\x00" * (1024 * 512)))

    files = {
        "/sample-clip.mp4": (mp4_path.read_bytes(), "video/mp4", 0.0),
        "/sample-clip.webm": (webm_path.read_bytes(), "video/webm", 0.0),
        "/slow-clip.mp4": (slow_path.read_bytes(), "video/mp4", 0.06),
        "/not-a-video.html": (b"<html><body>hello</body></html>", "text/html", 0.0),
    }

    range_re = re.compile(r"bytes=(\d+)-(\d*)")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_HEAD(self):
            if self.path == "/redirect-to-private":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1/internal.mp4")
                self.end_headers()
                return
            entry = files.get(self.path)
            if not entry:
                self.send_response(404)
                self.end_headers()
                return
            data, mime, _ = entry
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"test-etag-v1"')
            self.end_headers()

        def do_GET(self):
            if self.path == "/redirect-to-private":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1/internal.mp4")
                self.end_headers()
                return
            entry = files.get(self.path)
            if not entry:
                self.send_response(404)
                self.end_headers()
                return
            data, mime, chunk_delay = entry
            total = len(data)
            range_hdr = self.headers.get("Range")
            if range_hdr:
                match = range_re.fullmatch(range_hdr.strip())
                if not match:
                    self.send_response(416)
                    self.end_headers()
                    return
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else total - 1
                end = min(end, total - 1)
                if start >= total or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.end_headers()
                    return
                slice_bytes = data[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Type", mime)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(slice_bytes)))
                self.send_header("ETag", '"test-etag-v1"')
                self.end_headers()
                pos = 0
                step = 32768
                while pos < len(slice_bytes):
                    try:
                        self.wfile.write(slice_bytes[pos : pos + step])
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        return
                    pos += step
                    if chunk_delay > 0:
                        time.sleep(chunk_delay)
                return

            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(total))
            self.send_header("ETag", '"test-etag-v1"')
            self.end_headers()
            pos = 0
            step = 32768
            while pos < total:
                try:
                    self.wfile.write(data[pos : pos + step])
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                pos += step
                if chunk_delay > 0:
                    time.sleep(chunk_delay)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", len(mp4_bytes), len(slow_path.read_bytes())
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def secure_client(tmp_path):
    """Production-strict client (allow_private_urls=False) for SSRF and security tests."""
    cfg = Settings(
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'sec.db').as_posix()}",
        storage_dir=str(tmp_path / "storage"),
        allow_private_urls=False,
        enable_oembed_metadata=False,
        token_secret="test-secret-security-suite",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def local_client(tmp_path):
    """Integration client allowing loopback ONLY for the local pytest sample video server."""
    cfg = Settings(
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'int.db').as_posix()}",
        storage_dir=str(tmp_path / "storage"),
        allow_private_urls=True,
        enable_oembed_metadata=False,
        download_chunk_size_bytes=32768,
        token_secret="test-secret-integration-suite",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        yield client
