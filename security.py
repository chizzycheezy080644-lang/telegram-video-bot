"""URL validation, SSRF protection and per-user rate limiting."""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit, urlunsplit

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}
BLOCKED_HOST_SUFFIXES = (
    ".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet", ".localdomain",
)
BLOCKED_HOSTS = {"localhost", "metadata", "metadata.google.internal", "instance-data"}


class URLValidationError(ValueError):
    """The submitted text is not an acceptable public http(s) URL."""


def extract_url(text: str | None) -> str | None:
    """Return the first URL found in a message, or None.

    Non-http schemes (file://, ftp:// ...) are returned too so that validation
    can reject them with a clear message.
    """
    if not text:
        return None
    match = URL_RE.search(text)
    if match:
        return match.group(0).rstrip(".,;:!?)]}>'\"")
    stripped = text.strip()
    first = stripped.split()[0] if stripped else ""
    if SCHEME_RE.match(first):
        return first
    return None


def is_public_ip(ip_text: str) -> bool:
    """True only for globally routable public IP addresses."""
    try:
        ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip.teredo is not None:
            ip = ip.teredo[1]
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    # is_global also excludes carrier-grade NAT (100.64.0.0/10) and similar ranges.
    return bool(ip.is_global)


def validate_url_syntax(url: str | None, max_length: int = 2048) -> str:
    """Check scheme, length, credentials, port and host shape. Returns a normalized URL.

    This does NOT resolve DNS; call :func:`validate_url` for the full check.
    """
    if not url or not url.strip():
        raise URLValidationError("Please send a link that starts with http:// or https://.")
    url = url.strip()
    if len(url) > max_length:
        raise URLValidationError(f"That link is too long (maximum {max_length} characters).")
    if any(ord(ch) < 32 or ch.isspace() for ch in url):
        raise URLValidationError("That link contains spaces or invalid characters.")
    if "\\" in url:
        raise URLValidationError("That link contains invalid characters.")

    scheme_match = SCHEME_RE.match(url)
    if not scheme_match or scheme_match.group(1).lower() not in ALLOWED_SCHEMES:
        raise URLValidationError("Only links starting with http:// or https:// are supported.")

    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise URLValidationError("That link is not a valid URL.") from exc

    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise URLValidationError("Only links starting with http:// or https:// are supported.")
    if not host:
        raise URLValidationError("That link does not contain a website name.")
    if parts.username is not None or parts.password is not None:
        raise URLValidationError("Links containing a username or password are not allowed.")
    if port is not None and port not in ALLOWED_PORTS:
        raise URLValidationError("Only standard web ports (80 and 443) are allowed.")

    host = host.rstrip(".").lower()
    if not host:
        raise URLValidationError("That link does not contain a website name.")

    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is None:
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise URLValidationError("That link contains an invalid website name.") from exc
        if not re.fullmatch(r"[a-z0-9.\-]+", ascii_host):
            raise URLValidationError("That link contains an invalid website name.")
        if "." not in ascii_host:
            raise URLValidationError("That link does not point to a public website.")
        if ascii_host in BLOCKED_HOSTS or ascii_host.endswith(BLOCKED_HOST_SUFFIXES):
            raise URLValidationError("Links to local or internal addresses are not allowed.")
        # Numeric-looking hosts such as 2130706433 or 0x7f.1 are rejected outright.
        if re.fullmatch(r"[0-9.]+", ascii_host) or re.search(r"(^|\.)0x[0-9a-f]+", ascii_host):
            raise URLValidationError("That link contains an invalid website name.")
        host = ascii_host
    elif not is_public_ip(str(ip_literal)):
        raise URLValidationError("Links to private, local or reserved IP addresses are not allowed.")

    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def resolve_host(host: str) -> list[str]:
    """Resolve a hostname to all of its IP addresses."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as exc:
        raise URLValidationError("I couldn't find that website. Please check the link.") from exc
    return sorted({info[4][0] for info in infos})


def check_host_is_public(host: str) -> None:
    """Resolve the host and make sure every address is a public internet address."""
    host = host.strip("[]")
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        addresses = resolve_host(host)
    if not addresses:
        raise URLValidationError("I couldn't find that website. Please check the link.")
    for address in addresses:
        if not is_public_ip(address):
            raise URLValidationError(
                "That link points to a private, local or reserved network address, which is not allowed."
            )


def validate_url(url: str | None, max_length: int = 2048) -> str:
    """Full validation: syntax + DNS resolution + public-address check (blocking)."""
    normalized = validate_url_syntax(url, max_length)
    host = urlsplit(normalized).hostname or ""
    check_host_is_public(host)
    return normalized


async def validate_url_async(url: str | None, max_length: int = 2048) -> str:
    """Async wrapper so DNS lookups don't block the bot."""
    return await asyncio.to_thread(validate_url, url, max_length)


class RateLimiter:
    """Simple sliding-window rate limiter, per user."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._events: dict[int, deque[float]] = defaultdict(deque)

    def check(self, user_id: int, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, seconds_to_wait). Records the request when allowed."""
        now = time.monotonic() if now is None else now
        events = self._events[user_id]
        while events and now - events[0] >= self.window_seconds:
            events.popleft()
        if len(events) >= self.max_requests:
            wait = int(self.window_seconds - (now - events[0])) + 1
            return False, max(wait, 1)
        events.append(now)
        return True, 0
