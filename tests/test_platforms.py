import pytest

from platforms import detect_platform


CASES = [
    ("https://www.youtube.com/watch?v=aqz-KE-bpKQ", "YouTube"),
    ("https://youtu.be/aqz-KE-bpKQ", "YouTube"),
    ("https://m.youtube.com/watch?v=abc", "YouTube"),
    ("https://www.youtube.com/shorts/abcdefghijk", "YouTube Shorts"),
    ("https://www.tiktok.com/@user/video/1234567890", "TikTok"),
    ("https://vm.tiktok.com/ZMabcdef/", "TikTok"),
    ("https://vt.tiktok.com/ZSabcdef/", "TikTok"),
    ("https://www.instagram.com/reel/Cabcdef/", "Instagram"),
    ("https://www.instagram.com/p/Cabcdef/", "Instagram"),
    ("https://www.facebook.com/watch/?v=12345", "Facebook"),
    ("https://fb.watch/abcdef/", "Facebook"),
    ("https://x.com/user/status/12345", "X (Twitter)"),
    ("https://twitter.com/user/status/12345", "X (Twitter)"),
    ("https://www.reddit.com/r/videos/comments/abc/title/", "Reddit"),
    ("https://v.redd.it/abcdef", "Reddit"),
    ("https://vimeo.com/76979871", "Vimeo"),
    ("https://player.vimeo.com/video/76979871", "Vimeo"),
    ("https://www.dailymotion.com/video/x7tgad0", "Dailymotion"),
    ("https://dai.ly/x7tgad0", "Dailymotion"),
    ("https://www.pinterest.com/pin/123456789/", "Pinterest"),
    ("https://pin.it/abcdef", "Pinterest"),
    ("https://pinterest.co.uk/pin/123/", "Pinterest"),
    ("https://cdn.example.com/path/movie.mp4", "Direct video link"),
    ("https://cdn.example.com/path/movie.webm?token=1", "Direct video link"),
    ("https://example.org/stream/master.m3u8", "Direct video link"),
    ("https://example.org/some/page", "Other website"),
    ("https://notyoutube.com/watch?v=1", "Other website"),
    ("https://youtube.com.evil.example/watch", "Other website"),
]


@pytest.mark.parametrize("url,expected", CASES)
def test_detect_platform(url, expected):
    assert detect_platform(url) == expected
