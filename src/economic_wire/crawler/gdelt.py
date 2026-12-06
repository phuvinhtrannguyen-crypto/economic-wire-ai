"""GDELT DOC 2.0 ArtList JSON fetcher with strict rate-limit and error handling."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import httpx

from economic_wire.config import HttpConfig
from economic_wire.crawler.registry import SourceCrawlHealth
from economic_wire.crawler.ssrf import (
    fetch_source_with_config,
    parse_datetime_utc,
    sanitize_html_text,
)
from economic_wire.models import RawArticle, SourceConfig, utc_now, validate_http_url

_GDELT_ACCEPT = "application/json, */*;q=0.5"


async def fetch_gdelt_source(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    lookback_hours: int = 48,
) -> tuple[list[RawArticle], SourceCrawlHealth]:
    """Fetch discovery articles from a GDELT DOC 2.0 ArtList JSON endpoint."""
    _ = lookback_hours  # Filtering by lookback_hours is enforced uniformly in registry
    fetched_at = utc_now()
    effective_etag = etag if etag is not None else source.etag
    effective_lm = last_modified if last_modified is not None else source.last_modified

    resp = await fetch_source_with_config(
        source,
        client,
        http_cfg,
        accept=_GDELT_ACCEPT,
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

    # GDELT occasionally returns plain-text rate-limit messages even on HTTP 200.
    try:
        payload = json.loads(resp.text)
    except json.JSONDecodeError as exc:
        snippet = resp.text.strip()[:200]
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error=f"GDELT returned non-JSON response ({exc}): {snippet}",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    if not isinstance(payload, Mapping):
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error="GDELT payload is not a JSON object",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    raw_articles = payload.get("articles")
    if raw_articles is None:
        raw_articles = []
    if not isinstance(raw_articles, list):
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error="GDELT payload 'articles' field is not a list",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    articles: list[RawArticle] = []
    for item in raw_articles:
        if len(articles) >= source.max_items_per_run:
            break
        if not isinstance(item, Mapping):
            continue

        raw_url = item.get("url")
        raw_title = item.get("title")
        if not isinstance(raw_url, str) or not isinstance(raw_title, str):
            continue

        try:
            item_url = validate_http_url(raw_url)
        except ValueError:
            continue

        clean_title = sanitize_html_text(raw_title, max_chars=500)
        if not clean_title:
            continue

        domain_raw = item.get("domain")
        origin_publisher = (
            domain_raw.strip().lower()
            if isinstance(domain_raw, str) and domain_raw.strip()
            else None
        )
        published_at = parse_datetime_utc(item.get("seendate"))

        metadata: dict[str, Any] = {}
        for meta_key in ("domain", "language", "sourcecountry"):
            val = item.get(meta_key)
            if isinstance(val, str) and val.strip():
                metadata[f"gdelt_{meta_key}"] = val.strip()

        articles.append(
            RawArticle(
                source_id=source.id,
                source_name=source.name,
                source_type=source.type,
                trust_tier=source.trust_tier,
                content_access=source.content_access,
                source_guid=item_url,
                url=item_url,
                title=clean_title,
                summary_raw=None,
                content_raw=None,
                language=source.language,
                region=source.region,
                topics=list(source.topics),
                published_at=published_at,
                updated_at=None,
                fetched_at=fetched_at,
                origin_publisher=origin_publisher,
                metadata=metadata,
            )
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
