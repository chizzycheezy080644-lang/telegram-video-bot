import pytest

import security
from security import (
    RateLimiter,
    URLValidationError,
    extract_url,
    is_public_ip,
    validate_url,
    validate_url_syntax,
)


def fake_resolver(mapping):
    def _resolve(host):
        if host not in mapping:
            raise URLValidationError("I couldn't find that website. Please check the link.")
        return mapping[host]
    return _resolve


PUBLIC_DNS = {
    "www.youtube.com": ["142.250.74.46"],
    "youtu.be": ["142.250.74.46"],
    "vimeo.com": ["2606:4700::6810:1", "192.0.2.1"],  # 192.0.2.1 is TEST-NET (reserved)
    "internal.example.com": ["10.0.0.5"],
    "rebind.example.com": ["93.184.216.34", "127.0.0.1"],
    "metadata.example.com": ["169.254.169.254"],
    "v6local.example.com": ["::1"],
    "mapped.example.com": ["::ffff:192.168.1.1"],
    "cgnat.example.com": ["100.64.0.1"],
    "example.com": ["93.184.216.34"],
}


def test_extract_url_from_text():
    assert extract_url("look at this https://youtu.be/abc123 cool") == "https://youtu.be/abc123"
    assert extract_url("https://vimeo.com/12345.") == "https://vimeo.com/12345"
    assert extract_url("(https://x.com/a/status/1)") == "https://x.com/a/status/1"
    assert extract_url("no link here") is None
    assert extract_url("") is None
    assert extract_url(None) is None


def test_extract_url_returns_bad_scheme_for_rejection():
    assert extract_url("file:///etc/passwd") == "file:///etc/passwd"


VALID = [
    "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
    "https://youtube.com/shorts/abcdefghijk",
    "http://example.com/video.mp4",
    "https://WWW.YOUTUBE.COM/watch?v=x#t=10",
    "https://example.com:443/a",
    "https://example.com:80/a",
]


@pytest.mark.parametrize("url", VALID)
def test_valid_syntax(url):
    result = validate_url_syntax(url)
    assert result.startswith(("http://", "https://"))
    assert "#" not in result


def test_host_is_lowercased_and_fragment_removed():
    assert validate_url_syntax("https://WWW.YOUTUBE.COM/watch?v=x#t=10") == "https://www.youtube.com/watch?v=x"


INVALID = [
    "file:///etc/passwd",
    "ftp://example.com/video.mp4",
    "javascript:alert(1)",
    "data:text/html;base64,AAAA",
    "gopher://example.com/",
    "https://user:pass@example.com/video",
    "https://example.com:22/video",
    "https://example.com:8080/video",
    "http://localhost/video",
    "http://localhost:80/",
    "http://foo.localhost/",
    "http://service.internal/x",
    "http://printer.local/",
    "http://127.0.0.1/",
    "http://127.1.2.3/x",
    "http://10.0.0.1/x",
    "http://172.16.5.5/x",
    "http://192.168.0.1/x",
    "http://169.254.169.254/latest/meta-data/",
    "http://0.0.0.0/",
    "http://[::1]/",
    "http://[fd00::1]/",
    "http://[fe80::1]/",
    "http://[::ffff:127.0.0.1]/",
    "http://2130706433/",
    "http://0x7f000001/",
    "http://intranet/",
    "https://example.com/a b",
    "https://example.com/\\evil",
    "not a url",
    "",
]


@pytest.mark.parametrize("url", INVALID)
def test_invalid_syntax_rejected(url):
    with pytest.raises(URLValidationError):
        validate_url_syntax(url)


def test_length_limit():
    long_url = "https://example.com/" + "a" * 3000
    with pytest.raises(URLValidationError):
        validate_url_syntax(long_url, max_length=2048)


PUBLIC_IPS = ["8.8.8.8", "93.184.216.34", "142.250.74.46", "2606:4700:4700::1111"]
PRIVATE_IPS = [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254",
    "0.0.0.0", "100.64.0.1", "192.0.2.10", "198.51.100.1", "203.0.113.1", "224.0.0.1",
    "240.0.0.1", "255.255.255.255", "::1", "::", "fc00::1", "fd12::1", "fe80::1", "ff02::1",
    "::ffff:10.0.0.1", "::ffff:127.0.0.1", "2001:db8::1",
]


@pytest.mark.parametrize("ip", PUBLIC_IPS)
def test_public_ips(ip):
    assert is_public_ip(ip)


@pytest.mark.parametrize("ip", PRIVATE_IPS)
def test_private_ips(ip):
    assert not is_public_ip(ip)


def test_dns_public_host_allowed(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", fake_resolver(PUBLIC_DNS))
    assert validate_url("https://www.youtube.com/watch?v=abc") == "https://www.youtube.com/watch?v=abc"


SSRF = [
    "https://internal.example.com/admin",
    "https://rebind.example.com/video",      # one public + one loopback address
    "https://metadata.example.com/",
    "https://v6local.example.com/",
    "https://mapped.example.com/",
    "https://cgnat.example.com/",
    "https://vimeo.com/1234",                # resolves partly to TEST-NET reserved
    "https://doesnotexist.example.com/",
]


@pytest.mark.parametrize("url", SSRF)
def test_dns_ssrf_blocked(monkeypatch, url):
    monkeypatch.setattr(security, "resolve_host", fake_resolver(PUBLIC_DNS))
    with pytest.raises(URLValidationError):
        validate_url(url)


def test_public_ip_literal_allowed():
    assert validate_url("http://8.8.8.8/video.mp4") == "http://8.8.8.8/video.mp4"


def test_rate_limiter():
    limiter = RateLimiter(max_requests=3, window_seconds=60)
    assert limiter.check(1, now=0)[0]
    assert limiter.check(1, now=1)[0]
    assert limiter.check(1, now=2)[0]
    allowed, wait = limiter.check(1, now=3)
    assert not allowed and wait > 0
    # Other users are independent.
    assert limiter.check(2, now=3)[0]
    # After the window passes, requests are allowed again.
    assert limiter.check(1, now=61)[0]
