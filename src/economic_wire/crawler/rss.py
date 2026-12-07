"""RSS and Atom feed fetcher with conditional GET, safe HTML stripping, and UTC parsing."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

import feedparser
import httpx

from economic_wire.config import HttpConfig
from economic_wire.crawler.registry import SourceCrawlHealth
from economic_wire.crawler.ssrf import (
    apply_content_access_policy,
    fetch_source_with_config,
    parse_datetime_utc,
    sanitize_html_text,
)
from economic_wire.models import (
    RawArticle,
    SourceConfig,
    TrustTier,
    utc_now,
    validate_http_url,
)

_RSS_ACCEPT = (
    "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8"
)
_IMG_SRC_RE = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)
_SKIP_IMG_RE = re.compile(r"(?:\.gif$|\.svg$|1x1|pixel|tracker|spacer|feedburner)", re.IGNORECASE)


def _extract_entry_image_url(entry: Mapping[str, Any], base_url: str) -> str | None:
    """Extract real article thumbnail URL from RSS media tags, enclosures, or inline <img>."""
    candidates: list[str] = []
    for key in ("media_content", "media_thumbnail", "enclosures"):
        items = entry.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, Mapping):
                    u = item.get("url") or item.get("href")
                    mtype = str(item.get("type") or "")
                    if (
                        isinstance(u, str)
                        and u.strip()
                        and (not mtype or mtype.startswith("image/"))
                    ):
                        candidates.append(u.strip())

    links = entry.get("links")
    if isinstance(links, list):
        for lnk in links:
            if isinstance(lnk, Mapping) and str(lnk.get("type") or "").startswith("image/"):
                href = lnk.get("href")
                if isinstance(href, str) and href.strip():
                    candidates.append(href.strip())

    for html_key in ("summary", "description"):
        raw_html = entry.get(html_key)
        if isinstance(raw_html, str) and "<img" in raw_html.lower():
            for match in _IMG_SRC_RE.finditer(raw_html):
                candidates.append(match.group(1).strip())

    for cand in candidates:
        joined = urljoin(base_url, cand)
        if _SKIP_IMG_RE.search(joined):
            continue
        try:
            return validate_http_url(joined)
        except ValueError:
            continue
    return None


def _extract_entry_datetime(
    entry: Mapping[str, Any],
    *,
    parsed_key: str,
    raw_key: str,
) -> datetime | None:
    """Extract timestamp only when explicitly present, avoiding feedparser key aliasing."""
    if parsed_key in entry:
        dt = parse_datetime_utc(entry[parsed_key])
        if dt is not None:
            return dt
    if raw_key in entry:
        return parse_datetime_utc(entry[raw_key])
    return None


def _extract_entry_content(entry: Mapping[str, Any]) -> str | None:
    content_list = entry.get("content")
    if isinstance(content_list, list):
        parts: list[str] = []
        for item in content_list:
            if isinstance(item, Mapping):
                val = item.get("value")
                if isinstance(val, str) and val.strip():
                    parts.append(val)
        if parts:
            return sanitize_html_text(" ".join(parts), max_chars=8000)
    return None


def _extract_entry_url(entry: Mapping[str, Any], base_url: str) -> str | None:
    raw_link = entry.get("link")
    if not isinstance(raw_link, str) or not raw_link.strip():
        links = entry.get("links")
        if isinstance(links, list):
            for link_item in links:
                if isinstance(link_item, Mapping):
                    href = link_item.get("href")
                    if isinstance(href, str) and href.strip():
                        raw_link = href
                        break
    if not isinstance(raw_link, str) or not raw_link.strip():
        return None
    joined = urljoin(base_url, raw_link.strip())
    try:
        return validate_http_url(joined)
    except ValueError:
        return None


def _extract_origin_publisher(
    entry: Mapping[str, Any],
    source: SourceConfig,
) -> tuple[str | None, str | None]:
    """Read <source> tag (e.g. Google News RSS) without decoding or altering URLs."""
    source_tag = entry.get("source")
    origin_url: str | None = None
    if isinstance(source_tag, Mapping):
        raw_title = source_tag.get("title") or source_tag.get("value")
        raw_href = source_tag.get("href")
        if isinstance(raw_href, str) and raw_href.strip():
            try:
                origin_url = validate_http_url(raw_href.strip())
            except ValueError:
                origin_url = None
        if isinstance(raw_title, str) and raw_title.strip():
            cleaned = sanitize_html_text(raw_title, max_chars=200)
            if cleaned:
                return cleaned, origin_url

    if source.trust_tier != TrustTier.DISCOVERY_ONLY:
        fallback = source.attribution.strip() or source.name.strip()
        return (fallback or None), origin_url
    return None, origin_url


async def fetch_rss_source(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[list[RawArticle], SourceCrawlHealth]:
    """Fetch and parse an RSS/Atom feed source into RawArticle items."""
    fetched_at = utc_now()
    effective_etag = etag if etag is not None else source.etag
    effective_lm = last_modified if last_modified is not None else source.last_modified

    resp = await fetch_source_with_config(
        source,
        client,
        http_cfg,
        accept=_RSS_ACCEPT,
        etag=effective_etag,
        last_modified=effective_lm,
    )

    if resp.not_modified:
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=True,
                status_code=304,
                not_modified=True,
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    parsed = feedparser.parse(resp.content)
    entries = list(getattr(parsed, "entries", []) or [])
    bozo = bool(getattr(parsed, "bozo", False))
    version = str(getattr(parsed, "version", "") or "")

    if bozo and not entries:
        bozo_exc = getattr(parsed, "bozo_exception", None)
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error=f"Malformed RSS/Atom feed: {bozo_exc}",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    if not entries and not version:
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error="Response body is not a recognized RSS or Atom feed",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    articles: list[RawArticle] = []
    for entry in entries:
        if len(articles) >= source.max_items_per_run:
            break
        if not isinstance(entry, Mapping):
            continue

        item_url = _extract_entry_url(entry, resp.final_url)
        raw_title = entry.get("title")
        clean_title = (
            sanitize_html_text(raw_title, max_chars=500)
            if isinstance(raw_title, str)
            else None
        )
        if not item_url or not clean_title:
            continue

        raw_guid = entry.get("id") if "id" in entry else entry.get("guid")
        source_guid = (
            raw_guid.strip()
            if isinstance(raw_guid, str) and raw_guid.strip()
            else None
        )

        raw_summary = entry.get("summary") if "summary" in entry else entry.get("description")
        summary_clean = (
            sanitize_html_text(raw_summary, max_chars=4000)
            if isinstance(raw_summary, str)
            else None
        )
        content_clean = _extract_entry_content(entry)
        summary_raw, content_raw = apply_content_access_policy(
            source.content_access,
            summary_text=summary_clean,
            content_text=content_clean,
        )

        raw_author = entry.get("author")
        author = (
            sanitize_html_text(raw_author, max_chars=200)
            if isinstance(raw_author, str)
            else None
        )

        published_at = _extract_entry_datetime(
            entry,
            parsed_key="published_parsed",
            raw_key="published",
        )
        updated_at = _extract_entry_datetime(
            entry,
            parsed_key="updated_parsed",
            raw_key="updated",
        )

        origin_publisher, origin_url = _extract_origin_publisher(entry, source)
        entry_image_url = _extract_entry_image_url(entry, resp.final_url)
        metadata: dict[str, Any] = {}
        if origin_url:
            metadata["origin_url"] = origin_url
        if entry_image_url:
            metadata["image_url"] = entry_image_url
        if version:
            metadata["feed_version"] = version

        articles.append(
            RawArticle(
                source_id=source.id,
                source_name=source.name,
                source_type=source.type,
                trust_tier=source.trust_tier,
                content_access=source.content_access,
                source_guid=source_guid,
                url=item_url,
                title=clean_title,
                summary_raw=summary_raw,
                content_raw=content_raw,
                author=author,
                language=source.language,
                region=source.region,
                topics=list(source.topics),
                published_at=published_at,
                updated_at=updated_at,
                fetched_at=fetched_at,
                origin_publisher=origin_publisher,
                metadata=metadata,
            )
        )

    if bozo and not articles:
        bozo_exc = getattr(parsed, "bozo_exception", None)
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error=f"Malformed RSS/Atom feed yielded 0 valid items: {bozo_exc}",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    return (
        articles,
        SourceCrawlHealth(
            source_id=source.id,
            success=True,
            status_code=resp.status_code,
            not_modified=False,
            items_fetched=len(articles),
            etag=resp.etag or effective_etag,
            last_modified=resp.last_modified or effective_lm,
            fetched_at=fetched_at,
        ),
    )
