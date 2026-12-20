from datetime import datetime
from pathlib import Path
from typing import Optional

from app.core.security import sanitize_filename


def format_download_filename(
    template: str,
    title: str,
    platform_id: str,
    quality_label: str,
    ext: str,
    now: Optional[datetime] = None,
) -> str:
    safe_title = sanitize_filename(title, fallback="video", max_len=90)
    safe_platform = sanitize_filename(platform_id, fallback="media", max_len=24)
    safe_quality = sanitize_filename(quality_label.lower(), fallback="original", max_len=20)
    date_str = (now or datetime.utcnow()).strftime("%Y%m%d")

    rendered = template
    rendered = rendered.replace("{title}", safe_title)
    rendered = rendered.replace("{platform}", safe_platform)
    rendered = rendered.replace("{quality}", safe_quality)
    rendered = rendered.replace("{date}", date_str)
    base = sanitize_filename(rendered, fallback=safe_title, max_len=110)

    clean_ext = ext.lstrip(".").lower()
    if clean_ext not in ("mp4", "webm", "m4v", "mov", "mkv", "mp3", "m4a"):
        clean_ext = "mp4"

    # Prevent duplicate extension
    if base.lower().endswith(f".{clean_ext}"):
        return base
    return f"{base}.{clean_ext}"


def title_from_url_path(path: str, fallback: str = "Untitled video") -> str:
    raw_name = Path(path).stem
    if not raw_name or raw_name in ("/", "."):
        return fallback
    pretty = raw_name.replace("-", " ").replace("_", " ").strip()
    return pretty[:120] if pretty else fallback
