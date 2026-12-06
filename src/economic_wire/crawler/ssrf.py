"""Anti-SSRF URL validation, safe streaming HTTP fetch, retry/backoff, and HTML sanitization."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import random
import re
import socket
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel, Field

from economic_wire.models import ContentAccess, utc_now

if TYPE_CHECKING:
    from economic_wire.config import HttpConfig
    from economic_wire.models import SourceConfig

_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
    ".lan",
    ".home.arpa",
    ".corp",
    ".intranet",
)
_BLOCKED_EXACT_HOSTS = frozenset(
    {
        "localhost",
        "local",
        "internal",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)

_BLOCKED_IPV4_NETWORKS = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)

_BLOCKED_IPV6_NETWORKS = (
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
    ipaddress.IPv6Network("100::/64"),
    ipaddress.IPv6Network("2001:db8::/32"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
    ipaddress.IPv6Network("fec0::/10"),
    ipaddress.IPv6Network("ff00::/8"),
)

_STRIP_CONTENT_TAGS = frozenset(
    {"script", "style", "iframe", "object", "embed", "svg", "noscript", "template"}
)
_BLOCK_BREAK_TAGS = frozenset(
    {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
)
_WHITESPACE_RE = re.compile(r"\s+")


class SSRFBlockedError(ValueError):
    """Raised when a target URL or redirect resolves to a blocked host or non-public IP."""


class ResponseTooLargeError(ValueError):
    """Raised when an HTTP response body exceeds the configured byte budget."""


class TooManyRedirectsError(ValueError):
    """Raised when manual redirect handling exceeds max_redirects."""


class FetchResponse(BaseModel):
    """Validated HTTP response returned by safe_fetch_bytes."""

    status_code: int
    final_url: str
    headers: dict[str, str] = Field(default_factory=dict)
    content: bytes = b""
    text: str = ""
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False


class _SafeHTMLTextExtractor(HTMLParser):
    """Strip HTML markup and drop executable/embedded tag subtrees completely."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _STRIP_CONTENT_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and lowered in _BLOCK_BREAK_TAGS:
            self._chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _STRIP_CONTENT_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and lowered in _BLOCK_BREAK_TAGS:
            self._chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        joined = "".join(self._chunks)
        unescaped = html.unescape(joined)
        return _WHITESPACE_RE.sub(" ", unescaped).strip()


def sanitize_html_text(raw_html: str | None, *, max_chars: int = 4000) -> str | None:
    """Convert raw HTML/XML text into clean, script-free plain text bounded by max_chars."""
    if raw_html is None:
        return None
    stripped = raw_html.strip()
    if not stripped:
        return None

    parser = _SafeHTMLTextExtractor()
    parser.feed(stripped)
    parser.close()
    cleaned = parser.get_text()
    if not cleaned:
        return None
    if max_chars > 0 and len(cleaned) > max_chars:
        return cleaned[:max_chars].rstrip()
    return cleaned


def is_public_ip(ip_str: str) -> bool:
    """Return True only when ip_str parses as a globally routable public IP address."""
    candidate = ip_str.strip()
    if not candidate or "%" in candidate:
        return False

    try:
        ip = ipaddress.ip_address(candidate)
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(str(ip.ipv4_mapped))
        if ip.sixtofour is not None and not is_public_ip(str(ip.sixtofour)):
            return False
        if ip.teredo is not None and (
            not is_public_ip(str(ip.teredo[0])) or not is_public_ip(str(ip.teredo[1]))
        ):
            return False
        if ip.is_site_local:
            return False
        if any(ip in net for net in _BLOCKED_IPV6_NETWORKS):
            return False
    elif any(ip in net for net in _BLOCKED_IPV4_NETWORKS):
        return False

    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


async def validate_url_target(url: str) -> str:
    """Validate HTTP(S) URL, block internal hostnames, resolve DNS, and enforce public IPs."""
    raw = url.strip() if url else ""
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise SSRFBlockedError(f"Invalid or empty URL: {url!r}")

    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise SSRFBlockedError(f"Malformed URL {raw!r}: {exc}") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SSRFBlockedError(f"Disallowed URL scheme {parsed.scheme!r} for {raw!r}")

    if parsed.username is not None or parsed.password is not None:
        raise SSRFBlockedError(f"Embedded credentials are not allowed in URL: {raw!r}")

    hostname = (parsed.hostname or "").strip().rstrip(".").lower()
    if not hostname:
        raise SSRFBlockedError(f"URL is missing a hostname: {raw!r}")

    if hostname in _BLOCKED_EXACT_HOSTS or hostname.endswith(_BLOCKED_HOST_SUFFIXES):
        raise SSRFBlockedError(f"Blocked internal hostname {hostname!r}")

    if "%" in hostname:
        raise SSRFBlockedError(f"Zone-scoped IP literals are blocked: {hostname!r}")

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not is_public_ip(hostname):
            raise SSRFBlockedError(f"Target IP literal is not public: {hostname!r}")
        return raw

    target_port = port if port is not None else (443 if scheme == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        addr_infos = await loop.getaddrinfo(hostname, target_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFBlockedError(f"DNS resolution failed for {hostname!r}: {exc}") from exc

    if not addr_infos:
        raise SSRFBlockedError(f"DNS resolution returned no addresses for {hostname!r}")

    for info in addr_infos:
        sockaddr = info[4]
        resolved_ip = str(sockaddr[0])
        if not is_public_ip(resolved_ip):
            raise SSRFBlockedError(
                f"Hostname {hostname!r} resolved to non-public IP {resolved_ip!r}"
            )

    return raw


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse an HTTP Retry-After header (delay-seconds or HTTP-date) into delay seconds."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None

    try:
        seconds = float(cleaned)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(cleaned)
    except (TypeError, ValueError):
        return None

    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    ref_now = now if now is not None else utc_now()
    return max(0.0, (dt - ref_now).total_seconds())


def _compute_retry_delay(
    *,
    attempt: int,
    base_delay: float,
    max_delay: float,
    retry_after_header: str | None = None,
) -> float:
    parsed_retry_after = parse_retry_after(retry_after_header)
    if parsed_retry_after is not None:
        return float(min(max_delay, max(0.0, parsed_retry_after)))

    exp_delay = float(min(max_delay, base_delay * (2.0**attempt)))
    jitter = random.uniform(0.0, exp_delay * 0.25)
    return float(min(max_delay, exp_delay + jitter))


def _decode_body(content: bytes, encoding: str | None) -> str:
    if not content:
        return ""
    candidates = [encoding] if encoding else []
    candidates.append("utf-8")
    for enc in candidates:
        if not enc:
            continue
        try:
            return content.decode(enc, errors="replace")
        except LookupError:
            continue
    return content.decode("utf-8", errors="replace")


async def safe_fetch_bytes(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int = 2_097_152,
    max_redirects: int = 5,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    retry_max_attempts: int = 3,
    retry_base_delay_seconds: float = 1.0,
    retry_max_delay_seconds: float = 30.0,
) -> FetchResponse:
    """Fetch a URL safely with per-hop SSRF validation, byte limits, and bounded retries."""
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    if max_redirects < 0:
        raise ValueError("max_redirects must be non-negative")
    if retry_max_attempts < 1:
        raise ValueError("retry_max_attempts must be at least 1")

    current_url = await validate_url_target(url)
    base_headers = dict(headers) if headers else {}

    redirect_count = 0
    while True:
        current_host = urlsplit(current_url).netloc.lower()
        hop_headers = dict(base_headers)

        response_obj = await _fetch_single_hop_with_retry(
            client=client,
            url=current_url,
            headers=hop_headers,
            max_bytes=max_bytes,
            timeout=timeout,
            retry_max_attempts=retry_max_attempts,
            retry_base_delay_seconds=retry_base_delay_seconds,
            retry_max_delay_seconds=retry_max_delay_seconds,
        )

        if response_obj.status_code in _REDIRECT_STATUS_CODES:
            location = response_obj.headers.get("location")
            if not location:
                return response_obj
            if redirect_count >= max_redirects:
                raise TooManyRedirectsError(
                    f"Exceeded max_redirects={max_redirects} starting from {url!r}"
                )
            next_url = urljoin(current_url, location.strip())
            current_url = await validate_url_target(next_url)
            next_host = urlsplit(current_url).netloc.lower()
            if next_host != current_host:
                # Strip conditional/auth headers if crossing origins
                base_headers.pop("Authorization", None)
                base_headers.pop("Cookie", None)
            redirect_count += 1
            continue

        return response_obj


async def _fetch_single_hop_with_retry(
    *,
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    max_bytes: int,
    timeout: float,
    retry_max_attempts: int,
    retry_base_delay_seconds: float,
    retry_max_delay_seconds: float,
) -> FetchResponse:
    for attempt in range(retry_max_attempts):
        try:
            async with client.stream(
                "GET",
                url,
                headers=headers,
                follow_redirects=False,
                timeout=timeout,
            ) as response:
                status = response.status_code
                resp_headers = {k.lower(): v for k, v in response.headers.items()}
                etag = resp_headers.get("etag")
                last_modified = resp_headers.get("last-modified")

                if status in _REDIRECT_STATUS_CODES and "location" in resp_headers:
                    return FetchResponse(
                        status_code=status,
                        final_url=str(response.url),
                        headers=resp_headers,
                        content=b"",
                        text="",
                        etag=etag,
                        last_modified=last_modified,
                        not_modified=False,
                    )

                if status == 304:
                    return FetchResponse(
                        status_code=304,
                        final_url=str(response.url),
                        headers=resp_headers,
                        content=b"",
                        text="",
                        etag=etag,
                        last_modified=last_modified,
                        not_modified=True,
                    )

                if status == 429 or 500 <= status < 600:
                    if attempt + 1 < retry_max_attempts:
                        delay = _compute_retry_delay(
                            attempt=attempt,
                            base_delay=retry_base_delay_seconds,
                            max_delay=retry_max_delay_seconds,
                            retry_after_header=resp_headers.get("retry-after"),
                        )
                        await asyncio.sleep(delay)
                        continue
                    body = await _read_error_preview(response, max_preview_bytes=8192)
                    built = httpx.Response(
                        status_code=status,
                        headers=response.headers,
                        content=body,
                        request=response.request,
                    )
                    raise httpx.HTTPStatusError(
                        f"HTTP {status} from {url} after {retry_max_attempts} attempts",
                        request=response.request,
                        response=built,
                    )

                if 400 <= status < 500:
                    body = await _read_error_preview(response, max_preview_bytes=8192)
                    built = httpx.Response(
                        status_code=status,
                        headers=response.headers,
                        content=body,
                        request=response.request,
                    )
                    raise httpx.HTTPStatusError(
                        f"HTTP {status} from {url}",
                        request=response.request,
                        response=built,
                    )

                content_length_raw = resp_headers.get("content-length")
                if content_length_raw is not None:
                    try:
                        if int(content_length_raw) > max_bytes:
                            raise ResponseTooLargeError(
                                f"Content-Length {content_length_raw} exceeds limit {max_bytes}"
                            )
                    except ValueError:
                        pass

                content = await _read_bounded_body(response, max_bytes=max_bytes)
                text = _decode_body(content, response.encoding)
                return FetchResponse(
                    status_code=status,
                    final_url=str(response.url),
                    headers=resp_headers,
                    content=content,
                    text=text,
                    etag=etag,
                    last_modified=last_modified,
                    not_modified=False,
                )

        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            if attempt + 1 < retry_max_attempts:
                delay = _compute_retry_delay(
                    attempt=attempt,
                    base_delay=retry_base_delay_seconds,
                    max_delay=retry_max_delay_seconds,
                )
                await asyncio.sleep(delay)
                continue
            raise exc

    raise RuntimeError(f"Unreachable retry loop exit for {url}")


async def _read_bounded_body(response: httpx.Response, *, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ResponseTooLargeError(
                f"Response body exceeded max_bytes={max_bytes} for {response.url}"
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_error_preview(response: httpx.Response, *, max_preview_bytes: int = 8192) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        remaining = max_preview_bytes - total
        if remaining <= 0:
            break
        chunks.append(chunk[:remaining])
        total += len(chunks[-1])
        if total >= max_preview_bytes:
            break
    return b"".join(chunks)


def parse_datetime_utc(raw: Any) -> datetime | None:
    """Parse datetime, struct_time, ISO-8601, RFC-2822, or GDELT timestamp into UTC."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if isinstance(raw, time.struct_time):
        try:
            return datetime(*raw[:6], tzinfo=UTC)
        except ValueError:
            return None
    if not isinstance(raw, str):
        return None

    candidate = raw.strip()
    if not candidate:
        return None

    iso_candidate = candidate[:-1] + "+00:00" if candidate.endswith("Z") else candidate
    try:
        parsed_iso = datetime.fromisoformat(iso_candidate)
        return (
            parsed_iso.replace(tzinfo=UTC)
            if parsed_iso.tzinfo is None
            else parsed_iso.astimezone(UTC)
        )
    except ValueError:
        pass

    try:
        parsed_rfc = parsedate_to_datetime(candidate)
        return (
            parsed_rfc.replace(tzinfo=UTC)
            if parsed_rfc.tzinfo is None
            else parsed_rfc.astimezone(UTC)
        )
    except (TypeError, ValueError):
        pass

    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(candidate, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def apply_content_access_policy(
    content_access: ContentAccess,
    *,
    summary_text: str | None,
    content_text: str | None,
) -> tuple[str | None, str | None]:
    """Enforce source content_access boundaries on extracted summary and content fields."""
    if content_access == ContentAccess.METADATA_ONLY:
        summary = summary_text[:400].rstrip() if summary_text else None
        return (summary or None, None)
    if content_access == ContentAccess.PERMITTED_EXCERPT:
        summary = summary_text[:1200].rstrip() if summary_text else None
        content = content_text[:1500].rstrip() if content_text else None
        return (summary or None, content or None)
    summary = summary_text[:2000].rstrip() if summary_text else None
    content = content_text[:6000].rstrip() if content_text else None
    return (summary or None, content or None)


def build_request_headers(
    http_cfg: HttpConfig,
    *,
    accept: str,
    etag: str | None = None,
    last_modified: str | None = None,
) -> dict[str, str]:
    """Build standard crawler HTTP request headers including conditional cache validators."""
    headers = {
        "User-Agent": http_cfg.user_agent,
        "Accept": accept,
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    return headers


async def fetch_source_with_config(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    *,
    accept: str,
    etag: str | None = None,
    last_modified: str | None = None,
) -> FetchResponse:
    """Fetch a source URL using HttpConfig limits and conditional headers."""
    effective_etag = etag if etag is not None else source.etag
    effective_lm = last_modified if last_modified is not None else source.last_modified
    headers = build_request_headers(
        http_cfg,
        accept=accept,
        etag=effective_etag,
        last_modified=effective_lm,
    )
    return await safe_fetch_bytes(
        client,
        source.url,
        max_bytes=http_cfg.max_response_bytes,
        max_redirects=http_cfg.max_redirects,
        headers=headers,
        timeout=float(http_cfg.timeout_seconds),
        retry_max_attempts=http_cfg.retry_max_attempts,
        retry_base_delay_seconds=http_cfg.retry_base_delay_seconds,
        retry_max_delay_seconds=http_cfg.retry_max_delay_seconds,
    )

