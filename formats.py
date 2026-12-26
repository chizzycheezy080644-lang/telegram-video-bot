"""Build the list of download options (qualities / audio) from yt-dlp metadata."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# (key, target resolution, label). Resolution is the shorter side of the video,
# so vertical videos (e.g. 1080x1920 Shorts) are classified as 1080p.
QUALITY_LEVELS: list[tuple[str, int, str]] = [
    ("360", 360, "360p"),
    ("480", 480, "480p"),
    ("720", 720, "720p"),
    ("1080", 1080, "1080p"),
    ("2160", 2160, "4K"),
]

_STORYBOARD_PROTOCOLS = {"mhtml"}


@dataclass(frozen=True)
class DownloadOption:
    key: str                 # used in callback data, e.g. "720", "best", "mp3", "m4a"
    label: str               # button text
    kind: str                # "video" or "audio"
    target: int | None       # target resolution for video options
    estimated_size: int | None = None  # bytes, if known


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_storyboard(fmt: dict[str, Any]) -> bool:
    return (
        fmt.get("protocol") in _STORYBOARD_PROTOCOLS
        or fmt.get("ext") == "mhtml"
        or str(fmt.get("format_note", "")).lower() == "storyboard"
    )


def has_video(fmt: dict[str, Any]) -> bool:
    if is_storyboard(fmt) or fmt.get("has_drm"):
        return False
    vcodec = fmt.get("vcodec")
    if vcodec == "none":
        return False
    if vcodec is None:
        # Codec unknown: treat as audio-only only if it clearly looks like audio.
        if fmt.get("acodec") not in (None, "none") and not fmt.get("height") and not fmt.get("width"):
            return False
        if fmt.get("video_ext") == "none":
            return False
    return True


def has_audio(fmt: dict[str, Any]) -> bool:
    if is_storyboard(fmt) or fmt.get("has_drm"):
        return False
    acodec = fmt.get("acodec")
    if acodec == "none":
        return False
    if acodec is None:
        # Unknown: audio-only formats usually have no height.
        return fmt.get("vcodec") == "none" or fmt.get("audio_ext", "none") != "none" or not fmt.get("height")
    return True


def is_audio_only(fmt: dict[str, Any]) -> bool:
    return has_audio(fmt) and not has_video(fmt)


def resolution_of(fmt: dict[str, Any]) -> int | None:
    """Shorter side of the video, or None if unknown."""
    w = _num(fmt.get("width"))
    h = _num(fmt.get("height"))
    dims = [int(d) for d in (w, h) if d and d > 0]
    if dims:
        return min(dims)
    note = str(fmt.get("format_note") or "")
    if note.endswith("p") and note[:-1].isdigit():
        return int(note[:-1])
    return None


def filesize_of(fmt: dict[str, Any] | None) -> int | None:
    if not fmt:
        return None
    for key in ("filesize", "filesize_approx"):
        size = _num(fmt.get(key))
        if size and size > 0:
            return int(size)
    tbr = _num(fmt.get("tbr")) or ((_num(fmt.get("vbr")) or 0) + (_num(fmt.get("abr")) or 0))
    duration = _num(fmt.get("_duration"))
    if tbr and duration:
        return int(tbr * 1000 / 8 * duration)
    return None


def _video_formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    duration = info.get("duration")
    formats = []
    for fmt in info.get("formats") or []:
        if has_video(fmt):
            fmt = dict(fmt)
            fmt.setdefault("_duration", duration)
            formats.append(fmt)
    if not formats and not info.get("formats") and info.get("url"):
        # Some extractors return a single direct URL without a formats list.
        formats.append(dict(info))
    return formats


def _audio_formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    duration = info.get("duration")
    result = []
    for fmt in info.get("formats") or []:
        if has_audio(fmt):
            fmt = dict(fmt)
            fmt.setdefault("_duration", duration)
            result.append(fmt)
    return result


def _is_h264(fmt: dict[str, Any]) -> bool:
    return str(fmt.get("vcodec") or "").startswith(("avc1", "h264"))


def _quality_score(fmt: dict[str, Any]) -> tuple:
    """Rank formats the same way the downloader's format selector prefers them."""
    res = resolution_of(fmt) or 0
    h264_mp4 = _is_h264(fmt) and fmt.get("ext") == "mp4"
    mp4 = fmt.get("ext") == "mp4"
    direct = fmt.get("protocol") in ("https", "http")
    tbr = _num(fmt.get("tbr")) or 0
    return (res, h264_mp4, mp4, direct, tbr)


def pick_video_format(info: dict[str, Any], target: int | None) -> dict[str, Any] | None:
    """Best video format at or below ``target`` (or overall best if target is None)."""
    videos = _video_formats(info)
    if not videos:
        return None
    if target is None:
        return max(videos, key=_quality_score)
    within = [f for f in videos if (resolution_of(f) or 0) <= target and resolution_of(f) is not None]
    if within:
        return max(within, key=_quality_score)
    unknown = [f for f in videos if resolution_of(f) is None]
    if unknown:
        return max(unknown, key=_quality_score)
    return None


def pick_audio_format(info: dict[str, Any]) -> dict[str, Any] | None:
    audios = [f for f in _audio_formats(info) if is_audio_only(f)] or _audio_formats(info)
    if not audios:
        return None
    # Prefer AAC/M4A, which is what the downloader merges into MP4 when available.
    return max(audios, key=lambda f: (
        str(f.get("acodec") or "").startswith("mp4a"),
        _num(f.get("abr")) or _num(f.get("tbr")) or 0,
    ))


def estimate_video_size(info: dict[str, Any], target: int | None) -> int | None:
    video = pick_video_format(info, target)
    if video is None:
        return None
    size = filesize_of(video)
    if has_audio(video):
        return size
    audio_size = filesize_of(pick_audio_format(info))
    if size is None or audio_size is None:
        return None
    return size + audio_size


def human_size(num_bytes: int | float | None) -> str:
    if num_bytes is None:
        return "unknown size"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def format_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return "unknown"
    seconds = int(seconds)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def build_options(info: dict[str, Any], max_file_size: int | None = None) -> list[DownloadOption]:
    """Return the download options to show for a video.

    Only quality levels that the source actually provides are included. If the
    estimated size is known and above ``max_file_size``, the label says so.
    """
    options: list[DownloadOption] = []
    videos = _video_formats(info)
    resolutions = sorted({r for r in (resolution_of(f) for f in videos) if r})

    if videos:
        previous_pick: str | None = None
        for key, target, label in QUALITY_LEVELS:
            # The level is offered only if the source has a stream close to it
            # (between 85% of this level and the next level).
            if not any(target * 0.85 <= r for r in resolutions):
                continue
            pick = pick_video_format(info, target)
            if pick is None:
                continue
            pick_id = str(pick.get("format_id"))
            if pick_id == previous_pick:
                continue  # same stream as the previous, lower button
            previous_pick = pick_id
            size = estimate_video_size(info, target)
            options.append(DownloadOption(key, f"🎬 {label} MP4", "video", target, size))

        if not options:
            # Resolutions unknown or unusual (e.g. only 240p): offer the best available.
            size = estimate_video_size(info, None)
            best = pick_video_format(info, None)
            res = resolution_of(best) if best else None
            label = f"🎬 Best MP4 ({res}p)" if res else "🎬 Best MP4"
            options.append(DownloadOption("best", label, "video", None, size))
        elif len(resolutions) and resolutions[-1] > 2160 * 1.05:
            size = estimate_video_size(info, None)
            options.append(DownloadOption("best", f"🎬 Best MP4 ({resolutions[-1]}p)", "video", None, size))

    audio_available = bool(_audio_formats(info)) or bool(videos) or bool(info.get("url"))
    if audio_available:
        audio = pick_audio_format(info)
        audio_size = filesize_of(audio) if audio else None
        options.append(DownloadOption("mp3", "🎵 MP3 audio", "audio", None, audio_size))
        options.append(DownloadOption("m4a", "🎵 M4A audio", "audio", None, audio_size))

    if max_file_size:
        labeled = []
        for opt in options:
            if opt.estimated_size and opt.estimated_size > max_file_size:
                labeled.append(DownloadOption(opt.key, opt.label + " ⚠️ large", opt.kind, opt.target, opt.estimated_size))
            elif opt.estimated_size:
                labeled.append(DownloadOption(
                    opt.key, f"{opt.label} (~{human_size(opt.estimated_size)})", opt.kind, opt.target, opt.estimated_size
                ))
            else:
                labeled.append(opt)
        options = labeled
    return options


def video_format_selector(target: int | None) -> str:
    """yt-dlp format selector for an MP4-friendly download at the given resolution."""
    # Filter on both width and height so vertical videos are handled correctly.
    if not target:
        return (
            "bv*[vcodec^=avc1][ext=mp4]+ba[acodec^=mp4a]/"
            "bv*[ext=mp4]+ba[ext=m4a]/"
            "b[ext=mp4]/"
            "bv*+ba/b"
        )
    # A stream fits the target if its shorter side is <= target, i.e. either its
    # height or its width is <= target. This handles vertical videos correctly.
    parts = []
    for dim in ("height", "width"):
        limit = f"[{dim}<=?{target}]"
        parts += [
            f"bv*{limit}[vcodec^=avc1][ext=mp4]+ba[acodec^=mp4a]",
            f"bv*{limit}[ext=mp4]+ba[ext=m4a]",
            f"b{limit}[ext=mp4]",
            f"bv*{limit}+ba",
            f"b{limit}",
        ]
    # Last resort: the smallest available stream (never silently jump to a huge one).
    parts += ["wv*+ba", "w"]
    return "/".join(parts)


def audio_format_selector() -> str:
    return "ba/b"
