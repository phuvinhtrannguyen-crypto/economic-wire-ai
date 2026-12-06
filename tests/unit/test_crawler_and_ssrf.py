"""Offline unit tests for anti-SSRF, HTTP retries, crawlers, robots.txt, and registry."""

from __future__ import annotations

import asyncio
import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from economic_wire.config import HttpConfig
from economic_wire.crawler import (
    ResponseTooLargeError,
    SSRFBlockedError,
    TooManyRedirectsError,
    crawl_all_sources,
    fetch_gdelt_source,
    fetch_official_api_source,
    fetch_permitted_web_source,
    fetch_rss_source,
    is_public_ip,
    merge_source_overrides,
    parse_retry_after,
    safe_fetch_bytes,
    sanitize_html_text,
    validate_url_target,
)
from economic_wire.models import (
    ContentAccess,
    RateLimitConfig,
    SourceConfig,
    SourceType,
    Topic,
    TrustTier,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "rss"


def _fast_http_cfg(**overrides: Any) -> HttpConfig:
    defaults: dict[str, Any] = {
        "timeout_seconds": 5,
        "max_redirects": 3,
        "max_response_bytes": 2_097_152,
        "per_host_concurrency": 2,
        "global_concurrency": 4,
        "retry_max_attempts": 3,
        "retry_base_delay_seconds": 0.01,
        "retry_max_delay_seconds": 0.05,
        "robots_txt_enabled": True,
        "user_agent": "EconomicWireAI-Test/0.1",
    }
    defaults.update(overrides)
    return HttpConfig(**defaults)


def _make_source(
    *,
    source_id: str = "test_src",
    source_type: SourceType = SourceType.RSS,
    url: str = "https://feeds.example.test/rss.xml",
    trust_tier: TrustTier = TrustTier.OFFICIAL_PRIMARY,
    content_access: ContentAccess = ContentAccess.PERMITTED_EXCERPT,
    enabled: bool = True,
    max_items_per_run: int = 25,
    min_interval_seconds: float = 0.0,
    requests_per_minute: float = 6000.0,
) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        name=f"Source {source_id}",
        type=source_type,
        url=url,
        language="en",
        region="US",
        topics=[Topic.MONETARY_POLICY],
        trust_tier=trust_tier,
        enabled=enabled,
        max_items_per_run=max_items_per_run,
        rate_limit=RateLimitConfig(
            requests_per_minute=requests_per_minute,
            min_interval_seconds=min_interval_seconds,
            max_concurrency=2,
        ),
        content_access=content_access,
        attribution="Test Publisher",
    )


@pytest.fixture
def mock_public_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Patch loop.getaddrinfo and socket.getaddrinfo so unit tests never touch real DNS."""
    dns_map: dict[str, str] = {
        "feeds.example.test": "93.184.216.34",
        "api.example.test": "93.184.216.35",
        "gdelt.example.test": "93.184.216.36",
        "web.example.test": "93.184.216.37",
        "broken.example.test": "93.184.216.38",
        "news.google.com": "142.250.190.46",
        "www.federalreserve.gov": "23.200.10.10",
        "www.ecb.europa.eu": "23.200.10.11",
        "evil-private.example.test": "10.0.0.42",
        "evil-metadata.example.test": "169.254.169.254",
        "evil-loopback.example.test": "127.0.0.1",
    }

    def _resolve_sync(
        host: Any,
        port: Any,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[tuple[Any, ...]]:
        _ = (family, type, proto, flags)
        cleaned = str(host).strip().rstrip(".").lower()
        ip = dns_map.get(cleaned)
        if ip is None:
            raise socket.gaierror(f"NXDOMAIN in test: {cleaned}")
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        port_num = int(port or 443)
        sockaddr: tuple[Any, ...] = (
            (ip, port_num, 0, 0) if fam == socket.AF_INET6 else (ip, port_num)
        )
        return [(fam, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]

    async def _fake_getaddrinfo(
        self: asyncio.BaseEventLoop,
        host: Any,
        port: Any,
        *,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[tuple[Any, ...]]:
        _ = self
        return _resolve_sync(host, port, family=family, type=type, proto=proto, flags=flags)

    monkeypatch.setattr(socket, "getaddrinfo", _resolve_sync)
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", _fake_getaddrinfo)
    return dns_map


class TestSSRFProtection:
    @pytest.mark.parametrize(
        ("ip_str", "expected"),
        [
            ("8.8.8.8", True),
            ("1.1.1.1", True),
            ("93.184.216.34", True),
            ("2606:4700:4700::1111", True),
            ("127.0.0.1", False),
            ("127.255.0.1", False),
            ("10.0.0.1", False),
            ("172.16.0.1", False),
            ("172.31.255.254", False),
            ("192.168.1.100", False),
            ("169.254.169.254", False),
            ("169.254.0.1", False),
            ("100.64.0.1", False),
            ("0.0.0.0", False),
            ("224.0.0.1", False),
            ("240.0.0.1", False),
            ("::1", False),
            ("::", False),
            ("fe80::1", False),
            ("fe80::1%eth0", False),
            ("fc00::1", False),
            ("fd12:3456:789a::1", False),
            ("ff02::1", False),
            ("::ffff:127.0.0.1", False),
            ("::ffff:169.254.169.254", False),
            ("not-an-ip", False),
            ("", False),
        ],
    )
    def test_is_public_ip(self, ip_str: str, expected: bool) -> None:
        assert is_public_ip(ip_str) is expected

    @pytest.mark.parametrize(
        "bad_url",
        [
            "file:///etc/passwd",
            "ftp://feeds.example.test/data.xml",
            "javascript:alert(1)",
            "http://localhost/admin",
            "https://api.localhost/v1",
            "http://printer.local/status",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://service.internal/metrics",
            "http://127.0.0.1:8080/health",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal.json",
            "http://192.168.1.1/",
            "http://[::1]/",
            "https://user:pass@feeds.example.test/rss.xml",
            "http://evil-private.example.test/feed.xml",
            "http://evil-metadata.example.test/latest",
            "http://evil-loopback.example.test/feed.xml",
        ],
    )
    async def test_validate_url_target_blocks_ssrf_targets(
        self,
        bad_url: str,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        with pytest.raises(SSRFBlockedError):
            await validate_url_target(bad_url)

    async def test_redirect_to_loopback_blocked(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
            router.get("https://feeds.example.test/redirect").mock(
                return_value=httpx.Response(
                    302,
                    headers={"Location": "http://127.0.0.1/secret"},
                )
            )
            loopback_route = router.get("http://127.0.0.1/secret").mock(
                return_value=httpx.Response(200, text="SECRET")
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(SSRFBlockedError):
                    await safe_fetch_bytes(client, "https://feeds.example.test/redirect")
            assert loopback_route.call_count == 0

    async def test_max_redirects_enforced(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
            router.get("https://feeds.example.test/r1").mock(
                return_value=httpx.Response(302, headers={"Location": "/r2"})
            )
            router.get("https://feeds.example.test/r2").mock(
                return_value=httpx.Response(302, headers={"Location": "/r3"})
            )
            router.get("https://feeds.example.test/r3").mock(
                return_value=httpx.Response(200, text="ok")
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(TooManyRedirectsError):
                    await safe_fetch_bytes(
                        client,
                        "https://feeds.example.test/r1",
                        max_redirects=1,
                    )

    async def test_response_exceeding_max_bytes_raises(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        oversized = b"x" * 2048
        with respx.mock(assert_all_mocked=True) as router:
            router.get("https://feeds.example.test/big").mock(
                return_value=httpx.Response(200, content=oversized)
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(ResponseTooLargeError):
                    await safe_fetch_bytes(
                        client,
                        "https://feeds.example.test/big",
                        max_bytes=1024,
                    )

    async def test_retry_on_429_with_retry_after_and_no_retry_on_404(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        assert parse_retry_after("2") == 2.0
        now_ref = datetime(2026, 12, 6, 10, 0, 0, tzinfo=UTC)
        assert parse_retry_after("Sun, 06 Dec 2026 10:00:05 GMT", now=now_ref) == 5.0

        with respx.mock(assert_all_mocked=True) as router:
            route_429 = router.get("https://feeds.example.test/rate").mock(
                side_effect=[
                    httpx.Response(429, headers={"Retry-After": "0.01"}),
                    httpx.Response(200, text="<rss/>"),
                ]
            )
            route_404 = router.get("https://feeds.example.test/missing").mock(
                return_value=httpx.Response(404, text="not found")
            )
            async with httpx.AsyncClient() as client:
                resp = await safe_fetch_bytes(
                    client,
                    "https://feeds.example.test/rate",
                    retry_max_attempts=3,
                    retry_base_delay_seconds=0.005,
                    retry_max_delay_seconds=0.05,
                )
                assert resp.status_code == 200
                assert route_429.call_count == 2

                with pytest.raises(httpx.HTTPStatusError):
                    await safe_fetch_bytes(
                        client,
                        "https://feeds.example.test/missing",
                        retry_max_attempts=3,
                        retry_base_delay_seconds=0.005,
                        retry_max_delay_seconds=0.05,
                    )
                assert route_404.call_count == 1

    async def test_timeout_retries_bounded_and_raises(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        with respx.mock(assert_all_mocked=True) as router:
            route = router.get("https://feeds.example.test/slow").mock(
                side_effect=httpx.ReadTimeout("timed out")
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(httpx.TimeoutException):
                    await safe_fetch_bytes(
                        client,
                        "https://feeds.example.test/slow",
                        retry_max_attempts=2,
                        retry_base_delay_seconds=0.005,
                        retry_max_delay_seconds=0.01,
                    )
            assert route.call_count == 2


class TestRSSAndAPICrawlers:
    async def test_fetch_valid_rss_sanitizes_html_and_preserves_timestamps(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        xml_bytes = (FIXTURES_DIR / "valid_rss_fed.xml").read_bytes()
        src = _make_source(
            source_id="fed_press",
            url="https://www.federalreserve.gov/feeds/press_all.xml",
            content_access=ContentAccess.PERMITTED_EXCERPT,
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            router.get(src.url).mock(
                return_value=httpx.Response(
                    200,
                    content=xml_bytes,
                    headers={"ETag": '"v1"', "Last-Modified": "Sun, 06 Dec 2026 09:05:00 GMT"},
                )
            )
            async with httpx.AsyncClient() as client:
                articles, health = await fetch_rss_source(src, client, cfg)

        assert health.success is True
        assert health.status_code == 200
        assert health.not_modified is False
        assert health.etag == '"v1"'
        assert health.items_fetched == 2
        assert len(articles) == 2

        first = articles[0]
        assert "alert('xss')" not in (first.summary_raw or "")
        assert "<script" not in (first.summary_raw or "").lower()
        assert "<iframe" not in (first.summary_raw or "").lower()
        assert "4-1/4 to 4-1/2 percent" in (first.summary_raw or "")
        assert first.published_at == datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
        assert first.updated_at is None

    async def test_atom_distinguishes_published_updated_and_fetched_at(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        atom_bytes = (FIXTURES_DIR / "valid_atom_ecb.xml").read_bytes()
        src = _make_source(
            source_id="ecb_press",
            url="https://www.ecb.europa.eu/rss/press.html",
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            router.get(src.url).mock(return_value=httpx.Response(200, content=atom_bytes))
            async with httpx.AsyncClient() as client:
                articles, health = await fetch_rss_source(src, client, cfg)

        assert health.success is True
        assert len(articles) == 2
        assert articles[0].published_at == datetime(2026, 12, 6, 8, 0, tzinfo=UTC)
        assert articles[0].updated_at == datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
        # Second Atom entry only has <updated>, not <published>
        assert articles[1].published_at is None
        assert articles[1].updated_at == datetime(2026, 12, 5, 10, 0, tzinfo=UTC)

    async def test_google_news_rss_extracts_origin_publisher_without_url_decode(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        xml_bytes = (FIXTURES_DIR / "valid_gnews_rss.xml").read_bytes()
        src = _make_source(
            source_id="reuters_gnews",
            url="https://news.google.com/rss/search?q=reuters",
            trust_tier=TrustTier.DISCOVERY_ONLY,
            content_access=ContentAccess.METADATA_ONLY,
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            router.get(src.url).mock(return_value=httpx.Response(200, content=xml_bytes))
            async with httpx.AsyncClient() as client:
                articles, health = await fetch_rss_source(src, client, cfg)

        assert health.success is True
        assert len(articles) == 1
        assert articles[0].origin_publisher == "Reuters"
        assert articles[0].url.startswith("https://news.google.com/rss/articles/")
        assert articles[0].content_raw is None

    async def test_rss_304_not_modified(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        src = _make_source(url="https://feeds.example.test/rss.xml")
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            route = router.get(src.url).mock(
                return_value=httpx.Response(304, headers={"ETag": '"abc"'})
            )
            async with httpx.AsyncClient() as client:
                articles, health = await fetch_rss_source(
                    src,
                    client,
                    cfg,
                    etag='"abc"',
                    last_modified="Sun, 06 Dec 2026 08:00:00 GMT",
                )

        assert articles == []
        assert health.success is True
        assert health.status_code == 304
        assert health.not_modified is True
        assert health.etag == '"abc"'
        sent_headers = route.calls[0].request.headers
        assert sent_headers["If-None-Match"] == '"abc"'
        assert sent_headers["If-Modified-Since"] == "Sun, 06 Dec 2026 08:00:00 GMT"

    async def test_worldbank_official_api_and_gdelt(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        wb_text = (FIXTURES_DIR / "worldbank_v2.json").read_text(encoding="utf-8")
        gdelt_text = (FIXTURES_DIR / "gdelt_artlist.json").read_text(encoding="utf-8")

        wb_src = _make_source(
            source_id="worldbank_news",
            source_type=SourceType.OFFICIAL_API,
            url="https://api.example.test/v2/news?format=json",
            content_access=ContentAccess.PERMITTED_EXCERPT,
        )
        gdelt_src = _make_source(
            source_id="gdelt_macro",
            source_type=SourceType.GDELT,
            url="https://gdelt.example.test/api/v2/doc/doc?mode=ArtList&format=json",
            trust_tier=TrustTier.DISCOVERY_ONLY,
            content_access=ContentAccess.METADATA_ONLY,
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            router.get(wb_src.url).mock(return_value=httpx.Response(200, text=wb_text))
            router.get(gdelt_src.url).mock(return_value=httpx.Response(200, text=gdelt_text))
            async with httpx.AsyncClient() as client:
                wb_articles, wb_health = await fetch_official_api_source(wb_src, client, cfg)
                gd_articles, gd_health = await fetch_gdelt_source(gdelt_src, client, cfg)

        assert wb_health.success is True
        assert len(wb_articles) == 1
        assert "Stabilize at 2.7%" in wb_articles[0].title
        assert "bad()" not in (wb_articles[0].summary_raw or "")

        assert gd_health.success is True
        assert len(gd_articles) == 2
        assert gd_articles[0].origin_publisher == "reuters.com"
        assert gd_articles[0].published_at == datetime(2026, 12, 6, 8, 45, tzinfo=UTC)
        assert gd_articles[0].content_raw is None


class TestPermittedWebAndRegistry:
    async def test_robots_txt_disallow_blocks_fetch(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        src = _make_source(
            source_id="blocked_web",
            source_type=SourceType.PERMITTED_WEB,
            url="https://web.example.test/restricted/news",
            content_access=ContentAccess.PERMITTED_EXCERPT,
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
            router.get("https://web.example.test/robots.txt").mock(
                return_value=httpx.Response(
                    200,
                    text="User-agent: *\nDisallow: /restricted/\n",
                )
            )
            page_route = router.get(src.url).mock(
                return_value=httpx.Response(200, text="<html><body>Denied</body></html>")
            )
            async with httpx.AsyncClient() as client:
                articles, health = await fetch_permitted_web_source(src, client, cfg)

        assert articles == []
        assert health.success is False
        assert "robots.txt" in (health.error or "")
        assert page_route.call_count == 0

    async def test_permitted_web_extracts_with_trafilatura_and_respects_metadata_only(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        article_html = (FIXTURES_DIR / "permitted_article.html").read_text(encoding="utf-8")
        index_html = (FIXTURES_DIR / "permitted_index.html").read_text(encoding="utf-8")

        excerpt_src = _make_source(
            source_id="web_excerpt",
            source_type=SourceType.PERMITTED_WEB,
            url="https://web.example.test/news/refunding",
            content_access=ContentAccess.PERMITTED_EXCERPT,
        )
        meta_src = _make_source(
            source_id="web_meta",
            source_type=SourceType.PERMITTED_WEB,
            url="https://web.example.test/news/press-releases",
            content_access=ContentAccess.METADATA_ONLY,
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
            router.get("https://web.example.test/robots.txt").mock(
                return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
            )
            router.get(excerpt_src.url).mock(return_value=httpx.Response(200, text=article_html))
            router.get(meta_src.url).mock(return_value=httpx.Response(200, text=index_html))
            async with httpx.AsyncClient() as client:
                excerpt_articles, excerpt_health = await fetch_permitted_web_source(
                    excerpt_src, client, cfg
                )
                meta_articles, meta_health = await fetch_permitted_web_source(
                    meta_src, client, cfg
                )

        assert excerpt_health.success is True
        assert len(excerpt_articles) == 1
        assert "$125 billion" in (excerpt_articles[0].content_raw or "")
        assert "alert(" not in (excerpt_articles[0].content_raw or "")

        assert meta_health.success is True
        assert len(meta_articles) == 2
        assert all(a.content_raw is None for a in meta_articles)

    def test_merge_source_overrides_protects_yaml_url_and_trust_tier(self) -> None:
        base_sources = [
            _make_source(
                source_id="fed_press",
                url="https://www.federalreserve.gov/feeds/press_all.xml",
                trust_tier=TrustTier.OFFICIAL_PRIMARY,
                enabled=False,
            )
        ]
        db_overrides = {
            "fed_press": {
                "enabled": True,
                "etag": '"etag-99"',
                "last_modified": "Sun, 06 Dec 2026 10:00:00 GMT",
                "url": "http://169.254.169.254/latest/meta-data/",
                "trust_tier": "discovery_only",
                "content_access": "permitted_fulltext",
            }
        }
        merged = merge_source_overrides(base_sources, db_overrides)
        assert len(merged) == 1
        assert merged[0].enabled is True
        assert merged[0].etag == '"etag-99"'
        assert merged[0].last_modified == "Sun, 06 Dec 2026 10:00:00 GMT"
        # URL, trust_tier, and content_access must never be overridden by DB rows
        assert merged[0].url == "https://www.federalreserve.gov/feeds/press_all.xml"
        assert merged[0].trust_tier == TrustTier.OFFICIAL_PRIMARY
        assert merged[0].content_access == ContentAccess.PERMITTED_EXCERPT

    async def test_crawl_all_sources_isolates_malformed_xml_and_filters_lookback(
        self,
        mock_public_dns: dict[str, str],
    ) -> None:
        _ = mock_public_dns
        now_utc = datetime.now(UTC)
        fresh_pub = (now_utc - timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        stale_pub = (now_utc - timedelta(hours=72)).strftime("%a, %d %b %Y %H:%M:%S GMT")

        dynamic_rss = f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Dynamic Feed</title>
        <item><title>Fresh CPI Print</title><link>https://feeds.example.test/fresh</link><pubDate>{fresh_pub}</pubDate></item>
        <item><title>Stale CPI Print</title><link>https://feeds.example.test/stale</link><pubDate>{stale_pub}</pubDate></item>
        <item><title>Undated Notice</title><link>https://feeds.example.test/undated</link></item>
        </channel></rss>""".encode()
        malformed_bytes = (FIXTURES_DIR / "malformed_rss.xml").read_bytes()

        good_src = _make_source(
            source_id="good_rss",
            url="https://feeds.example.test/good.xml",
            enabled=True,
        )
        broken_src = _make_source(
            source_id="broken_rss",
            url="https://broken.example.test/bad.xml",
            enabled=True,
        )
        disabled_src = _make_source(
            source_id="disabled_rss",
            url="https://feeds.example.test/disabled.xml",
            enabled=False,
        )
        cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            router.get(good_src.url).mock(return_value=httpx.Response(200, content=dynamic_rss))
            router.get(broken_src.url).mock(
                return_value=httpx.Response(200, content=malformed_bytes)
            )
            async with httpx.AsyncClient() as client:
                batch = await crawl_all_sources(
                    [good_src, broken_src, disabled_src],
                    cfg,
                    lookback_hours=48,
                    client=client,
                )

        assert set(batch.source_results.keys()) == {"good_rss", "broken_rss"}
        assert batch.source_results["good_rss"].success is True
        assert batch.source_results["broken_rss"].success is False
        assert batch.source_results["broken_rss"].error is not None

        titles = [a.title for a in batch.articles]
        assert "Fresh CPI Print" in titles
        assert "Undated Notice" in titles
        assert "Stale CPI Print" not in titles

    def test_sanitize_html_text_strips_scripts_and_iframes(self) -> None:
        dirty = (
            '<div>Lead <b>macro</b> news.<script>fetch("http://evil")</script>'
            '<iframe src="https://bad">hidden</iframe> Tail.</div>'
        )
        cleaned = sanitize_html_text(dirty)
        assert cleaned == "Lead macro news. Tail."
        assert json.dumps({"text": cleaned})  # JSON-serializable check
