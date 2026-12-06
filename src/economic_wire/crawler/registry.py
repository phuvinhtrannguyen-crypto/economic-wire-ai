"""Source registry override merging and concurrent per-host rate-limited crawl orchestrator."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from economic_wire.config import HttpConfig, parse_bool_strict
from economic_wire.models import (
    RawArticle,
    SourceConfig,
    SourceType,
    UtcDatetime,
    utc_now,
)

logger = logging.getLogger(__name__)


class SourceCrawlHealth(BaseModel):
    """Per-source crawl status and HTTP cache validator metadata."""

    source_id: str
    success: bool
    status_code: int | None = None
    not_modified: bool = False
    error: str | None = None
    items_fetched: int = 0
    etag: str | None = None
    last_modified: str | None = None
    fetched_at: UtcDatetime = Field(default_factory=utc_now)


class CrawlBatchResult(BaseModel):
    """Aggregated result of crawling all enabled sources in a run."""

    articles: list[RawArticle] = Field(default_factory=list)
    source_results: dict[str, SourceCrawlHealth] = Field(default_factory=dict)


def merge_source_overrides(
    sources: list[SourceConfig],
    db_overrides: dict[str, dict[str, Any]],
) -> list[SourceConfig]:
    """Merge safe DB state overrides (enabled, etag, last_modified) onto YAML sources.

    Security boundary: URL, type, trust_tier, content_access, and rate limits always
    remain governed by the checked-in YAML registry, never overwritten from DB rows.
    """
    merged: list[SourceConfig] = []
    for source in sources:
        override = db_overrides.get(source.id)
        if not override:
            merged.append(source.model_copy(deep=True))
            continue

        updates: dict[str, Any] = {}
        if "enabled" in override and override["enabled"] is not None:
            raw_enabled = override["enabled"]
            if isinstance(raw_enabled, bool):
                updates["enabled"] = raw_enabled
            elif isinstance(raw_enabled, str):
                try:
                    updates["enabled"] = parse_bool_strict(raw_enabled)
                except ValueError:
                    logger.warning(
                        "Ignoring invalid DB 'enabled' override for source %s: %r",
                        source.id,
                        raw_enabled,
                    )

        if "etag" in override:
            raw_etag = override["etag"]
            if raw_etag is None or isinstance(raw_etag, str):
                cleaned_etag = raw_etag.strip() if isinstance(raw_etag, str) else None
                updates["etag"] = cleaned_etag or None

        if "last_modified" in override:
            raw_lm = override["last_modified"]
            if raw_lm is None or isinstance(raw_lm, str):
                cleaned_lm = raw_lm.strip() if isinstance(raw_lm, str) else None
                updates["last_modified"] = cleaned_lm or None

        merged.append(source.model_copy(update=updates, deep=True))

    return merged


async def _dispatch_source_fetch(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    *,
    lookback_hours: int,
) -> tuple[list[RawArticle], SourceCrawlHealth]:
    from economic_wire.crawler.gdelt import fetch_gdelt_source
    from economic_wire.crawler.official_api import fetch_official_api_source
    from economic_wire.crawler.permitted_web import fetch_permitted_web_source
    from economic_wire.crawler.rss import fetch_rss_source

    if source.type == SourceType.RSS:
        return await fetch_rss_source(
            source,
            client,
            http_cfg,
            etag=source.etag,
            last_modified=source.last_modified,
        )
    if source.type == SourceType.OFFICIAL_API:
        return await fetch_official_api_source(
            source,
            client,
            http_cfg,
            etag=source.etag,
            last_modified=source.last_modified,
        )
    if source.type == SourceType.GDELT:
        return await fetch_gdelt_source(
            source,
            client,
            http_cfg,
            etag=source.etag,
            last_modified=source.last_modified,
            lookback_hours=lookback_hours,
        )
    if source.type == SourceType.PERMITTED_WEB:
        return await fetch_permitted_web_source(
            source,
            client,
            http_cfg,
            etag=source.etag,
            last_modified=source.last_modified,
        )
    raise ValueError(f"Unsupported source type {source.type!r} for source {source.id!r}")


async def crawl_all_sources(
    sources: list[SourceConfig],
    http_cfg: HttpConfig,
    *,
    source_state: dict[str, dict[str, Any]] | None = None,
    lookback_hours: int = 48,
    client: httpx.AsyncClient | None = None,
) -> CrawlBatchResult:
    """Crawl all enabled sources concurrently with global and per-host limits."""
    effective_sources = (
        merge_source_overrides(sources, source_state)
        if source_state is not None
        else [s.model_copy(deep=True) for s in sources]
    )
    enabled_sources = [src for src in effective_sources if src.enabled]
    if not enabled_sources:
        return CrawlBatchResult()

    global_sem = asyncio.Semaphore(http_cfg.global_concurrency)
    host_sems: dict[str, asyncio.Semaphore] = defaultdict(
        lambda: asyncio.Semaphore(http_cfg.per_host_concurrency)
    )
    host_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
    host_next_allowed: dict[str, float] = {}

    async def _run_one(
        source: SourceConfig,
        active_client: httpx.AsyncClient,
    ) -> tuple[list[RawArticle], SourceCrawlHealth]:
        host = urlsplit(source.url).netloc.lower()
        host_sem = host_sems[host]
        host_lock = host_locks[host]
        min_interval = max(
            source.rate_limit.min_interval_seconds,
            60.0 / source.rate_limit.requests_per_minute,
        )

        async with global_sem, host_sem:
            async with host_lock:
                now_mono = time.monotonic()
                next_allowed = host_next_allowed.get(host, 0.0)
                if next_allowed > now_mono:
                    await asyncio.sleep(next_allowed - now_mono)
                host_next_allowed[host] = time.monotonic() + min_interval

            try:
                return await _dispatch_source_fetch(
                    source,
                    active_client,
                    http_cfg,
                    lookback_hours=lookback_hours,
                )
            except Exception as exc:
                status_code: int | None = None
                resp = getattr(exc, "response", None)
                if resp is not None:
                    raw_code = getattr(resp, "status_code", None)
                    if isinstance(raw_code, int):
                        status_code = raw_code
                logger.warning("Source %s crawl failed: %s", source.id, exc)
                return (
                    [],
                    SourceCrawlHealth(
                        source_id=source.id,
                        success=False,
                        status_code=status_code,
                        error=f"{type(exc).__name__}: {exc}",
                        items_fetched=0,
                        etag=source.etag,
                        last_modified=source.last_modified,
                        fetched_at=utc_now(),
                    ),
                )

    owned_client: httpx.AsyncClient | None = None
    if client is None:
        owned_client = httpx.AsyncClient(
            follow_redirects=False,
            timeout=httpx.Timeout(float(http_cfg.timeout_seconds)),
        )
        active_client = owned_client
    else:
        active_client = client

    try:
        results = await asyncio.gather(*(_run_one(src, active_client) for src in enabled_sources))
    finally:
        if owned_client is not None:
            await owned_client.aclose()

    cutoff = utc_now() - timedelta(hours=lookback_hours) if lookback_hours > 0 else None
    all_articles: list[RawArticle] = []
    source_results: dict[str, SourceCrawlHealth] = {}

    for src, (fetched_articles, health) in zip(enabled_sources, results, strict=True):
        source_results[src.id] = health
        for article in fetched_articles:
            ref_ts = article.published_at or article.updated_at
            if cutoff is not None and ref_ts is not None and ref_ts < cutoff:
                continue
            all_articles.append(article)

    return CrawlBatchResult(articles=all_articles, source_results=source_results)
