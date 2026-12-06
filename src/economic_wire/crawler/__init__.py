"""Economic Wire AI crawler package with anti-SSRF fetching and multi-source adapters."""

from economic_wire.crawler.gdelt import fetch_gdelt_source
from economic_wire.crawler.official_api import fetch_official_api_source
from economic_wire.crawler.permitted_web import check_robots_allowed, fetch_permitted_web_source
from economic_wire.crawler.registry import (
    CrawlBatchResult,
    SourceCrawlHealth,
    crawl_all_sources,
    merge_source_overrides,
)
from economic_wire.crawler.rss import fetch_rss_source
from economic_wire.crawler.ssrf import (
    FetchResponse,
    ResponseTooLargeError,
    SSRFBlockedError,
    TooManyRedirectsError,
    is_public_ip,
    parse_retry_after,
    safe_fetch_bytes,
    sanitize_html_text,
    validate_url_target,
)

__all__ = [
    "CrawlBatchResult",
    "FetchResponse",
    "ResponseTooLargeError",
    "SSRFBlockedError",
    "SourceCrawlHealth",
    "TooManyRedirectsError",
    "check_robots_allowed",
    "crawl_all_sources",
    "fetch_gdelt_source",
    "fetch_official_api_source",
    "fetch_permitted_web_source",
    "fetch_rss_source",
    "is_public_ip",
    "merge_source_overrides",
    "parse_retry_after",
    "safe_fetch_bytes",
    "sanitize_html_text",
    "validate_url_target",
]
