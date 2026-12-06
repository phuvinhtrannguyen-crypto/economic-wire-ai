"""Live source audit script for verifying Economic Wire AI candidate sources."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from economic_wire.config import HttpConfig, load_config  # noqa: E402
from economic_wire.crawler.gdelt import fetch_gdelt_source  # noqa: E402
from economic_wire.crawler.official_api import fetch_official_api_source  # noqa: E402
from economic_wire.crawler.permitted_web import (  # noqa: E402
    check_robots_allowed,
    fetch_permitted_web_source,
)
from economic_wire.crawler.registry import SourceCrawlHealth  # noqa: E402
from economic_wire.crawler.rss import fetch_rss_source  # noqa: E402
from economic_wire.models import RawArticle, SourceConfig, SourceType  # noqa: E402


class SourceAuditResult(BaseModel):
    """Structured live audit outcome for one candidate source."""

    source_id: str
    name: str
    source_type: SourceType
    url: str
    trust_tier: str
    content_access: str
    passed: bool
    http_status: int | None = None
    final_url: str | None = None
    content_type: str | None = None
    robots_allowed: bool | None = None
    robots_note: str | None = None
    items_count: int = 0
    newest_item_at: datetime | None = None
    sample_title: str | None = None
    latency_ms: float = 0.0
    etag: str | None = None
    last_modified: str | None = None
    error: str | None = None


async def _fetch_by_type(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
) -> tuple[list[RawArticle], SourceCrawlHealth]:
    if source.type == SourceType.RSS:
        return await fetch_rss_source(source, client, http_cfg)
    if source.type == SourceType.OFFICIAL_API:
        return await fetch_official_api_source(source, client, http_cfg)
    if source.type == SourceType.GDELT:
        return await fetch_gdelt_source(source, client, http_cfg)
    if source.type == SourceType.PERMITTED_WEB:
        return await fetch_permitted_web_source(source, client, http_cfg)
    raise ValueError(f"Unsupported source type: {source.type!r}")


async def audit_single_source(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    captured_meta: dict[str, Any],
) -> SourceAuditResult:
    """Run full live audit against one SourceConfig with a single target fetch."""
    started = time.perf_counter()
    robots_allowed: bool | None = None
    robots_note: str | None = None

    if source.type != SourceType.PERMITTED_WEB and http_cfg.robots_txt_enabled:
        robots_allowed, robots_note = await check_robots_allowed(source.url, client, http_cfg)

    captured_meta.clear()
    articles: list[RawArticle] = []
    health: SourceCrawlHealth | None = None
    error_msg: str | None = None

    try:
        articles, health = await _fetch_by_type(source, client, http_cfg)
    except httpx.HTTPStatusError as exc:
        body_preview = exc.response.text[:160].replace("\n", " ").strip()
        error_msg = f"HTTP {exc.response.status_code}: {body_preview}"
    except Exception as exc:
        error_msg = f"{type(exc).__name__}: {exc}"

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)

    if source.type == SourceType.PERMITTED_WEB:
        if health is not None and not health.success and "robots.txt" in (health.error or ""):
            robots_allowed = False
            robots_note = health.error
        elif health is not None:
            robots_allowed = True

    http_status: int | None = captured_meta.get("status_code")
    final_url: str | None = captured_meta.get("final_url")
    content_type: str | None = captured_meta.get("content_type")

    if health is not None:
        if health.status_code is not None:
            http_status = health.status_code
        if not health.success:
            error_msg = health.error or error_msg

    timestamps = [a.published_at or a.updated_at for a in articles]
    valid_ts = [ts for ts in timestamps if ts is not None]
    newest_ts = max(valid_ts) if valid_ts else None
    sample_title = articles[0].title if articles else None

    passed = bool(
        health is not None
        and health.success
        and len(articles) > 0
        and (source.type != SourceType.PERMITTED_WEB or robots_allowed is not False)
    )
    if health is not None and health.success and len(articles) == 0 and error_msg is None:
        error_msg = "0 articles parsed from response"

    return SourceAuditResult(
        source_id=source.id,
        name=source.name,
        source_type=source.type,
        url=source.url,
        trust_tier=source.trust_tier.value,
        content_access=source.content_access.value,
        passed=passed,
        http_status=http_status,
        final_url=final_url,
        content_type=content_type,
        robots_allowed=robots_allowed,
        robots_note=robots_note,
        items_count=len(articles),
        newest_item_at=newest_ts,
        sample_title=sample_title,
        latency_ms=elapsed_ms,
        etag=health.etag if health else None,
        last_modified=health.last_modified if health else None,
        error=error_msg,
    )


async def audit_all_sources(
    sources: list[SourceConfig],
    http_cfg: HttpConfig,
) -> list[SourceAuditResult]:
    """Audit all candidate sources while respecting per-host politeness."""
    host_last_hit: dict[str, float] = {}
    results: list[SourceAuditResult] = []
    captured_meta: dict[str, Any] = {}

    async def _on_response(response: httpx.Response) -> None:
        if response.url.path != "/robots.txt":
            captured_meta["status_code"] = response.status_code
            captured_meta["final_url"] = str(response.url)
            captured_meta["content_type"] = response.headers.get("content-type")

    async with httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(float(http_cfg.timeout_seconds)),
        event_hooks={"response": [_on_response]},
    ) as client:
        for source in sources:
            host = urlsplit(source.url).netloc.lower()
            now_mono = time.monotonic()
            prev = host_last_hit.get(host)
            if prev is not None:
                wait = max(0.0, 2.0 - (now_mono - prev))
                if wait > 0:
                    await asyncio.sleep(wait)

            result = await audit_single_source(source, client, http_cfg, captured_meta)
            host_last_hit[host] = time.monotonic()
            results.append(result)

    return results


def _format_summary_line(res: SourceAuditResult) -> str:
    badge = "PASS" if res.passed else "FAIL"
    status_str = str(res.http_status) if res.http_status is not None else "-"
    newest_str = res.newest_item_at.isoformat() if res.newest_item_at else "-"
    detail = res.sample_title[:60] if res.passed and res.sample_title else (res.error or "-")
    return (
        f"[{badge}] {res.source_id:<20} | status={status_str:<4} | items={res.items_count:<3} "
        f"| {res.latency_ms:>7.1f}ms | newest={newest_str:<25} | {detail}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit candidate sources in config/sources.yaml against live endpoints."
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=REPO_ROOT / "config",
        help="Path to directory containing sources.yaml and settings.yaml",
    )
    parser.add_argument(
        "--only",
        type=str,
        default="",
        help="Comma-separated list of source IDs to audit",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=0,
        help="Optional timeout override in seconds",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write full JSON audit results",
    )
    args = parser.parse_args(argv)

    cfg = load_config(args.config_dir)
    http_cfg = cfg.settings.http
    if args.timeout > 0:
        http_cfg = http_cfg.model_copy(update={"timeout_seconds": args.timeout})

    sources = cfg.sources
    if args.only.strip():
        wanted = {s.strip() for s in args.only.split(",") if s.strip()}
        sources = [s for s in sources if s.id in wanted]

    results = asyncio.run(audit_all_sources(sources, http_cfg))
    passed_count = sum(1 for r in results if r.passed)
    failed_count = len(results) - passed_count
    print(f"Audited {len(results)} sources: {passed_count} passed, {failed_count} failed")
    for res in results:
        print(_format_summary_line(res))

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        payload: list[dict[str, Any]] = [r.model_dump(mode="json") for r in results]
        args.json_out.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"Wrote JSON report to {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
