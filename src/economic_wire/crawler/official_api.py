"""Official JSON API fetcher supporting World Bank API v2 and generic JSON feeds."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urljoin

import httpx

from economic_wire.config import HttpConfig
from economic_wire.crawler.registry import SourceCrawlHealth
from economic_wire.crawler.ssrf import (
    apply_content_access_policy,
    fetch_source_with_config,
    parse_datetime_utc,
    sanitize_html_text,
)
from economic_wire.models import RawArticle, SourceConfig, utc_now, validate_http_url

_JSON_ACCEPT = "application/json, application/feed+json;q=0.9, */*;q=0.5"


def _unwrap_json_text(val: Any) -> str | None:
    if isinstance(val, str):
        return val
    if isinstance(val, Mapping):
        for key in ("cdata!", "text", "value", "#text"):
            inner = val.get(key)
            if isinstance(inner, str):
                return inner
    return None


def _extract_json_items(payload: Any) -> list[Mapping[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if not isinstance(payload, Mapping):
        return []

    # World Bank v2: {"documents": {"12345": {...}, "facets": {...}}} or list
    docs = payload.get("documents")
    if isinstance(docs, Mapping):
        items: list[Mapping[str, Any]] = []
        for key, value in docs.items():
            if key == "facets" or not isinstance(value, Mapping):
                continue
            if any(k in value for k in ("title", "url", "id", "lnchdt", "docdt")):
                items.append(value)
        if items:
            return items
    elif isinstance(docs, list):
        return [item for item in docs if isinstance(item, Mapping)]

    for container_key in ("items", "articles", "releases", "results", "records", "data"):
        candidate = payload.get(container_key)
        if isinstance(candidate, list):
            return [item for item in candidate if isinstance(item, Mapping)]

    return []


def _first_present(item: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in item and item[key] is not None:
            return item[key]
    return None


async def fetch_official_api_source(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[list[RawArticle], SourceCrawlHealth]:
    """Fetch and normalize items from an official JSON API source."""
    fetched_at = utc_now()
    effective_etag = etag if etag is not None else source.etag
    effective_lm = last_modified if last_modified is not None else source.last_modified

    resp = await fetch_source_with_config(
        source,
        client,
        http_cfg,
        accept=_JSON_ACCEPT,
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

    try:
        payload = json.loads(resp.text)
    except json.JSONDecodeError as exc:
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error=f"Invalid JSON payload: {exc}",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    raw_items = _extract_json_items(payload)
    articles: list[RawArticle] = []

    for item in raw_items:
        if len(articles) >= source.max_items_per_run:
            break

        raw_title = _unwrap_json_text(
            _first_present(item, ("title", "headline", "name", "display_title"))
        )
        clean_title = sanitize_html_text(raw_title, max_chars=500)
        raw_url = _unwrap_json_text(
            _first_present(item, ("url", "link", "href", "html_url", "external_url"))
        )
        if not clean_title or not raw_url:
            continue

        try:
            item_url = validate_http_url(urljoin(resp.final_url, raw_url.strip()))
        except ValueError:
            continue

        raw_guid = _unwrap_json_text(_first_present(item, ("id", "guid", "uuid")))
        source_guid = raw_guid.strip() if raw_guid and raw_guid.strip() else None

        raw_summary = _unwrap_json_text(
            _first_present(
                item,
                ("summary", "descr", "description", "abstract", "abstracts", "excerpt"),
            )
        )
        raw_content = _unwrap_json_text(
            _first_present(item, ("content_text", "content_html", "content", "body"))
        )

        summary_clean = sanitize_html_text(raw_summary, max_chars=4000)
        content_clean = sanitize_html_text(raw_content, max_chars=8000)
        summary_raw, content_raw = apply_content_access_policy(
            source.content_access,
            summary_text=summary_clean,
            content_text=content_clean,
        )

        published_at = parse_datetime_utc(
            _first_present(
                item,
                (
                    "published_at",
                    "date_published",
                    "pubDate",
                    "lnchdt",
                    "docdt",
                    "published",
                    "date",
                ),
            )
        )
        updated_at = parse_datetime_utc(
            _first_present(item, ("updated_at", "date_modified", "updated"))
        )

        raw_author = _unwrap_json_text(_first_present(item, ("author", "byline")))
        if not raw_author and isinstance(item.get("authors"), list):
            author_names = [
                str(a.get("name"))
                for a in item["authors"]
                if isinstance(a, Mapping) and a.get("name")
            ]
            raw_author = ", ".join(author_names) if author_names else None
        author = sanitize_html_text(raw_author, max_chars=200)

        origin_publisher = source.attribution.strip() or source.name.strip() or None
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
                metadata={"api_format": "json"},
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
