import re
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class DetectedPlatform:
    id: str
    name: str
    recognized: bool


_HOST_RULES = [
    ("youtube", "YouTube", re.compile(r"(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$", re.I)),
    ("instagram", "Instagram", re.compile(r"(^|\.)(instagram\.com|instagr\.am)$", re.I)),
    ("facebook", "Facebook", re.compile(r"(^|\.)(facebook\.com|fb\.watch|fb\.com)$", re.I)),
    ("tiktok", "TikTok", re.compile(r"(^|\.)tiktok\.com$", re.I)),
    ("x", "X", re.compile(r"(^|\.)(x\.com|twitter\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com)$", re.I)),
    ("vimeo", "Vimeo", re.compile(r"(^|\.)vimeo\.com$", re.I)),
    ("reddit", "Reddit", re.compile(r"(^|\.)(reddit\.com|redd\.it|v\.redd\.it)$", re.I)),
    ("twitch", "Twitch", re.compile(r"(^|\.)twitch\.tv$", re.I)),
]

# Additional popular yt-dlp hosts mapped to readable display names (routed directly to yt-dlp)
_EXTRA_YTDLP_HOSTS = [
    ("Dailymotion", re.compile(r"(^|\.)(dailymotion\.com|dai\.ly)$", re.I)),
    ("SoundCloud", re.compile(r"(^|\.)(soundcloud\.com|on\.soundcloud\.com)$", re.I)),
    ("Bilibili", re.compile(r"(^|\.)(bilibili\.com|b23\.tv)$", re.I)),
    ("Streamable", re.compile(r"(^|\.)streamable\.com$", re.I)),
    ("Rumble", re.compile(r"(^|\.)rumble\.com$", re.I)),
    ("Pinterest", re.compile(r"(^|\.)(pinterest\.com|pin\.it)$", re.I)),
    ("Threads", re.compile(r"(^|\.)threads\.(net|com)$", re.I)),
    ("Kick", re.compile(r"(^|\.)kick\.com$", re.I)),
    ("Imgur", re.compile(r"(^|\.)imgur\.com$", re.I)),
    ("Tumblr", re.compile(r"(^|\.)tumblr\.com$", re.I)),
    ("TED", re.compile(r"(^|\.)ted\.com$", re.I)),
    ("Archive.org", re.compile(r"(^|\.)archive\.org$", re.I)),
    ("Loom", re.compile(r"(^|\.)loom\.com$", re.I)),
    ("VK", re.compile(r"(^|\.)vk\.com$", re.I)),
    ("Bandcamp", re.compile(r"(^|\.)bandcamp\.com$", re.I)),
    ("BitChute", re.compile(r"(^|\.)bitchute\.com$", re.I)),
]


def detect_platform(url: str) -> DetectedPlatform:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()

    if path.endswith(".mp4") or path.endswith(".m4v"):
        return DetectedPlatform(id="direct_mp4", name="Direct MP4", recognized=True)
    if path.endswith(".webm"):
        return DetectedPlatform(id="direct_webm", name="Direct WebM", recognized=True)

    for platform_id, name, regex in _HOST_RULES:
        if regex.search(host):
            return DetectedPlatform(id=platform_id, name=name, recognized=True)

    for name, regex in _EXTRA_YTDLP_HOSTS:
        if regex.search(host):
            return DetectedPlatform(id="unknown", name=name, recognized=True)

    return DetectedPlatform(id="unknown", name=host.removeprefix("www.") or "Unknown", recognized=False)
