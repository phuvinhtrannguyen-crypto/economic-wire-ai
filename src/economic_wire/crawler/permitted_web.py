"""Permitted static HTML fetcher with strict robots.txt enforcement and trafilatura."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura

from economic_wire.config import HttpConfig
from economic_wire.crawler.registry import SourceCrawlHealth
from economic_wire.crawler.ssrf import (
    apply_content_access_policy,
    build_request_headers,
    fetch_source_with_config,
    parse_datetime_utc,
    safe_fetch_bytes,
    sanitize_html_text,
)
from economic_wire.models import (
    ContentAccess,
    RawArticle,
    SourceConfig,
    utc_now,
    validate_http_url,
)

_HTML_ACCEPT = "text/html, application/xhtml+xml;q=0.9, */*;q=0.5"
_NAV_ANCESTORS = frozenset({"nav", "header", "footer", "aside", "script", "style", "noscript"})
_CONTAINER_TAGS = frozenset({"li", "article", "tr", "div", "section"})
_PRESS_HINTS = (
    "/news",
    "/press",
    "/release",
    "/media",
    "/statistic",
    "/thong-cao",
    "/tin-tuc",
    "/su-kien",
    "/thong-bao",
    "/article",
    "/post",
)
_DATE_TEXT_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+\d{4})\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _ParsedAnchor:
    href: str
    text: str
    in_article: bool
    in_nav: bool
    nearby_date: datetime | None


class _StaticHTMLIndexParser(HTMLParser):
    """Extract page metadata, <article> presence, and static links without executing JS."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta_tags: dict[str, str] = {}
        self.page_title: str | None = None
        self.h1_title: str | None = None
        self.first_time_attr: datetime | None = None
        self.has_article_tag: bool = False
        self.anchors: list[_ParsedAnchor] = []

        self._tag_stack: list[str] = []
        self._capture_title = False
        self._title_chunks: list[str] = []
        self._capture_h1 = False
        self._h1_chunks: list[str] = []
        self._active_anchor_href: str | None = None
        self._active_anchor_chunks: list[str] = []
        self._active_anchor_in_article = False
        self._active_anchor_in_nav = False
        self._container_dates: list[tuple[int, datetime | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        self._tag_stack.append(lowered)

        if lowered == "article":
            self.has_article_tag = True

        if lowered in _CONTAINER_TAGS:
            self._container_dates.append((len(self._tag_stack), None))

        if lowered == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            content = attr_map.get("content", "").strip()
            if key and content and key not in self.meta_tags:
                self.meta_tags[key] = content

        elif lowered == "title" and self.page_title is None:
            self._capture_title = True
            self._title_chunks = []

        elif lowered == "h1" and self.h1_title is None:
            self._capture_h1 = True
            self._h1_chunks = []

        elif lowered == "time":
            dt = parse_datetime_utc(attr_map.get("datetime"))
            if dt is not None:
                if self.first_time_attr is None:
                    self.first_time_attr = dt
                if self._container_dates:
                    depth, existing = self._container_dates[-1]
                    if existing is None:
                        self._container_dates[-1] = (depth, dt)

        elif lowered == "a":
            href = attr_map.get("href", "").strip()
            if href:
                self._active_anchor_href = href
                self._active_anchor_chunks = []
                self._active_anchor_in_article = "article" in self._tag_stack
                self._active_anchor_in_nav = any(t in _NAV_ANCESTORS for t in self._tag_stack)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered == "title" and self._capture_title:
            self._capture_title = False
            cleaned = sanitize_html_text("".join(self._title_chunks), max_chars=400)
            if cleaned:
                self.page_title = cleaned

        elif lowered == "h1" and self._capture_h1:
            self._capture_h1 = False
            cleaned = sanitize_html_text("".join(self._h1_chunks), max_chars=400)
            if cleaned:
                self.h1_title = cleaned

        elif lowered == "a" and self._active_anchor_href is not None:
            text = sanitize_html_text("".join(self._active_anchor_chunks), max_chars=300) or ""
            nearby_date = self._current_container_date()
            self.anchors.append(
                _ParsedAnchor(
                    href=self._active_anchor_href,
                    text=text,
                    in_article=self._active_anchor_in_article,
                    in_nav=self._active_anchor_in_nav,
                    nearby_date=nearby_date,
                )
            )
            self._active_anchor_href = None
            self._active_anchor_chunks = []

        if self._tag_stack:
            stack_len = len(self._tag_stack)
            if self._container_dates and self._container_dates[-1][0] >= stack_len:
                self._container_dates.pop()
            if self._tag_stack[-1] == lowered:
                self._tag_stack.pop()
            elif lowered in self._tag_stack:
                while self._tag_stack and self._tag_stack[-1] != lowered:
                    self._tag_stack.pop()
                if self._tag_stack:
                    self._tag_stack.pop()

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._capture_title:
            self._title_chunks.append(data)
        if self._capture_h1:
            self._h1_chunks.append(data)
        if self._active_anchor_href is not None:
            self._active_anchor_chunks.append(data)
        if self._container_dates:
            depth, existing = self._container_dates[-1]
            if existing is None:
                match = _DATE_TEXT_RE.search(data)
                if match:
                    parsed = _parse_loose_date(match.group(1))
                    if parsed is not None:
                        self._container_dates[-1] = (depth, parsed)

    def _current_container_date(self) -> datetime | None:
        for _, dt in reversed(self._container_dates):
            if dt is not None:
                return dt
        return None


def _parse_loose_date(raw: str) -> datetime | None:
    parsed = parse_datetime_utc(raw)
    if parsed is not None:
        return parsed
    for fmt in ("%d/%m/%Y", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return parse_datetime_utc(datetime.strptime(raw.strip(), fmt))
        except ValueError:
            continue
    return None


async def check_robots_allowed(
    target_url: str,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
) -> tuple[bool, str | None]:
    """Verify whether target_url is allowed for http_cfg.user_agent by robots.txt."""
    parsed = urlsplit(target_url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    headers = build_request_headers(http_cfg, accept="text/plain, */*;q=0.5")

    try:
        robots_resp = await safe_fetch_bytes(
            client,
            robots_url,
            max_bytes=min(http_cfg.max_response_bytes, 524_288),
            max_redirects=http_cfg.max_redirects,
            headers=headers,
            timeout=float(http_cfg.timeout_seconds),
            retry_max_attempts=min(http_cfg.retry_max_attempts, 2),
            retry_base_delay_seconds=http_cfg.retry_base_delay_seconds,
            retry_max_delay_seconds=http_cfg.retry_max_delay_seconds,
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in {404, 410}:
            return True, None
        return False, f"robots.txt returned HTTP {status} (fail-closed)"
    except Exception as exc:
        return False, f"robots.txt fetch failed ({type(exc).__name__}: {exc})"

    rp = RobotFileParser()
    rp.set_url(robots_url)
    rp.parse(robots_resp.text.splitlines())
    if not rp.can_fetch(http_cfg.user_agent, target_url):
        return False, f"Disallowed by robots.txt for User-Agent {http_cfg.user_agent!r}"
    return True, None


def _extract_index_candidates(
    parsed_html: _StaticHTMLIndexParser,
    base_url: str,
    max_items: int,
) -> list[tuple[str, str, datetime | None]]:
    base_host = urlsplit(base_url).netloc.lower()
    seen_urls: set[str] = set()
    candidates: list[tuple[str, str, datetime | None]] = []

    for anchor in parsed_html.anchors:
        if len(candidates) >= max_items:
            break
        if anchor.in_nav:
            continue
        href = anchor.href
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue

        joined = urljoin(base_url, href)
        try:
            clean_url = validate_http_url(joined)
        except ValueError:
            continue

        parsed_url = urlsplit(clean_url)
        if (
            parsed_url.netloc.lower() != base_host
            or clean_url.rstrip("/") == base_url.rstrip("/")
        ):
            continue

        if len(anchor.text) < 22:
            continue

        path_segments = [seg for seg in parsed_url.path.split("/") if seg]
        path_lower = parsed_url.path.lower()
        has_press_hint = any(hint in path_lower for hint in _PRESS_HINTS)
        if not (
            anchor.in_article
            or anchor.nearby_date is not None
            or (has_press_hint and len(path_segments) >= 3)
        ):
            continue
        if clean_url in seen_urls:
            continue

        seen_urls.add(clean_url)
        candidates.append((clean_url, anchor.text, anchor.nearby_date))

    return candidates


def _extract_page_metadata(
    parsed_html: _StaticHTMLIndexParser,
) -> tuple[str | None, str | None, datetime | None]:
    meta_title = (
        sanitize_html_text(parsed_html.meta_tags.get("og:title"), max_chars=400)
        or sanitize_html_text(parsed_html.meta_tags.get("title"), max_chars=400)
        or parsed_html.h1_title
        or parsed_html.page_title
    )
    meta_desc = sanitize_html_text(
        parsed_html.meta_tags.get("og:description")
        or parsed_html.meta_tags.get("description"),
        max_chars=1500,
    )
    published_at = (
        parse_datetime_utc(parsed_html.meta_tags.get("article:published_time"))
        or parse_datetime_utc(parsed_html.meta_tags.get("pubdate"))
        or parse_datetime_utc(parsed_html.meta_tags.get("date"))
        or parsed_html.first_time_attr
    )
    return meta_title, meta_desc, published_at


async def fetch_permitted_web_source(
    source: SourceConfig,
    client: httpx.AsyncClient,
    http_cfg: HttpConfig,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[list[RawArticle], SourceCrawlHealth]:
    """Fetch a permitted static HTML source after verifying robots.txt compliance."""
    fetched_at = utc_now()
    effective_etag = etag if etag is not None else source.etag
    effective_lm = last_modified if last_modified is not None else source.last_modified

    if http_cfg.robots_txt_enabled:
        allowed, reason = await check_robots_allowed(source.url, client, http_cfg)
        if not allowed:
            return (
                [],
                SourceCrawlHealth(
                    source_id=source.id,
                    success=False,
                    status_code=None,
                    error=reason or "Disallowed by robots.txt",
                    items_fetched=0,
                    etag=effective_etag,
                    last_modified=effective_lm,
                    fetched_at=fetched_at,
                ),
            )

    resp = await fetch_source_with_config(
        source,
        client,
        http_cfg,
        accept=_HTML_ACCEPT,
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

    if not resp.text.strip():
        return (
            [],
            SourceCrawlHealth(
                source_id=source.id,
                success=False,
                status_code=resp.status_code,
                error="Empty HTML response",
                items_fetched=0,
                etag=resp.etag or effective_etag,
                last_modified=resp.last_modified or effective_lm,
                fetched_at=fetched_at,
            ),
        )

    html_parser = _StaticHTMLIndexParser()
    html_parser.feed(resp.text)
    html_parser.close()

    page_title, page_desc, page_pub = _extract_page_metadata(html_parser)
    origin_publisher = source.attribution.strip() or source.name.strip() or None

    # Use trafilatura text extraction ONLY when content_access != metadata_only
    extracted_body: str | None = None
    if source.content_access != ContentAccess.METADATA_ONLY:
        raw_extracted = trafilatura.extract(
            resp.text,
            url=resp.final_url,
            include_comments=False,
            include_images=False,
            include_tables=False,
        )
        if isinstance(raw_extracted, str) and raw_extracted.strip():
            extracted_body = sanitize_html_text(raw_extracted, max_chars=8000)

    index_items = _extract_index_candidates(
        html_parser,
        resp.final_url,
        source.max_items_per_run,
    )
    has_single_article = (
        source.content_access != ContentAccess.METADATA_ONLY
        and extracted_body is not None
        and (len(index_items) < 2 or html_parser.has_article_tag)
    )

    articles: list[RawArticle] = []
    if has_single_article and page_title:
        summary_raw, content_raw = apply_content_access_policy(
            source.content_access,
            summary_text=page_desc or extracted_body,
            content_text=extracted_body,
        )
        articles.append(
            RawArticle(
                source_id=source.id,
                source_name=source.name,
                source_type=source.type,
                trust_tier=source.trust_tier,
                content_access=source.content_access,
                source_guid=resp.final_url,
                url=resp.final_url,
                title=page_title,
                summary_raw=summary_raw,
                content_raw=content_raw,
                language=source.language,
                region=source.region,
                topics=list(source.topics),
                published_at=page_pub,
                updated_at=None,
                fetched_at=fetched_at,
                origin_publisher=origin_publisher,
                metadata={"extraction_mode": "trafilatura_article"},
            )
        )
    elif index_items:
        for item_url, item_title, item_dt in index_items:
            summary_raw, content_raw = apply_content_access_policy(
                source.content_access,
                summary_text=None,
                content_text=None,
            )
            articles.append(
                RawArticle(
                    source_id=source.id,
                    source_name=source.name,
                    source_type=source.type,
                    trust_tier=source.trust_tier,
                    content_access=source.content_access,
                    source_guid=item_url,
                    url=item_url,
                    title=item_title,
                    summary_raw=summary_raw,
                    content_raw=content_raw,
                    language=source.language,
                    region=source.region,
                    topics=list(source.topics),
                    published_at=item_dt,
                    updated_at=None,
                    fetched_at=fetched_at,
                    origin_publisher=origin_publisher,
                    metadata={"extraction_mode": "html_index"},
                )
            )
    elif page_title:
        summary_raw, content_raw = apply_content_access_policy(
            source.content_access,
            summary_text=page_desc,
            content_text=extracted_body,
        )
        articles.append(
            RawArticle(
                source_id=source.id,
                source_name=source.name,
                source_type=source.type,
                trust_tier=source.trust_tier,
                content_access=source.content_access,
                source_guid=resp.final_url,
                url=resp.final_url,
                title=page_title,
                summary_raw=summary_raw,
                content_raw=content_raw,
                language=source.language,
                region=source.region,
                topics=list(source.topics),
                published_at=page_pub,
                updated_at=None,
                fetched_at=fetched_at,
                origin_publisher=origin_publisher,
                metadata={"extraction_mode": "page_metadata"},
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
