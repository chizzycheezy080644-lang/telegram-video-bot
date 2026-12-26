import pytest

import bot
from formats import (
    build_options,
    estimate_video_size,
    format_duration,
    human_size,
    resolution_of,
    video_format_selector,
)

MB = 1024 * 1024


def youtube_like_info():
    formats = [
        {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none", "protocol": "mhtml",
         "width": 320, "height": 180},
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129,
         "filesize": 10 * MB, "protocol": "https"},
        {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 130,
         "filesize": 10 * MB, "protocol": "https"},
    ]
    for fid, w, h, size in [
        ("160", 256, 144, 4 * MB),
        ("133", 426, 240, 9 * MB),
        ("134", 640, 360, 19 * MB),
        ("135", 854, 480, 31 * MB),
        ("136", 1280, 720, 90 * MB),
        ("137", 1920, 1080, 270 * MB),
    ]:
        formats.append({"format_id": fid, "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": "none",
                        "width": w, "height": h, "filesize": size, "protocol": "https"})
    formats.append({"format_id": "313", "ext": "webm", "vcodec": "vp9", "acodec": "none",
                    "width": 3840, "height": 2160, "filesize": 1400 * MB, "protocol": "https"})
    return {"title": "Sample", "duration": 600, "formats": formats}


def keys(options):
    return [o.key for o in options]


def test_all_qualities_offered_when_available():
    options = build_options(youtube_like_info())
    assert keys(options) == ["360", "480", "720", "1080", "2160", "mp3", "m4a"]


def test_only_available_qualities_offered():
    info = youtube_like_info()
    info["formats"] = [f for f in info["formats"] if (f.get("height") or 0) <= 480]
    options = build_options(info)
    assert keys(options) == ["360", "480", "mp3", "m4a"]


def test_low_resolution_video_gets_best_option():
    info = youtube_like_info()
    info["formats"] = [f for f in info["formats"] if (f.get("height") or 0) <= 240]
    options = build_options(info)
    assert keys(options) == ["best", "mp3", "m4a"]


def test_vertical_video_uses_shorter_side():
    fmt = {"width": 1080, "height": 1920}
    assert resolution_of(fmt) == 1080
    info = {
        "duration": 30,
        "formats": [
            {"format_id": "a", "ext": "mp4", "vcodec": "h264", "acodec": "aac", "width": 576, "height": 1024},
            {"format_id": "b", "ext": "mp4", "vcodec": "h264", "acodec": "aac", "width": 720, "height": 1280},
            {"format_id": "c", "ext": "mp4", "vcodec": "h264", "acodec": "aac", "width": 1080, "height": 1920},
        ],
    }
    options = build_options(info)
    assert "720" in keys(options)
    assert "1080" in keys(options)
    assert "2160" not in keys(options)


def test_single_direct_file_without_formats_list():
    info = {"title": "Direct", "url": "https://cdn.example.com/movie.mp4", "ext": "mp4"}
    options = build_options(info)
    assert "best" in keys(options)
    assert "mp3" in keys(options)


def test_audio_only_source_offers_only_audio():
    info = {"duration": 100, "formats": [
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "filesize": 2 * MB},
    ]}
    options = build_options(info)
    assert keys(options) == ["mp3", "m4a"]


def test_drm_formats_ignored():
    info = youtube_like_info()
    for f in info["formats"]:
        if (f.get("height") or 0) >= 720 and f.get("vcodec") != "none":
            f["has_drm"] = True
    options = build_options(info)
    assert "720" not in keys(options)
    assert "480" in keys(options)


def test_estimated_sizes_and_large_label():
    info = youtube_like_info()
    assert estimate_video_size(info, 360) == 29 * MB  # 19 MB video + 10 MB audio
    options = {o.key: o for o in build_options(info, max_file_size=49 * MB)}
    assert "~29.0 MB" in options["360"].label
    assert "large" in options["720"].label
    assert "large" not in options["480"].label


def test_storyboards_not_treated_as_video():
    info = {"formats": [
        {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none", "protocol": "mhtml"},
    ]}
    assert build_options(info) == [] or all(o.kind == "audio" for o in build_options(info))


def test_selector_contains_limits_and_no_unlimited_best_first():
    sel = video_format_selector(720)
    assert "[height<=?720]" in sel and "[width<=?720]" in sel
    assert not sel.endswith("/bv*+ba/b")
    assert "720" not in video_format_selector(None)


def test_human_size_and_duration():
    assert human_size(None) == "unknown size"
    assert human_size(512) == "512 B"
    assert human_size(5 * MB) == "5.0 MB"
    assert format_duration(None) == "unknown"
    assert format_duration(75) == "1:15"
    assert format_duration(3725) == "1:02:05"


def test_file_size_limit_check():
    assert bot.fits_size_limit(49 * MB, 49 * MB)
    assert not bot.fits_size_limit(49 * MB + 1, 49 * MB)
    assert bot.fits_size_limit(1500 * MB, 1990 * MB)


def test_authorization():
    allowed = frozenset({123456789})
    assert bot.is_authorized(123456789, allowed)
    assert not bot.is_authorized(111, allowed)
    assert not bot.is_authorized(None, allowed)
    assert not bot.is_authorized(123456789, frozenset())


def test_safe_filename():
    assert bot.safe_filename('My: video / "title"?', "mp4") == "My video title.mp4"
    assert bot.safe_filename("", "mp3") == "video.mp3"


def test_progress_text():
    text = bot.format_progress(
        {"status": "downloading", "downloaded_bytes": 5 * MB, "total_bytes": 10 * MB, "speed": MB, "eta": 5},
        "Title <b>", "720p",
    )
    assert "50.0%" in text
    assert "&lt;b&gt;" in text
    assert "Converting" in bot.format_progress({"status": "processing"}, "T", "MP3")
