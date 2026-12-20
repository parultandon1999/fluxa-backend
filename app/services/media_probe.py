import asyncio
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class MediaProbeResult:
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    resolution: Optional[str] = None
    codec: Optional[str] = None


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def ffprobe_available() -> bool:
    return shutil.which("ffprobe") is not None


async def probe_media_file(file_path: Path) -> MediaProbeResult:
    """Inspect a local media file with ffprobe using safe exec args (never shell=True)."""
    if not ffprobe_available() or not file_path.exists():
        return MediaProbeResult()

    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode != 0 or not stdout:
            return MediaProbeResult()
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except Exception:
        return MediaProbeResult()

    fmt = data.get("format") or {}
    duration: Optional[float] = None
    try:
        if fmt.get("duration") is not None:
            duration = round(float(fmt["duration"]), 2)
    except (ValueError, TypeError):
        duration = None

    width: Optional[int] = None
    height: Optional[int] = None
    codec: Optional[str] = None
    for stream in data.get("streams") or []:
        if stream.get("codec_type") == "video":
            w = stream.get("width")
            h = stream.get("height")
            if isinstance(w, int) and w > 0:
                width = w
            if isinstance(h, int) and h > 0:
                height = h
            codec_raw = stream.get("codec_name")
            if isinstance(codec_raw, str) and codec_raw:
                codec = codec_raw
            break

    resolution = f"{width}x{height}" if width and height else None
    return MediaProbeResult(
        duration_seconds=duration,
        width=width,
        height=height,
        resolution=resolution,
        codec=codec,
    )


async def generate_thumbnail(
    video_path: Path,
    output_path: Path,
    duration_seconds: Optional[float] = None,
) -> bool:
    """Extract a single JPEG frame from a downloaded video using ffmpeg."""
    if not ffmpeg_available() or not video_path.exists():
        return False

    seek_sec = 0.0
    if duration_seconds and duration_seconds > 2.0:
        seek_sec = min(1.0, duration_seconds * 0.15)

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{seek_sec:.2f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        "scale=480:-2",
        "-q:v",
        "4",
        str(output_path),
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.communicate(), timeout=20.0)
        return proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0
    except Exception:
        if output_path.exists():
            try:
                output_path.unlink()
            except OSError:
                pass
        return False


async def ensure_browser_playable_mp4(
    input_path: Path,
    probe: MediaProbeResult,
) -> Path:
    """Remux or transcode incompatible containers/codecs (e.g. avi/flv/ts/hevc) into H.264+AAC MP4."""
    if not ffmpeg_available() or not input_path.exists():
        return input_path

    ext = input_path.suffix.lstrip(".").lower()
    codec = (probe.codec or "").lower()
    needs_transcode = codec not in ("", "h264", "avc1", "vp8", "vp9", "av1")
    needs_remux = ext in ("avi", "flv", "ts", "mkv", "mov") and not needs_transcode

    if not needs_transcode and not needs_remux:
        return input_path

    target = input_path.with_suffix(".browser.mp4")
    if needs_transcode:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(target),
        ]
    else:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(target),
        ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.communicate(), timeout=180.0)
        if proc.returncode == 0 and target.exists() and target.stat().st_size > 0:
            final_mp4 = input_path.with_suffix(".mp4")
            if final_mp4 != input_path and input_path.exists():
                input_path.unlink()
            target.replace(final_mp4)
            return final_mp4
    except Exception:
        pass

    if target.exists():
        try:
            target.unlink()
        except OSError:
            pass
    return input_path
