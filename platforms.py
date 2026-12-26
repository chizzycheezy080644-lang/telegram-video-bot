"""Detect which platform a URL belongs to."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

# (platform name, tuple of domain suffixes)
_PLATFORM_DOMAINS: list[tuple[str, tuple[str, ...]]] = [
    ("YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com", "youtubekids.com")),
    ("TikTok", ("tiktok.com",)),
    ("Instagram", ("instagram.com", "instagr.am")),
    ("Facebook", ("facebook.com", "fb.watch", "fb.com")),
    ("X (Twitter)", ("twitter.com", "x.com", "t.co", "vxtwitter.com", "fxtwitter.com")),
    ("Reddit", ("reddit.com", "redd.it")),
    ("Vimeo", ("vimeo.com",)),
    ("Dailymotion", ("dailymotion.com", "dai.ly")),
    ("Pinterest", ("pinterest.com", "pin.it", "pinimg.com")),
    ("Twitch", ("twitch.tv",)),
    ("SoundCloud", ("soundcloud.com",)),
    ("Streamable", ("streamable.com",)),
    ("Tumblr", ("tumblr.com",)),
    ("LinkedIn", ("linkedin.com",)),
    ("Snapchat", ("snapchat.com",)),
    ("Bilibili", ("bilibili.com", "b23.tv")),
    ("Rumble", ("rumble.com",)),
    ("Odysee", ("odysee.com",)),
    ("Imgur", ("imgur.com",)),
    ("Threads", ("threads.net", "threads.com")),
]

_DIRECT_EXTENSIONS = (
    ".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".flv", ".wmv", ".3gp", ".mpg", ".mpeg",
    ".ts", ".m3u8", ".mpd", ".ogv",
)

_PINTEREST_RE = re.compile(r"(^|\.)pinterest\.[a-z.]+")


def _host_matches(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith("." + suffix)


def detect_platform(url: str) -> str:
    """Return a human-friendly platform name for a URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "Unknown"
    host = (parts.hostname or "").lower().rstrip(".")
    path = parts.path or ""

    for name, suffixes in _PLATFORM_DOMAINS:
        if any(_host_matches(host, s) for s in suffixes):
            if name == "YouTube" and ("/shorts/" in path or host.startswith("shorts.")):
                return "YouTube Shorts"
            return name

    if _PINTEREST_RE.search(host):
        return "Pinterest"

    if path.lower().endswith(_DIRECT_EXTENSIONS):
        return "Direct video link"

    return "Other website"
