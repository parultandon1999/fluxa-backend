import shutil
import time
from pathlib import Path
from typing import Set

from app.core.config import Settings
from app.core.security import ensure_safe_child


class StorageService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.ensure_directories()

    def ensure_directories(self) -> None:
        self.settings.storage_path.mkdir(parents=True, exist_ok=True)
        self.settings.tmp_path.mkdir(parents=True, exist_ok=True)
        self.settings.library_path.mkdir(parents=True, exist_ok=True)
        self.settings.thumbnails_path.mkdir(parents=True, exist_ok=True)
        self.settings.subtitles_path.mkdir(parents=True, exist_ok=True)

    def part_file_path(self, job_id: str) -> Path:
        return ensure_safe_child(self.settings.tmp_path, f"{job_id}.part")

    def library_file_path(self, stored_name: str) -> Path:
        return ensure_safe_child(self.settings.library_path, stored_name)

    def thumbnail_file_path(self, thumbnail_name: str) -> Path:
        return ensure_safe_child(self.settings.thumbnails_path, thumbnail_name)

    def subtitle_file_path(self, subtitle_name: str) -> Path:
        return ensure_safe_child(self.settings.subtitles_path, subtitle_name)

    def remove_file(self, path: Path) -> None:
        try:
            if path.exists() and path.is_file():
                path.unlink()
        except OSError:
            pass

    def remove_job_temp_files(self, job_id: str) -> None:
        """Remove all temporary .part, .ytdl, subtitle, and fragment files belonging to a job."""
        tmp_dir = self.settings.tmp_path
        if not tmp_dir.exists():
            return
        prefix = f"{job_id}."
        for entry in tmp_dir.iterdir():
            if entry.is_file() and entry.name.startswith(prefix):
                self.remove_file(entry)

    def find_ytdlp_output_file(self, job_id: str) -> Path | None:
        """Find the completed output media file produced by yt-dlp for a job."""
        tmp_dir = self.settings.tmp_path
        if not tmp_dir.exists():
            return None
        prefix = f"{job_id}."
        candidates = [
            entry
            for entry in tmp_dir.iterdir()
            if entry.is_file()
            and entry.name.startswith(prefix)
            and not entry.name.endswith((".part", ".ytdl", ".temp", ".vtt", ".srt", ".ass", ".ttml"))
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
        return candidates[0]

    def find_ytdlp_subtitle_file(self, job_id: str) -> Path | None:
        """Find the downloaded .vtt/.srt subtitle file produced by yt-dlp for a job."""
        tmp_dir = self.settings.tmp_path
        if not tmp_dir.exists():
            return None
        prefix = f"{job_id}."
        candidates = [
            entry
            for entry in tmp_dir.iterdir()
            if entry.is_file()
            and entry.name.startswith(prefix)
            and entry.name.lower().endswith((".vtt", ".srt"))
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda p: (0 if p.name.lower().endswith(".vtt") else 1, -p.stat().st_size))
        return candidates[0]

    def cleanup_orphaned_temp_files(self, active_job_ids: Set[str], ttl_hours: int = 24) -> int:
        """Remove temp files older than ttl_hours that don't belong to any active/paused/queued job."""
        tmp_dir = self.settings.tmp_path
        if not tmp_dir.exists():
            return 0
        cutoff = time.time() - max(1, ttl_hours) * 3600
        removed = 0
        for entry in tmp_dir.iterdir():
            if not entry.is_file():
                continue
            job_id = entry.name.split(".", 1)[0]
            if job_id in active_job_ids:
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    entry.unlink()
                    removed += 1
            except OSError:
                continue
        return removed

    def job_temp_bytes(self, job_id: str) -> int:
        tmp_dir = self.settings.tmp_path
        if not tmp_dir.exists():
            return 0
        prefix = f"{job_id}."
        total = 0
        for entry in tmp_dir.iterdir():
            if entry.is_file() and entry.name.startswith(prefix):
                try:
                    total += entry.stat().st_size
                except OSError:
                    pass
        return total

    def move_to_library(self, part_path: Path, stored_name: str) -> Path:
        dest = self.library_file_path(stored_name)
        shutil.move(str(part_path), str(dest))
        return dest

    def directory_size_bytes(self, directory: Path) -> int:
        total = 0
        if not directory.exists():
            return 0
        for item in directory.iterdir():
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
        return total

    def total_managed_bytes(self) -> int:
        return (
            self.directory_size_bytes(self.settings.library_path)
            + self.directory_size_bytes(self.settings.tmp_path)
        )
