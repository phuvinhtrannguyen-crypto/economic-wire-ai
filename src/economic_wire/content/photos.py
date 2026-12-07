"""Real-world editorial photo suggestion engine (source RSS/OG photo + Wikimedia Commons API)."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote_plus

import httpx

from economic_wire.models import EventCluster, SuggestedImage, Topic, validate_http_url

logger = logging.getLogger(__name__)

_WIKIMEDIA_API = "https://commons.wikimedia.org/w/api.php"
_BAD_FILENAME_RE = re.compile(
    r"(?:\.svg$|\.pdf$|\.tif$|\.tiff$|\.gif$|\.webm$|\.ogv$|logo|icon|coat_of_arms|"
    r"flag_of|map_of|diagram|chart|graph|signature|seal_of|blank)",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")

# Reliable concise 2-3 word Wikimedia Commons photo queries by Region & Topic
_REGION_PHOTO_FALLBACKS: dict[str, str] = {
    "US": "Federal Reserve Washington",
    "JP": "Bank of Japan",
    "VN": "Ho Chi Minh City",
    "EU": "European Central Bank",
    "UK": "Bank of England",
    "GLOBAL": "New York Stock Exchange",
}

_TOPIC_PHOTO_FALLBACKS: dict[Topic, str] = {
    Topic.MONETARY_POLICY: "Federal Reserve",
    Topic.INFLATION: "Supermarket groceries",
    Topic.JOBS: "Financial district",
    Topic.GDP: "Container ship port",
    Topic.FX: "US Dollar banknotes",
    Topic.GOLD: "Gold bars",
    Topic.EQUITIES: "New York Stock Exchange",
    Topic.CRYPTO: "Bitcoin",
    Topic.TRADE: "Container ship",
    Topic.CORPORATE: "Semiconductor wafer",
    Topic.OTHER: "Financial district",
}

_WIKI_FILLER_WORDS = frozenset(
    {
        "press",
        "conference",
        "podium",
        "photo",
        "photography",
        "editorial",
        "news",
        "report",
        "screens",
        "board",
        "display",
        "modern",
        "high",
        "resolution",
        "official",
        "headquarters",
        "building",
        "interior",
        "exterior",
        "view",
    }
)


def _compact_for_wikimedia(query: str) -> str:
    """Distill a 5-7 word Google Images query into 2-3 core nouns for MediaWiki search."""
    words = [w for w in re.findall(r"[A-Za-z0-9'-]+", query) if w.lower() not in _WIKI_FILLER_WORDS]
    if not words:
        words = re.findall(r"[A-Za-z0-9'-]+", query)
    return " ".join(words[:3]).strip()


def build_google_image_search_url(query: str) -> str:
    """Build a direct Google Images URL pre-filtered to large landscape photos."""
    q = quote_plus(query.strip())
    return f"https://www.google.com/search?tbm=isch&tbs=isz:l,iar:w&q={q}"


def default_image_queries_for_cluster(
    cluster: EventCluster,
    ai_queries: list[str] | None = None,
) -> list[str]:
    """Return 3 clean, deduplicated Google Images search queries for a cluster."""
    out: list[str] = []
    for raw in ai_queries or []:
        cleaned = " ".join(raw.strip().split())
        if len(cleaned) >= 4 and cleaned.lower() not in {x.lower() for x in out}:
            out.append(cleaned)
        if len(out) >= 3:
            return out

    reg_q = _REGION_PHOTO_FALLBACKS.get(cluster.region.upper(), _REGION_PHOTO_FALLBACKS["GLOBAL"])
    top_q = _TOPIC_PHOTO_FALLBACKS.get(cluster.topic, _TOPIC_PHOTO_FALLBACKS[Topic.OTHER])
    for fallback in (top_q, reg_q, f"{cluster.region} economy financial market"):
        if fallback.lower() not in {x.lower() for x in out}:
            out.append(fallback)
        if len(out) >= 3:
            break
    return out[:3]


def extract_cluster_source_images(cluster: EventCluster) -> list[SuggestedImage]:
    """Collect real `image_url` thumbnails extracted directly from the cluster's source articles."""
    found: list[SuggestedImage] = []
    seen: set[str] = set()
    for art in cluster.articles:
        if not art.image_url:
            continue
        try:
            valid = validate_http_url(art.image_url)
        except ValueError:
            continue
        if valid in seen or _BAD_FILENAME_RE.search(valid):
            continue
        seen.add(valid)
        src_label = art.source_name or art.origin_publisher or art.source_id
        found.append(
            SuggestedImage(
                url=valid,
                thumb_url=valid,
                title=art.title[:110],
                source=f"Source article ({src_label})",
                license="Editorial source preview",
            )
        )
    return found


async def fetch_wikimedia_photos(
    queries: list[str],
    *,
    max_results: int = 4,
    client: httpx.AsyncClient | None = None,
) -> list[SuggestedImage]:
    """Search Wikimedia Commons for real high-res editorial/news photographs (zero API key)."""
    if not queries or max_results <= 0:
        return []

    owns_client = client is None
    active_client = client or httpx.AsyncClient(
        timeout=8.0,
        headers={"User-Agent": "EconomicWireAI/0.2 (https://github.com/economic-wire-ai)"},
    )
    results: list[SuggestedImage] = []
    seen_urls: set[str] = set()

    try:
        for query in queries[:4]:
            if len(results) >= max_results:
                break
            compact_q = _compact_for_wikimedia(query)
            if len(compact_q) < 3:
                continue
            params = {
                "action": "query",
                "generator": "search",
                "gsrnamespace": "6",
                "gsrsearch": f"{compact_q} filetype:bitmap",
                "gsrlimit": "8",
                "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata",
                "iiurlwidth": "1280",
                "format": "json",
            }
            try:
                resp = await active_client.get(_WIKIMEDIA_API, params=params)
                if resp.status_code != 200:
                    continue
                payload: dict[str, Any] = resp.json()
            except Exception as exc:
                logger.debug("Wikimedia photo lookup skipped for %r: %s", query, exc)
                continue

            pages = (payload.get("query") or {}).get("pages") or {}
            if not isinstance(pages, dict):
                continue

            for page in pages.values():
                if len(results) >= max_results:
                    break
                if not isinstance(page, dict):
                    continue
                title = str(page.get("title") or "").replace("File:", "").strip()
                if not title or _BAD_FILENAME_RE.search(title):
                    continue
                infos = page.get("imageinfo") or []
                if not infos or not isinstance(infos[0], dict):
                    continue
                info = infos[0]
                mime = str(info.get("mime") or "")
                width = int(info.get("width") or 0)
                height = int(info.get("height") or 0)
                if mime not in {"image/jpeg", "image/png", "image/webp"}:
                    continue
                if width < 640 or height < 360 or width < height:
                    # Prefer landscape photos that look clean on X timeline
                    continue

                full_url = str(info.get("thumburl") or info.get("url") or "").strip()
                if not full_url or full_url in seen_urls:
                    continue
                try:
                    validate_http_url(full_url)
                except ValueError:
                    continue

                ext = info.get("extmetadata") or {}
                lic_raw = ""
                if isinstance(ext, dict):
                    lic_obj = ext.get("LicenseShortName") or {}
                    if isinstance(lic_obj, dict):
                        lic_raw = _HTML_TAG_RE.sub("", str(lic_obj.get("value") or "")).strip()

                seen_urls.add(full_url)
                results.append(
                    SuggestedImage(
                        url=full_url,
                        thumb_url=full_url,
                        title=re.sub(r"\.[a-zA-Z0-9]{3,4}$", "", title)[:100],
                        source="Wikimedia Commons",
                        license=lic_raw or "CC / Public Domain",
                    )
                )
    finally:
        if owns_client:
            await active_client.aclose()

    return results


async def suggest_real_photos_for_cluster(
    cluster: EventCluster,
    ai_queries: list[str] | None = None,
    *,
    fetch_remote: bool = True,
    client: httpx.AsyncClient | None = None,
) -> tuple[str | None, list[SuggestedImage], list[str]]:
    """Return `(primary_photo_url, suggested_images, google_search_queries)` for a draft."""
    queries = default_image_queries_for_cluster(cluster, ai_queries)
    suggestions = extract_cluster_source_images(cluster)

    if fetch_remote:
        # Include English query fallbacks when AI queries are non-ASCII so Wikimedia matches well
        wiki_queries = list(queries)
        fallback_en = default_image_queries_for_cluster(cluster, None)
        for fb in fallback_en:
            if fb not in wiki_queries:
                wiki_queries.append(fb)
        wiki_photos = await fetch_wikimedia_photos(
            wiki_queries,
            max_results=max(2, 5 - len(suggestions)),
            client=client,
        )
        seen = {s.url for s in suggestions}
        for wp in wiki_photos:
            if wp.url not in seen:
                suggestions.append(wp)
                seen.add(wp.url)

    primary_url = suggestions[0].url if suggestions else None
    return primary_url, suggestions[:6], queries
