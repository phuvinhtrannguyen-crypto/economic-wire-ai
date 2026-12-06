"""On-demand full-text enrichment for permitted primary/excerpt candidate articles."""

from __future__ import annotations

import logging

import httpx
import trafilatura

from economic_wire.config import HttpConfig
from economic_wire.crawler.permitted_web import check_robots_allowed
from economic_wire.crawler.ssrf import build_request_headers, safe_fetch_bytes
from economic_wire.models import ContentAccess, EventCluster, NormalizedArticle, TrustTier
from economic_wire.pipeline.normalize import sanitize_untrusted_text

logger = logging.getLogger(__name__)

_HTML_ACCEPT = "text/html, application/xhtml+xml;q=0.9, */*;q=0.5"


def _eligible_for_enrichment(article: NormalizedArticle) -> bool:
    if len(article.content_excerpt.strip()) >= 600:
        return False
    if article.is_discovery_only or article.trust_tier == TrustTier.DISCOVERY_ONLY:
        return False
    if article.content_access == ContentAccess.PERMITTED_FULLTEXT:
        return True
    return bool(
        article.trust_tier == TrustTier.OFFICIAL_PRIMARY
        and article.content_access == ContentAccess.PERMITTED_EXCERPT
    )


async def enrich_cluster_articles(
    cluster: EventCluster,
    http_cfg: HttpConfig,
    *,
    max_chars: int = 4500,
    client: httpx.AsyncClient | None = None,
) -> tuple[EventCluster, list[NormalizedArticle]]:
    """Fetch permitted full-text bodies for top candidate cluster articles safely.

    Respects `robots.txt`, SSRF protections, byte caps, and prompt-injection sanitization.
    Never fails the pipeline if an individual page blocks or times out.
    """
    targets = [a for a in cluster.articles if _eligible_for_enrichment(a)]
    if not targets:
        return cluster, []

    owns_client = client is None
    active_client = client or httpx.AsyncClient(follow_redirects=False)
    enriched_articles: list[NormalizedArticle] = []
    updated_map: dict[str, NormalizedArticle] = {}

    try:
        for art in targets[:2]:
            try:
                if http_cfg.robots_txt_enabled:
                    allowed, _ = await check_robots_allowed(
                        art.canonical_url, active_client, http_cfg
                    )
                    if not allowed:
                        continue

                headers = build_request_headers(http_cfg, accept=_HTML_ACCEPT)
                resp = await safe_fetch_bytes(
                    active_client,
                    art.canonical_url,
                    max_bytes=http_cfg.max_response_bytes,
                    max_redirects=http_cfg.max_redirects,
                    headers=headers,
                    timeout=min(float(http_cfg.timeout_seconds), 10.0),
                )
                if resp.status_code != 200 or not resp.text.strip():
                    continue

                extracted = trafilatura.extract(
                    resp.text,
                    url=resp.final_url,
                    include_comments=False,
                    include_tables=True,
                    favor_precision=True,
                )
                if not extracted or len(extracted.strip()) < 160:
                    continue

                cap = (
                    max_chars
                    if art.content_access == ContentAccess.PERMITTED_FULLTEXT
                    else min(max_chars, 2400)
                )
                clean_body, inj_flagged = sanitize_untrusted_text(extracted, max_chars=cap)
                if len(clean_body) <= len(art.content_excerpt):
                    continue

                updated_art = art.model_copy(
                    update={
                        "content_excerpt": clean_body,
                        "prompt_injection_flagged": art.prompt_injection_flagged or inj_flagged,
                    }
                )
                updated_map[str(art.id)] = updated_art
                enriched_articles.append(updated_art)
            except Exception as exc:
                logger.debug("Full-text enrichment skipped for %s: %s", art.canonical_url, exc)
                continue
    finally:
        if owns_client:
            await active_client.aclose()

    if not updated_map:
        return cluster, []

    merged_articles = [updated_map.get(str(a.id), a) for a in cluster.articles]
    return cluster.model_copy(update={"articles": merged_articles}), enriched_articles
