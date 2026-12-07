"""On-demand full-text enrichment for permitted primary/excerpt candidate articles."""

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

import httpx
import trafilatura

from economic_wire.config import HttpConfig
from economic_wire.crawler.permitted_web import check_robots_allowed
from economic_wire.crawler.ssrf import build_request_headers, safe_fetch_bytes
from economic_wire.models import (
    ContentAccess,
    EventCluster,
    NormalizedArticle,
    TrustTier,
    validate_http_url,
)
from economic_wire.pipeline.normalize import sanitize_untrusted_text

logger = logging.getLogger(__name__)

_HTML_ACCEPT = "text/html, application/xhtml+xml;q=0.9, */*;q=0.5"
_OG_IMAGE_RE = re.compile(
    r'<meta\b[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']'
    r'|<meta\b[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    re.IGNORECASE,
)


def _extract_og_image(html: str, base_url: str) -> str | None:
    match = _OG_IMAGE_RE.search(html[:35000])
    if not match:
        return None
    raw = (match.group(1) or match.group(2) or "").strip()
    if not raw or raw.lower().endswith((".svg", ".gif")):
        return None
    try:
        return validate_http_url(urljoin(base_url, raw))
    except ValueError:
        return None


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

                og_img = art.image_url or _extract_og_image(resp.text, resp.final_url)
                extracted = trafilatura.extract(
                    resp.text,
                    url=resp.final_url,
                    include_comments=False,
                    include_tables=True,
                    favor_precision=True,
                )
                if not extracted or len(extracted.strip()) < 160:
                    if og_img and not art.image_url:
                        updated_art = art.model_copy(update={"image_url": og_img})
                        updated_map[str(art.id)] = updated_art
                        enriched_articles.append(updated_art)
                    continue

                cap = (
                    max_chars
                    if art.content_access == ContentAccess.PERMITTED_FULLTEXT
                    else min(max_chars, 2400)
                )
                clean_body, inj_flagged = sanitize_untrusted_text(extracted, max_chars=cap)
                if len(clean_body) <= len(art.content_excerpt) and og_img == art.image_url:
                    continue

                updated_art = art.model_copy(
                    update={
                        "content_excerpt": (
                            clean_body
                            if len(clean_body) > len(art.content_excerpt)
                            else art.content_excerpt
                        ),
                        "image_url": og_img,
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
