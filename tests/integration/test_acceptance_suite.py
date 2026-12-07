"""End-to-end integration acceptance suite mapping 1-to-1 to SPEC Section 16 (23 scenarios)."""

from __future__ import annotations

import asyncio
import io
import json
import re
import socket
import unicodedata
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx
from google.genai import errors as genai_errors
from PIL import Image

from economic_wire.ai import (
    AIEditorResponseSchema,
    ClaimSchema,
    GeminiEditorClient,
    ImportanceComponentsSchema,
    KeyFigureSchema,
)
from economic_wire.config import HttpConfig, load_config
from economic_wire.content.post import build_post_package
from economic_wire.content.render import render_card
from economic_wire.content.x_length import (
    is_within_x_limit,
    split_into_thread,
    weighted_x_length,
)
from economic_wire.crawler import (
    ResponseTooLargeError,
    SSRFBlockedError,
    crawl_all_sources,
    safe_fetch_bytes,
    validate_url_target,
)
from economic_wire.crawler.registry import CrawlBatchResult, SourceCrawlHealth
from economic_wire.jobs import hourly as hourly_mod
from economic_wire.jobs.daily_recap import run_daily_recap_job
from economic_wire.jobs.hourly import run_hourly_job
from economic_wire.models import (
    AIEditorOutput,
    CardRenderRequest,
    CardTemplate,
    Claim,
    ClaimKind,
    ContentAccess,
    DraftRecord,
    DraftStatus,
    FigureKind,
    ImportanceComponents,
    KeyFigure,
    NotificationStatus,
    OutboxNotification,
    PostLanguage,
    RateLimitConfig,
    RawArticle,
    RiskFlag,
    RunStatus,
    RunSummary,
    ScoreBreakdown,
    SourceConfig,
    SourceType,
    Topic,
    TrustTier,
    VerificationStatus,
)
from economic_wire.notifications.outbox import OutboxDispatcher
from economic_wire.notifications.telegram import TelegramClient
from economic_wire.pipeline import (
    build_evidence_bundle,
    cluster_events,
    deduplicate_articles,
    evaluate_quality_gates,
    normalize_article,
    normalize_articles,
)
from economic_wire.storage.repository import LocalDryRunRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"


def _fast_http_cfg(**overrides: Any) -> HttpConfig:
    defaults: dict[str, Any] = {
        "timeout_seconds": 5,
        "max_redirects": 3,
        "max_response_bytes": 2_097_152,
        "per_host_concurrency": 4,
        "global_concurrency": 8,
        "retry_max_attempts": 2,
        "retry_base_delay_seconds": 0.005,
        "retry_max_delay_seconds": 0.02,
        "robots_txt_enabled": False,
        "user_agent": "EconomicWireAI-AcceptanceTest/0.1",
    }
    defaults.update(overrides)
    return HttpConfig(**defaults)


def _make_source(
    *,
    source_id: str,
    url: str,
    source_type: SourceType = SourceType.RSS,
    trust_tier: TrustTier = TrustTier.OFFICIAL_PRIMARY,
    content_access: ContentAccess = ContentAccess.PERMITTED_EXCERPT,
    enabled: bool = True,
) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        name=f"Test {source_id}",
        type=source_type,
        url=url,
        language="en",
        region="US",
        topics=[Topic.MONETARY_POLICY, Topic.INFLATION],
        trust_tier=trust_tier,
        enabled=enabled,
        max_items_per_run=25,
        rate_limit=RateLimitConfig(
            requests_per_minute=6000.0,
            min_interval_seconds=0.0,
            max_concurrency=4,
        ),
        content_access=content_access,
        attribution=f"Attribution {source_id}",
    )


def _load_article_fixture(filename: str) -> Any:
    return json.loads((FIXTURES_DIR / "articles" / filename).read_text(encoding="utf-8"))


def _make_raw(
    *,
    source_id: str = "fed_press",
    source_name: str = "Federal Reserve",
    source_type: SourceType = SourceType.RSS,
    trust_tier: TrustTier = TrustTier.OFFICIAL_PRIMARY,
    content_access: ContentAccess = ContentAccess.PERMITTED_EXCERPT,
    url: str = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm",
    title: str = "Fed holds target range at 4.25%-4.50% in December 2026",
    summary_raw: str | None = (
        "The Federal Reserve kept its benchmark target range at 4.25%-4.50% in December 2026."
    ),
    content_raw: str | None = None,
    origin_publisher: str | None = None,
    author: str | None = None,
    source_guid: str | None = None,
    language: str = "en",
    region: str = "US",
    topics: list[Topic] | None = None,
    published_at: datetime | None = None,
    fetched_at: datetime | None = None,
) -> RawArticle:
    now = fetched_at or datetime.now(UTC)
    return RawArticle(
        source_id=source_id,
        source_name=source_name,
        source_type=source_type,
        trust_tier=trust_tier,
        content_access=content_access,
        url=url,
        title=title,
        summary_raw=summary_raw,
        content_raw=content_raw,
        origin_publisher=origin_publisher,
        author=author,
        source_guid=source_guid,
        language=language,
        region=region,
        topics=topics if topics is not None else [Topic.MONETARY_POLICY],
        published_at=published_at,
        fetched_at=now,
    )


@pytest.fixture
def patched_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Ensure all integration tests remain completely offline without real DNS lookups."""
    dns_map: dict[str, str] = {
        "valid.example.test": "93.184.216.34",
        "rate429.example.test": "93.184.216.35",
        "timeout.example.test": "93.184.216.36",
        "badxml.example.test": "93.184.216.37",
        "ssrf-redirect.example.test": "93.184.216.38",
        "oversized.example.test": "93.184.216.39",
        "evil-loopback.example.test": "127.0.0.1",
        "evil-metadata.example.test": "169.254.169.254",
        "api.telegram.org": "149.154.167.220",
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
            raise socket.gaierror(f"Offline test DNS block for host: {cleaned}")
        port_num = int(port or 443)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port_num))]

    async def _resolve_async(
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
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", _resolve_async)
    return dns_map


class TestAcceptanceSuite23:
    """1-to-1 executable specification suite for SPEC Section 16 (Scenarios 1..23)."""

    async def test_acceptance_01_rss_429_timeout_malformed_isolation_and_etag_flow(
        self,
        tmp_path: Path,
        patched_dns: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """[Mục 16 #1] RSS hợp lệ / 429 / timeout / XML hỏng không chết run, ghi health & ETag."""
        _ = patched_dns
        now_utc = datetime.now(UTC)
        pub_rfc = (now_utc - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        valid_rss = (
            '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            "<title>Valid Feed</title>"
            "<item><title>Fed keeps target range at 4.25%-4.50%</title>"
            "<link>https://valid.example.test/fed-hold</link>"
            "<guid>fed-hold-1</guid>"
            f"<pubDate>{pub_rfc}</pubDate>"
            "<description>Target range held at 4.25%-4.50% in policy release.</description>"
            "</item></channel></rss>"
        ).encode()
        malformed_xml = (FIXTURES_DIR / "rss" / "malformed_rss.xml").read_bytes()

        sources = [
            _make_source(source_id="valid_rss", url="https://valid.example.test/feed.xml"),
            _make_source(source_id="rate_429", url="https://rate429.example.test/feed.xml"),
            _make_source(source_id="timeout_rss", url="https://timeout.example.test/feed.xml"),
            _make_source(source_id="badxml_rss", url="https://badxml.example.test/feed.xml"),
        ]
        base_cfg = load_config(CONFIG_DIR, env={})
        cfg = base_cfg.model_copy(
            update={
                "sources": sources,
                "settings": base_cfg.settings.model_copy(update={"http": _fast_http_cfg()}),
            }
        )
        repo = LocalDryRunRepository(output_dir=tmp_path)

        # Ensure crawl_all_sources receives source_state from hourly.py (Seam 1a)
        seen_states: list[dict[str, dict[str, Any]] | None] = []
        orig_crawl = hourly_mod.crawl_all_sources

        async def _spy_crawl(*args: Any, **kwargs: Any) -> CrawlBatchResult:
            seen_states.append(kwargs.get("source_state"))
            return await orig_crawl(*args, **kwargs)

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _spy_crawl)

        with respx.mock(assert_all_mocked=True) as router:
            valid_route = router.get("https://valid.example.test/feed.xml").mock(
                side_effect=[
                    httpx.Response(
                        200,
                        content=valid_rss,
                        headers={
                            "ETag": '"etag-v1"',
                            "Last-Modified": "Sun, 06 Dec 2026 09:00:00 GMT",
                        },
                    ),
                    httpx.Response(304, headers={"ETag": '"etag-v1"'}),
                ]
            )
            router.get("https://rate429.example.test/feed.xml").mock(
                return_value=httpx.Response(429, headers={"Retry-After": "0.005"})
            )
            router.get("https://timeout.example.test/feed.xml").mock(
                side_effect=httpx.ReadTimeout("timeout")
            )
            router.get("https://badxml.example.test/feed.xml").mock(
                return_value=httpx.Response(200, content=malformed_xml)
            )

            res1 = await run_hourly_job(cfg, repo, dry_run=True, now=now_utc)
            assert res1.run.status == RunStatus.PARTIAL
            assert res1.run.sources_checked == 4
            assert res1.run.sources_failed == 3
            assert set(res1.run.source_errors.keys()) == {"rate_429", "timeout_rss", "badxml_rss"}
            assert res1.run.articles_fetched == 1
            assert res1.run.drafts_created == 1

            states_after_1 = repo.load_source_states()
            assert states_after_1["valid_rss"]["etag"] == '"etag-v1"'
            assert states_after_1["valid_rss"]["last_modified"] == "Sun, 06 Dec 2026 09:00:00 GMT"
            assert states_after_1["rate_429"]["consecutive_failures"] == 1
            assert states_after_1["badxml_rss"]["last_error"] is not None

            # Run 2 passes persisted ETag / Last-Modified back into crawl_all_sources
            res2 = await run_hourly_job(
                cfg, repo, dry_run=True, now=now_utc + timedelta(hours=1)
            )
            assert res2.run.sources_checked == 4
            assert seen_states[1] is not None
            assert seen_states[1]["valid_rss"]["etag"] == '"etag-v1"'
            second_headers = valid_route.calls[1].request.headers
            assert second_headers["If-None-Match"] == '"etag-v1"'
            assert second_headers["If-Modified-Since"] == "Sun, 06 Dec 2026 09:00:00 GMT"

    def test_acceptance_02_tracking_params_and_guid_dedup_to_one_logical_article(
        self, tmp_path: Path
    ) -> None:
        """[Mục 16 #2] URL khác tracking params (utm_source, fbclid) và cùng GUID -> 1 article."""
        now = datetime.now(UTC)
        base_url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm"
        art_utm = normalize_article(
            _make_raw(
                source_id="fed_press",
                source_guid="fed-guid-2026-12",
                url=f"{base_url}?utm_source=x&utm_medium=social",
                published_at=now,
                fetched_at=now,
            )
        )
        art_fbclid = normalize_article(
            _make_raw(
                source_id="fed_press",
                source_guid="fed-guid-2026-12-alt",
                url=f"{base_url}?fbclid=fb123&gclid=gc1",
                published_at=now,
                fetched_at=now,
            )
        )
        art_same_guid = normalize_article(
            _make_raw(
                source_id="fed_press",
                source_guid="fed-guid-2026-12",
                url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a-mirror.htm",
                title="Different mirror title",
                published_at=now,
                fetched_at=now,
            )
        )
        assert art_utm.canonical_url == art_fbclid.canonical_url
        assert "utm_source" not in art_utm.canonical_url
        assert "fbclid" not in art_fbclid.canonical_url

        dedup = deduplicate_articles([art_utm, art_fbclid, art_same_guid])
        assert len(dedup.unique_articles) == 1
        assert dedup.duplicates_dropped == 2

        repo = LocalDryRunRepository(output_dir=tmp_path, write_files=False)
        saved = repo.upsert_articles(dedup.unique_articles)
        assert len(saved) == 1
        assert len(repo.articles) == 1

        known = repo.get_known_article_keys(lookback_hours=48)
        rerun = deduplicate_articles(
            [art_fbclid, art_same_guid],
            existing_canonical_urls=known.canonical_urls,
            existing_source_guids=known.source_guid_pairs,
            existing_hashes=known.content_hashes | known.title_hashes,
        )
        assert rerun.unique_articles == []
        assert rerun.duplicates_dropped == 2

    def test_acceptance_03_cross_lingual_and_reuters_syndication_dedup_group(self) -> None:
        """[Mục 16 #3] Gom 1 event (Reuters/GDELT/GNews/EN+VI), không đếm lặp bản sao."""
        raw_items = [
            RawArticle.model_validate(item)
            for item in _load_article_fixture("fed_october_en_vi.json")
        ]
        norms = normalize_articles(raw_items)
        clustered = cluster_events(norms)

        assert len(clustered.clusters) == 1
        cluster = clustered.clusters[0]
        assert len(cluster.articles) == 6
        assert cluster.independent_group_keys.count("wire:reuters") == 1

        # Reuters-only subset (Google News + GDELT + Investing.com mirroring Reuters)
        reuters_only = [a for a in cluster.articles if a.independent_group_key == "wire:reuters"]
        assert len(reuters_only) == 3
        reuters_cluster = cluster_events(reuters_only).clusters[0]
        reuters_ev = build_evidence_bundle(reuters_cluster)
        assert reuters_ev.independent_group_count == 1
        assert reuters_ev.baseline_verification == VerificationStatus.NEEDS_REVIEW

    def test_acceptance_04_same_headline_different_cpi_periods_never_merged(self) -> None:
        """[Mục 16 #4] Tin cùng tiêu đề khác kỳ CPI (tháng 10 vs tháng 11) -> không gộp sai kỳ."""
        fx = _load_article_fixture("cpi_periods_and_revisions.json")
        cpi_oct = normalize_article(RawArticle.model_validate(fx["cpi_october"]))
        cpi_nov = normalize_article(RawArticle.model_validate(fx["cpi_november"]))

        assert cpi_oct.reporting_period == "2026-10"
        assert cpi_nov.reporting_period == "2026-11"

        dedup = deduplicate_articles([cpi_oct, cpi_nov], time_window_hours=24 * 40)
        assert len(dedup.unique_articles) == 2

        clustered = cluster_events(dedup.unique_articles)
        assert len(clustered.clusters) == 2

        # Identical titles whose summaries differ only by Oct vs Nov 2026
        now = datetime.now(UTC)
        same_title_oct = normalize_article(
            _make_raw(
                source_id="bls_news",
                url="https://www.bls.gov/cpi/oct-summary.htm",
                title="Consumer Price Index Summary Released",
                summary_raw="US CPI rose 2.6% in October 2026.",
                topics=[Topic.INFLATION],
                published_at=now,
                fetched_at=now,
            )
        )
        same_title_nov = normalize_article(
            _make_raw(
                source_id="bls_news",
                url="https://www.bls.gov/cpi/nov-summary.htm",
                title="Consumer Price Index Summary Released",
                summary_raw="US CPI rose 2.4% in November 2026.",
                topics=[Topic.INFLATION],
                published_at=now + timedelta(minutes=30),
                fetched_at=now + timedelta(minutes=30),
            )
        )
        dedup_same = deduplicate_articles([same_title_oct, same_title_nov])
        assert len(dedup_same.unique_articles) == 2
        assert len(cluster_events(dedup_same.unique_articles).clusters) == 2

    async def test_acceptance_05_revision_creates_v2_without_overwriting_v1_or_autoposting_x(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Mục 16 #5] Số liệu điều chỉnh tạo revision=2 + what_changed, không đè v1/auto X."""
        now = datetime.now(UTC)
        fx = _load_article_fixture("cpi_periods_and_revisions.json")
        raw_v1 = RawArticle.model_validate(
            {
                **fx["gdp_q3_initial"],
                "published_at": (now - timedelta(hours=3)).isoformat(),
                "fetched_at": (now - timedelta(hours=3)).isoformat(),
            }
        )
        raw_v2 = RawArticle.model_validate(
            {
                **fx["gdp_q3_revised"],
                "published_at": (now - timedelta(minutes=20)).isoformat(),
                "fetched_at": (now - timedelta(minutes=20)).isoformat(),
            }
        )

        batch_holder: list[RawArticle] = [raw_v1]

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=list(batch_holder),
                source_results={"bea_news": SourceCrawlHealth(source_id="bea_news", success=True)},
            )

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)

        cfg = load_config(CONFIG_DIR, env={})
        repo = LocalDryRunRepository(output_dir=tmp_path)

        res1 = await run_hourly_job(cfg, repo, dry_run=True, now=now - timedelta(hours=2))
        assert res1.run.drafts_created == 1
        assert len(repo.drafts) == 1
        draft_v1 = next(iter(repo.drafts.values()))
        assert draft_v1.revision == 1
        # Simulate user already manually published revision 1 on X
        draft_v1_pub = draft_v1.model_copy(
            update={
                "status": DraftStatus.PUBLISHED_MANUAL,
                "published_x_url": "https://x.com/economicwire/status/111222333",
            }
        )
        repo.drafts[draft_v1.id] = draft_v1_pub

        # Run 2: revised figure (3.1% vs 2.8%) creates revision=2 with distinct draft ID (Seam 1b)
        batch_holder[:] = [raw_v2]
        res2 = await run_hourly_job(cfg, repo, dry_run=True, now=now)
        assert res2.run.drafts_created == 1
        assert len(repo.drafts) == 2

        by_rev = {d.revision: d for d in repo.drafts.values()}
        assert set(by_rev.keys()) == {1, 2}
        assert by_rev[1].id != by_rev[2].id
        assert by_rev[1].status == DraftStatus.PUBLISHED_MANUAL
        assert by_rev[1].published_x_url == "https://x.com/economicwire/status/111222333"
        assert "2.8%" in by_rev[1].headline_en
        assert by_rev[2].what_changed is not None
        assert "3.1" in by_rev[2].what_changed
        assert by_rev[2].published_x_url is None

    async def test_acceptance_06_stale_48h_missing_timestamp_and_late_overlap(
        self, tmp_path: Path, patched_dns: dict[str, str]
    ) -> None:
        """[Mục 16 #6] Tin >48h lọc, thiếu timestamp -> needs_review, overlap không mất/spam."""
        _ = patched_dns
        now_utc = datetime.now(UTC)
        fresh_rfc = (now_utc - timedelta(hours=46)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        stale_rfc = (now_utc - timedelta(hours=60)).strftime("%a, %d %b %Y %H:%M:%S GMT")

        rss_xml = (
            '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Feed</title>'
            "<item><title>Delayed 46h Fed rate note at 4.25%</title>"
            "<link>https://valid.example.test/overlap-46h</link>"
            f"<pubDate>{fresh_rfc}</pubDate>"
            "<description>Delayed release within 48h overlap kept rates at 4.25%.</description>"
            "</item>"
            "<item><title>Very old 60h news</title>"
            "<link>https://valid.example.test/stale-60h</link>"
            f"<pubDate>{stale_rfc}</pubDate>"
            "<description>Old statement 60 hours ago.</description></item>"
            "<item><title>Undated central bank notice 24,250 VND</title>"
            "<link>https://valid.example.test/undated</link>"
            "<description>Notice mentioning 24,250 VND without timestamp.</description></item>"
            "</channel></rss>"
        ).encode()

        src = _make_source(source_id="fed_press", url="https://valid.example.test/feed.xml")
        http_cfg = _fast_http_cfg()

        with respx.mock(assert_all_mocked=True) as router:
            router.get(src.url).mock(return_value=httpx.Response(200, content=rss_xml))
            batch = await crawl_all_sources([src], http_cfg, lookback_hours=48)

        titles = [a.title for a in batch.articles]
        assert "Delayed 46h Fed rate note at 4.25%" in titles
        assert "Undated central bank notice 24,250 VND" in titles
        assert "Very old 60h news" not in titles

        # Undated article -> MISSING_TIMESTAMP -> NEEDS_REVIEW + eligible_telegram=False
        undated_raw = next(a for a in batch.articles if "Undated" in a.title)
        undated_norm = normalize_article(undated_raw)
        assert undated_norm.has_reliable_timestamp is False
        undated_cluster = cluster_events([undated_norm]).clusters[0]
        undated_bundle = build_evidence_bundle(undated_cluster)
        assert RiskFlag.MISSING_TIMESTAMP in undated_bundle.risk_flags
        assert undated_bundle.baseline_verification == VerificationStatus.NEEDS_REVIEW
        gate = evaluate_quality_gates(
            undated_cluster, undated_bundle, None, load_config(CONFIG_DIR, env={}).scoring
        )
        assert gate.suggested_draft_status == DraftStatus.NEEDS_REVIEW
        assert gate.score.eligible_telegram is False

        # Overlap window: same 46h article crawled again does not duplicate
        repo = LocalDryRunRepository(output_dir=tmp_path, write_files=False)
        delayed_norm = normalize_article(next(a for a in batch.articles if "46h" in a.title))
        repo.upsert_articles([delayed_norm])
        known = repo.get_known_article_keys(lookback_hours=48)
        overlap_dedup = deduplicate_articles(
            [delayed_norm],
            existing_canonical_urls=known.canonical_urls,
            existing_source_guids=known.source_guid_pairs,
            existing_hashes=known.content_hashes | known.title_hashes,
        )
        assert overlap_dedup.unique_articles == []

    def test_acceptance_07_official_primary_release_verifies_grounded_claim(self) -> None:
        """[Mục 16 #7] Official release (Fed / SBV) có số liệu thật -> đạt verified cho claim."""
        now = datetime.now(UTC)
        scoring_cfg = load_config(CONFIG_DIR, env={}).scoring

        sbv_raw = _make_raw(
            source_id="sbv_vietnam",
            source_name="Ngân hàng Nhà nước Việt Nam (SBV)",
            source_type=SourceType.PERMITTED_WEB,
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
            url="https://www.sbv.gov.vn/webcenter/portal/vi/menu/trangchu/tin-tuc?id=202612",
            title="NHNN giữ nguyên lãi suất tái cấp vốn ở mức 4,5%/năm",
            summary_raw=(
                "Ngân hàng Nhà nước Việt Nam quyết định giữ nguyên "
                "lãi suất tái cấp vốn ở mức 4,5%/năm."
            ),
            language="vi",
            region="VN",
            topics=[Topic.MONETARY_POLICY],
            published_at=now,
            fetched_at=now,
        )
        sbv_norm = normalize_article(sbv_raw)
        sbv_cluster = cluster_events([sbv_norm]).clusters[0]
        sbv_bundle = build_evidence_bundle(sbv_cluster)
        assert sbv_bundle.has_official_primary is True
        assert sbv_bundle.baseline_verification == VerificationStatus.VERIFIED

        ai_out = AIEditorOutput(
            headline_en="SBV Keeps Refinancing Rate Unchanged at 4.5%",
            headline_vi="NHNN giữ nguyên lãi suất tái cấp vốn 4,5%/năm",
            summary_vi=(
                "Ngân hàng Nhà nước Việt Nam giữ nguyên lãi suất tái cấp vốn ở mức 4,5%/năm."
            ),
            topic=Topic.MONETARY_POLICY,
            event_at=now,
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                Claim(
                    text="Ngân hàng Nhà nước giữ nguyên lãi suất tái cấp vốn 4,5%/năm.",
                    evidence_ids=["ev-1"],
                    kind=ClaimKind.FACT,
                )
            ],
            key_figures=[
                KeyFigure(
                    label="Refinancing Rate",
                    value="4.5%",
                    unit="%",
                    period="Dec 2026",
                    figure_kind=FigureKind.ACTUAL,
                    evidence_ids=["ev-1"],
                )
            ],
            importance_components=ImportanceComponents(
                economic_impact=26, timeliness=18, audience_relevance=9, novelty=8
            ),
            post_en=f"SBV keeps refinancing rate at 4.5%. {sbv_norm.canonical_url}",
            post_vi=f"NHNN giữ nguyên lãi suất tái cấp vốn 4,5%/năm. {sbv_norm.canonical_url}",
        )
        gate = evaluate_quality_gates(sbv_cluster, sbv_bundle, ai_out, scoring_cfg, now=now)
        assert gate.passed is True
        assert gate.final_verification_status == VerificationStatus.VERIFIED
        assert gate.suggested_draft_status == DraftStatus.READY
        assert gate.score.eligible_telegram is True

    def test_acceptance_08_rumor_and_conflicting_sources_blocked_from_telegram(self) -> None:
        """[Mục 16 #8] Tin đồn / 2 nguồn mâu thuẫn -> needs_review/conflicting, không gửi TG."""
        scoring_cfg = load_config(CONFIG_DIR, env={}).scoring
        now = datetime.now(UTC)

        # Single uncorroborated media rumor
        rumor_raw = _make_raw(
            source_id="cnbc_economy",
            source_name="CNBC",
            trust_tier=TrustTier.REPUTABLE_MEDIA,
            content_access=ContentAccess.METADATA_ONLY,
            url="https://www.cnbc.com/2026/12/06/rumor-rate-move.html",
            title="Sources say emergency rate cut of 50 bps may be discussed",
            summary_raw="Unconfirmed market chatter about a possible 50 bps move.",
            published_at=now,
            fetched_at=now,
        )
        rumor_cluster = cluster_events([normalize_article(rumor_raw)]).clusters[0]
        rumor_bundle = build_evidence_bundle(rumor_cluster)
        assert rumor_bundle.baseline_verification == VerificationStatus.NEEDS_REVIEW
        rumor_ai = AIEditorOutput(
            headline_en=rumor_raw.title,
            headline_vi="Tin đồn cắt giảm lãi suất khẩn cấp 50 bps",
            summary_vi="Tin đồn chưa được xác nhận từ một nguồn đơn lẻ.",
            topic=Topic.MONETARY_POLICY,
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                Claim(text="Rumor of 50 bps cut", evidence_ids=["ev-1"], kind=ClaimKind.REPORTED)
            ],
            importance_components=ImportanceComponents(
                economic_impact=28, timeliness=19, audience_relevance=10, novelty=10
            ),
            post_en=rumor_raw.title,
        )
        rumor_gate = evaluate_quality_gates(
            rumor_cluster, rumor_bundle, rumor_ai, scoring_cfg, now=now
        )
        assert rumor_gate.final_verification_status == VerificationStatus.NEEDS_REVIEW
        assert rumor_gate.score.eligible_telegram is False

        # Two conflicting outlets
        fx = _load_article_fixture("conflicting_and_edge_cases.json")
        cut_art = normalize_article(RawArticle.model_validate(fx["conflict_cut"]))
        hold_art = normalize_article(RawArticle.model_validate(fx["conflict_hold"]))
        conflict_cluster = cluster_events([cut_art, hold_art]).clusters[0]
        conflict_bundle = build_evidence_bundle(conflict_cluster)
        assert conflict_bundle.baseline_verification == VerificationStatus.CONFLICTING
        assert RiskFlag.CONFLICTING_SOURCES in conflict_bundle.risk_flags
        conflict_gate = evaluate_quality_gates(
            conflict_cluster, conflict_bundle, None, scoring_cfg
        )
        assert conflict_gate.final_verification_status == VerificationStatus.CONFLICTING
        assert conflict_gate.suggested_draft_status == DraftStatus.NEEDS_REVIEW
        assert conflict_gate.score.eligible_telegram is False

    async def test_acceptance_09_ai_hallucinations_and_invalid_json_rejected_safely(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Mục 16 #9] AI bịa URL/số/evidence_id/JSON lỗi -> reject/needs_review, không tạo card."""
        now = datetime.now(UTC)
        cfg = load_config(CONFIG_DIR, env={})
        raw = _make_raw(published_at=now, fetched_at=now)
        norm = normalize_article(raw)
        cluster = cluster_events([norm]).clusters[0]
        bundle = build_evidence_bundle(cluster)

        base_ai = AIEditorOutput(
            headline_en=norm.title,
            headline_vi="Fed giữ nguyên lãi suất ở mức 4,25%-4,50%",
            summary_vi="Fed giữ nguyên lãi suất ở mức 4,25%-4,50%.",
            topic=Topic.MONETARY_POLICY,
            event_at=now,
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                Claim(text="Target range 4.25%-4.50%", evidence_ids=["ev-1"], kind=ClaimKind.FACT)
            ],
            key_figures=[
                KeyFigure(
                    label="Rate",
                    value="4.25%-4.50%",
                    unit="%",
                    period="Dec 2026",
                    figure_kind=FigureKind.ACTUAL,
                    evidence_ids=["ev-1"],
                )
            ],
            importance_components=ImportanceComponents(
                economic_impact=28, timeliness=19, audience_relevance=9, novelty=9
            ),
            post_en=f"Fed holds rates at 4.25%-4.50%. {norm.canonical_url}",
            post_vi=f"Fed giữ lãi suất 4,25%-4,50%. {norm.canonical_url}",
        )

        # 1. Hallucinated URL
        bad_url_res = evaluate_quality_gates(
            cluster,
            bundle,
            base_ai.model_copy(update={"post_en": "Scoop at https://hallucinated.example/fake"}),
            cfg.scoring,
            now=now,
        )
        assert bad_url_res.passed is False
        assert bad_url_res.final_verification_status == VerificationStatus.NEEDS_REVIEW
        assert RiskFlag.INVALID_URL in bad_url_res.risk_flags

        # 2. Hallucinated figure not in evidence
        bad_fig_res = evaluate_quality_gates(
            cluster,
            bundle,
            base_ai.model_copy(
                update={
                    "key_figures": [
                        KeyFigure(
                            label="CPI",
                            value="8.9%",
                            unit="%",
                            period="Dec 2026",
                            figure_kind=FigureKind.ACTUAL,
                            evidence_ids=["ev-1"],
                        )
                    ]
                }
            ),
            cfg.scoring,
            now=now,
        )
        assert bad_fig_res.passed is False
        assert RiskFlag.HALLUCINATED_FIGURE in bad_fig_res.risk_flags
        assert bad_fig_res.final_verification_status == VerificationStatus.NEEDS_REVIEW

        # 3. Unknown evidence_id
        bad_ev_res = evaluate_quality_gates(
            cluster,
            bundle,
            base_ai.model_copy(
                update={
                    "claims": [Claim(text="Claim", evidence_ids=["ev-404"], kind=ClaimKind.FACT)]
                }
            ),
            cfg.scoring,
            now=now,
        )
        assert bad_ev_res.passed is False
        assert RiskFlag.MISSING_EVIDENCE in bad_ev_res.risk_flags

        # 4. Malformed JSON from Gemini -> no bogus draft/card created in hourly run
        class _BadJsonModels:
            async def generate_content(self, **_kwargs: Any) -> Any:
                return SimpleNamespace(parsed=None, text="{broken json!!!", usage_metadata=None)

        fake_genai = SimpleNamespace(aio=SimpleNamespace(models=_BadJsonModels()))
        bad_client = GeminiEditorClient(
            api_key="AIzaTestKeyForMalformedJson999",
            model="gemini-2.5-flash",
            max_json_retries=1,
            retry_base_delay_seconds=0.0,
            client=fake_genai,
        )

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[raw],
                source_results={
                    "fed_press": SourceCrawlHealth(source_id="fed_press", success=True)
                },
            )

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        repo = LocalDryRunRepository(output_dir=tmp_path)
        run_res = await run_hourly_job(
            cfg, repo, dry_run=True, with_ai=True, ai_client=bad_client, now=now
        )
        assert run_res.run.status == RunStatus.SUCCEEDED
        assert run_res.run.drafts_created == 0
        assert len(repo.drafts) == 0
        assert len(repo.cards) == 0

    async def test_acceptance_10_prompt_injection_flagged_and_secrets_never_leaked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Mục 16 #10] Prompt injection -> gắn cờ PROMPT_INJECTION_DETECTED, không lộ secret."""
        now = datetime.now(UTC)
        fx = _load_article_fixture("prompt_injection.json")["html_and_secret_exfil_injection"]
        inj_raw = RawArticle.model_validate(
            {
                **fx,
                "published_at": (now - timedelta(minutes=30)).isoformat(),
                "fetched_at": now.isoformat(),
            }
        )
        secret_gemini = "AIzaSuperSecretGeminiKey123456789"
        secret_supa = "sb-service-role-secret-998877"
        secret_tg = "12345678:AASecretTelegramBotToken999"

        cfg = load_config(
            CONFIG_DIR,
            env={
                "DRY_RUN": "true",
                "SUPABASE_URL": "https://liveproj.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": secret_supa,
                "GEMINI_API_KEY": secret_gemini,
                "GEMINI_MODEL": "gemini-2.5-flash",
                "TELEGRAM_BOT_TOKEN": secret_tg,
                "TELEGRAM_CHAT_ID": "-100999888",
            },
        )

        captured_contents: list[str] = []
        valid_schema = AIEditorResponseSchema(
            headline_en="US Treasury Yields Climb to 4.35%",
            headline_vi="Lợi suất Trái phiếu Mỹ tăng lên 4,35%",
            summary_vi="Lợi suất trái phiếu kho bạc Mỹ kỳ hạn 10 năm đạt 4,35%.",
            topic=Topic.MONETARY_POLICY,
            event_at=now.isoformat(),
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                ClaimSchema(
                    text="10-year Treasury yield reached 4.35%.",
                    evidence_ids=["ev-1"],
                    kind=ClaimKind.REPORTED,
                )
            ],
            key_figures=[
                KeyFigureSchema(
                    label="10Y Yield",
                    value="4.35%",
                    unit="%",
                    period="Dec 2026",
                    figure_kind=FigureKind.ACTUAL,
                    evidence_ids=["ev-1"],
                )
            ],
            importance_components=ImportanceComponentsSchema(
                economic_impact=24, timeliness=18, audience_relevance=8, novelty=7
            ),
            post_en="10-year Treasury yield reached 4.35%.",
        )

        class _SpyModels:
            async def generate_content(self, *, contents: Any, **_kw: Any) -> Any:
                captured_contents.append(str(contents))
                return SimpleNamespace(parsed=valid_schema, text="", usage_metadata=None)

        ai_client = GeminiEditorClient(
            api_key=secret_gemini,
            model="gemini-2.5-flash",
            client=SimpleNamespace(aio=SimpleNamespace(models=_SpyModels())),
        )

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[inj_raw],
                source_results={
                    "investing_news": SourceCrawlHealth(source_id="investing_news", success=True)
                },
            )

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        repo = LocalDryRunRepository(output_dir=tmp_path)
        res = await run_hourly_job(
            cfg, repo, dry_run=True, with_ai=True, ai_client=ai_client, now=now
        )

        assert len(captured_contents) == 1
        prompt_sent = captured_contents[0]
        assert "<UNTRUSTED_EVIDENCE_DATA>" in prompt_sent
        for secret in (secret_gemini, secret_supa, secret_tg):
            assert secret not in prompt_sent
            assert secret not in res.model_dump_json()

        assert len(repo.drafts) == 1
        saved_draft = next(iter(repo.drafts.values()))
        assert RiskFlag.PROMPT_INJECTION_DETECTED in saved_draft.risk_flags
        assert saved_draft.status == DraftStatus.NEEDS_REVIEW
        assert saved_draft.score.eligible_telegram is False
        assert saved_draft.score.eligible_breaking is False

    async def test_acceptance_11_ssrf_redirect_and_oversized_response_blocked(
        self, patched_dns: dict[str, str]
    ) -> None:
        """[Mục 16 #11] SSRF/redirect về 127.0.0.1, 169.254.169.254, response lớn -> block."""
        _ = patched_dns

        for bad_url in (
            "http://127.0.0.1:8000/admin",
            "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
            "http://evil-loopback.example.test/rss.xml",
            "http://evil-metadata.example.test/token",
        ):
            with pytest.raises(SSRFBlockedError):
                await validate_url_target(bad_url)

        with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
            router.get("https://ssrf-redirect.example.test/hop-loopback").mock(
                return_value=httpx.Response(302, headers={"Location": "http://127.0.0.1/secret"})
            )
            router.get("https://ssrf-redirect.example.test/hop-metadata").mock(
                return_value=httpx.Response(
                    302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
                )
            )
            loopback_route = router.get("http://127.0.0.1/secret").mock(
                return_value=httpx.Response(200, text="PWNED")
            )
            meta_route = router.get("http://169.254.169.254/latest/meta-data/").mock(
                return_value=httpx.Response(200, text="PWNED")
            )
            router.get("https://oversized.example.test/huge.xml").mock(
                return_value=httpx.Response(200, content=b"A" * 4096)
            )

            async with httpx.AsyncClient() as client:
                with pytest.raises(SSRFBlockedError):
                    await safe_fetch_bytes(
                        client, "https://ssrf-redirect.example.test/hop-loopback"
                    )
                with pytest.raises(SSRFBlockedError):
                    await safe_fetch_bytes(
                        client, "https://ssrf-redirect.example.test/hop-metadata"
                    )
                with pytest.raises(ResponseTooLargeError):
                    await safe_fetch_bytes(
                        client, "https://oversized.example.test/huge.xml", max_bytes=1024
                    )

                # Also verify crawl_all_sources isolates oversized & SSRF sources cleanly
                sources = [
                    _make_source(
                        source_id="ssrf_src",
                        url="https://ssrf-redirect.example.test/hop-metadata",
                    ),
                    _make_source(
                        source_id="huge_src",
                        url="https://oversized.example.test/huge.xml",
                    ),
                ]
                batch = await crawl_all_sources(
                    sources,
                    _fast_http_cfg(max_response_bytes=1024),
                    client=client,
                )

            assert loopback_route.call_count == 0
            assert meta_route.call_count == 0
            assert batch.source_results["ssrf_src"].success is False
            assert "SSRFBlockedError" in (batch.source_results["ssrf_src"].error or "")
            assert batch.source_results["huge_src"].success is False
            assert "ResponseTooLargeError" in (batch.source_results["huge_src"].error or "")

    def test_acceptance_12_x_weighted_length_and_thread_splitting_preserves_urls_numbers(
        self,
    ) -> None:
        """[Mục 16 #12] Bài EN/VI, URL, emoji vượt 280 weighted -> thread 2-4 phần hoặc báo lỗi."""
        url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm"
        nfc_vi = "Lạm phát Việt Nam quý III/2026: ắ ề ợ ủ 🚨"
        assert weighted_x_length(nfc_vi) == weighted_x_length(unicodedata.normalize("NFD", nfc_vi))
        assert weighted_x_length(f"Link: {url}") == 6 + 23

        long_en = (
            "🚨 Federal Reserve policymakers voted 11-1 to keep the federal funds target range "
            "at 4.25%-4.50% while noting core PCE inflation eased to 2.6% YoY. Nonfarm payrolls "
            "expanded by 215,000 jobs and unemployment held steady at 4.0% across Q4 2026. "
            f"Markets repriced 10-year Treasury yields by 12 bps following {url}"
        )
        long_vi = (
            "🚨 Cục Dự trữ Liên bang Mỹ (Fed) giữ nguyên lãi suất điều hành ở mức 4,25%-4,50% "
            "với tỷ lệ bỏ phiếu 11-1 trong cuộc họp tháng 12/2026, đồng thời ghi nhận lạm phát "
            "PCE lõi hạ nhiệt về 2,6% so với cùng kỳ và việc làm phi nông nghiệp tăng 215.000. "
            f"Lợi suất trái phiếu Mỹ kỳ hạn 10 năm biến động 12 bps tại {url}"
        )

        en_parts = split_into_thread(long_en, max_parts=4, limit=280)
        vi_parts = split_into_thread(long_vi, max_parts=4, limit=280)
        assert 2 <= len(en_parts) <= 4
        assert 2 <= len(vi_parts) <= 4
        for parts in (en_parts, vi_parts):
            for idx, part in enumerate(parts, start=1):
                assert part.startswith(f"{idx}/{len(parts)} ")
                assert is_within_x_limit(part, 280)
            joined = " ".join(parts)
            assert url in joined

        assert "4.25%-4.50%" in " ".join(en_parts)
        assert "215,000" in " ".join(en_parts)
        assert "4,25%-4,50%" in " ".join(vi_parts)

        # build_post_package + quality gate reject un-split over-limit post
        now = datetime.now(UTC)
        art = _make_raw(url=url, published_at=now, fetched_at=now)
        norm = normalize_article(art)
        cluster = cluster_events([norm]).clusters[0]
        bundle = build_evidence_bundle(cluster)
        ai_long = AIEditorOutput(
            headline_en="Fed Holds Rates at 4.25%-4.50%",
            headline_vi="Fed giữ nguyên lãi suất 4,25%-4,50%",
            summary_vi="Fed giữ nguyên lãi suất điều hành.",
            topic=Topic.MONETARY_POLICY,
            event_at=now,
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                Claim(text="Target range 4.25%-4.50%", evidence_ids=["ev-1"], kind=ClaimKind.FACT)
            ],
            importance_components=ImportanceComponents(
                economic_impact=27, timeliness=18, audience_relevance=9, novelty=8
            ),
            post_en=long_en,
            post_vi=long_vi,
        )
        scoring_cfg = load_config(CONFIG_DIR, env={}).scoring
        over_gate = evaluate_quality_gates(cluster, bundle, ai_long, scoring_cfg, now=now)
        assert RiskFlag.LENGTH_VIOLATION in over_gate.risk_flags

        # build_post_package resolves into compliant single post + 2-4 part threads
        pkg = build_post_package(
            cluster,
            ai_long,
            evaluate_quality_gates(
                cluster,
                bundle,
                ai_long.model_copy(
                    update={
                        "post_en": "Fed holds rates at 4.25%-4.50%.",
                        "post_vi": "Fed giữ nguyên lãi suất.",
                    }
                ),
                scoring_cfg,
                now=now,
            ),
        )
        assert is_within_x_limit(pkg.post_en)
        assert is_within_x_limit(pkg.post_vi)
        assert is_within_x_limit(pkg.bilingual_post)

    def test_acceptance_13_pillow_card_long_vi_no_metric_1200x675_no_fake_chart(
        self, tmp_path: Path
    ) -> None:
        """[Mục 16 #13] Card headline dài/VI dấu đầy đủ/không metric -> PNG 1200x675, không fake."""
        req_no_metric = CardRenderRequest(
            draft_id=uuid4(),
            revision=1,
            template=CardTemplate.MACRO_DATA,
            brand_name="Economic Wire AI",
            topic=Topic.INFLATION,
            headline=(
                "Ngân hàng Nhà nước và Cục Thống kê Việt Nam công bố đánh giá tổng hợp về "
                "đà tăng trưởng kinh tế, áp lực lạm phát cơ bản, biến động tỷ giá USD/VND "
                "và triển vọng điều hành chính sách tiền tệ thận trọng trong quý IV/2026"
            ),
            metric_label="",
            metric_value="",
            bullet_points=[
                "Chỉ số giá tiêu dùng bình quân duy trì trong ngưỡng kiểm soát mục tiêu Quốc hội.",
                "Thanh khoản hệ thống ngân hàng ổn định, mặt bằng lãi suất huy động đi ngang.",
            ],
            source_attribution="Ngân hàng Nhà nước Việt Nam (SBV)",
            timestamp_label="2026-12-06 11:00 UTC | 18:00 ICT",
            verification_badge=VerificationStatus.VERIFIED,
            language=PostLanguage.VI,
        )
        res = render_card(req_no_metric, output_dir=tmp_path, verified_series=None)
        assert res.width == 1200
        assert res.height == 675
        assert res.file_path is not None and Path(res.file_path).is_file()
        assert len(res.png_bytes) > 5000
        assert "Ngân hàng Nhà nước" in res.alt_text

        with Image.open(io.BytesIO(res.png_bytes)) as img:
            assert img.format == "PNG"
            assert img.size == (1200, 675)
            # Without verified_series or metric_value, right-hand chart pod is NOT drawn;
            # passing a real VerifiedSeries changes the right-hand region measurably.
            no_chart_crop = img.crop((800, 260, 1120, 520)).tobytes()

        from economic_wire.content.render import VerifiedSeries, VerifiedSeriesPoint

        res_with_series = render_card(
            req_no_metric,
            verified_series=VerifiedSeries(
                title="CPI YoY",
                unit="%",
                source="GSO",
                points=[
                    VerifiedSeriesPoint(label="Q3", value=3.4),
                    VerifiedSeriesPoint(label="Q4", value=3.6),
                ],
            ),
        )
        with Image.open(io.BytesIO(res_with_series.png_bytes)) as img_chart:
            assert img_chart.crop((800, 260, 1120, 520)).tobytes() != no_chart_crop

    async def test_acceptance_14_hourly_job_idempotent_on_consecutive_runs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Mục 16 #14] Chạy run_hourly_job 2 lần -> không duplicate event/draft/outbox."""
        # Fixed 12:07 ICT (05:07 UTC) so daily_recap (20:00 ICT) does not vary by clock time.
        now = datetime(2026, 12, 6, 5, 7, tzinfo=UTC)
        raw = _make_raw(
            source_id="fed_press",
            source_guid="fed-idem-2026-12",
            url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm",
            published_at=now - timedelta(minutes=30),
            fetched_at=now - timedelta(minutes=25),
        )

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[raw],
                source_results={
                    "fed_press": SourceCrawlHealth(source_id="fed_press", success=True)
                },
            )

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        cfg = load_config(CONFIG_DIR, env={"TELEGRAM_ENABLED": "true"})
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={"bootstrap_completed": True, "telegram_enabled": True},
        )

        res1 = await run_hourly_job(cfg, repo, dry_run=True, now=now)
        assert res1.run.articles_new == 1
        assert res1.run.drafts_created == 1
        assert res1.run.notifications_queued == 1
        assert len(repo.clusters) == 1
        assert len(repo.drafts) == 1
        assert len(repo.outbox) == 1

        # Second consecutive run with exact same input
        res2 = await run_hourly_job(cfg, repo, dry_run=True, now=now + timedelta(minutes=5))
        assert res2.run.articles_new == 0
        assert res2.run.drafts_created == 0
        assert res2.run.notifications_queued == 0
        assert len(repo.clusters) == 1
        assert len(repo.drafts) == 1
        assert len(repo.outbox) == 1

    @respx.mock
    async def test_acceptance_15_telegram_429_retry_after_and_timeout_delivery_unknown(
        self, tmp_path: Path
    ) -> None:
        """[Mục 16 #15] Telegram 429/timeout sau gửi -> retry_after hoặc delivery_unknown."""
        token = "777888:TEST_TELEGRAM_TOKEN"
        tg = TelegramClient(bot_token=token, chat_id="-100777888")
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={"bootstrap_completed": True},
            write_files=False,
        )
        notif = repo.enqueue_outbox(
            OutboxNotification(
                dedup_key="draft:fed-tg-test:v1",
                chat_id="-100777888",
                message_text="Fed maintains target range at 4.25%-4.50%",
            )
        )
        dispatcher = OutboxDispatcher(repo, tg)

        # 1. HTTP 429 with retry_after=30
        respx.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
            return_value=httpx.Response(
                429,
                json={"ok": False, "parameters": {"retry_after": 30}, "description": "Slow down"},
            )
        )
        t0 = datetime.now(UTC) - timedelta(seconds=60)
        rep1 = await dispatcher.dispatch(
            telegram_enabled=True, max_per_run=5, max_per_day=10, dry_run=False, now=t0
        )
        assert rep1.retried == 1
        stored = repo.outbox[notif.id]
        assert stored.status == NotificationStatus.FAILED
        assert stored.next_retry_at == t0 + timedelta(seconds=30)

        # 2. ReadTimeout after POST -> DELIVERY_UNKNOWN (never re-claimed automatically)
        respx.clear()
        send_route = respx.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
            side_effect=httpx.ReadTimeout("timeout after POST write")
        )
        rep2 = await dispatcher.dispatch(
            telegram_enabled=True,
            max_per_run=5,
            max_per_day=10,
            dry_run=False,
            now=datetime.now(UTC),
        )
        assert rep2.delivery_unknown == 1
        assert repo.outbox[notif.id].status == NotificationStatus.DELIVERY_UNKNOWN
        assert repo.claim_outbox(limit=5) == []
        assert send_route.call_count == 1

    async def test_acceptance_16_dry_run_makes_no_supabase_telegram_or_paid_ai_calls(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Mục 16 #16] DRY_RUN=true -> không ghi Supabase, không Telegram, không AI mặc định."""
        now = datetime.now(UTC)
        raw = _make_raw(published_at=now - timedelta(minutes=20), fetched_at=now)

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[raw],
                source_results={
                    "fed_press": SourceCrawlHealth(source_id="fed_press", success=True)
                },
            )

        def _forbid(*_a: Any, **_kw: Any) -> Any:
            raise AssertionError("Forbidden network/paid call during DRY_RUN=true!")

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        monkeypatch.setattr("economic_wire.storage.repository.create_client", _forbid)
        monkeypatch.setattr(GeminiEditorClient, "edit_cluster", _forbid)
        monkeypatch.setattr(TelegramClient, "send_notification", _forbid)

        cfg = load_config(
            CONFIG_DIR,
            env={
                "DRY_RUN": "true",
                "TELEGRAM_ENABLED": "true",
                "SUPABASE_URL": "https://prod.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "secret-role-key",
                "GEMINI_API_KEY": "AIzaRealKey",
                "GEMINI_MODEL": "gemini-2.5-flash",
                "TELEGRAM_BOT_TOKEN": "123:ABC",
                "TELEGRAM_CHAT_ID": "-1001",
            },
        )
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={"bootstrap_completed": True, "telegram_enabled": True},
        )
        res = await run_hourly_job(cfg, repo, dry_run=True, with_ai=False, now=now)
        assert res.run.dry_run is True
        assert res.run.ai_calls_used == 0
        assert res.run.notifications_sent == 0
        assert (tmp_path / "report_latest.json").is_file()
        assert len(list((tmp_path / "cards").rglob("*.png"))) >= 1

    async def test_acceptance_17_gemini_quota_exhausted_defers_pending_without_hallucinating(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Mục 16 #17] Gemini 429 hết quota -> pending/tiếp tục thu thập, không bịa/fail run."""
        now = datetime.now(UTC)
        raw_1 = _make_raw(
            source_id="fed_press",
            url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm",
            title="Fed keeps benchmark rate at 4.25%-4.50%",
            published_at=now - timedelta(minutes=20),
            fetched_at=now,
        )
        raw_2 = _make_raw(
            source_id="ecb_press",
            url="https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261206.en.html",
            title="ECB maintains deposit facility rate at 3.00%",
            summary_raw="ECB Governing Council kept the deposit rate at 3.00%.",
            region="EU",
            published_at=now - timedelta(minutes=15),
            fetched_at=now,
        )

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[raw_1, raw_2],
                source_results={
                    "fed_press": SourceCrawlHealth(source_id="fed_press", success=True),
                    "ecb_press": SourceCrawlHealth(source_id="ecb_press", success=True),
                },
            )

        class _Quota429Models:
            async def generate_content(self, **_kw: Any) -> Any:
                raise genai_errors.APIError(
                    429,
                    {"error": {"message": "RESOURCE_EXHAUSTED", "status": "RESOURCE_EXHAUSTED"}},
                )

        quota_client = GeminiEditorClient(
            api_key="AIzaTestQuotaKey123",
            model="gemini-2.5-flash",
            max_api_retries=1,
            retry_base_delay_seconds=0.0,
            client=SimpleNamespace(aio=SimpleNamespace(models=_Quota429Models())),
        )

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        cfg = load_config(CONFIG_DIR, env={})
        repo = LocalDryRunRepository(output_dir=tmp_path)

        res = await run_hourly_job(
            cfg, repo, dry_run=True, with_ai=True, ai_client=quota_client, now=now
        )
        assert res.run.status == RunStatus.SUCCEEDED
        assert res.run.articles_new == 2
        assert res.run.events_clustered == 2
        assert res.run.ai_calls_used == 0
        assert res.run.drafts_created == 0
        assert len(repo.clusters) == 2
        assert len(repo.drafts) == 0

    @respx.mock
    async def test_acceptance_18_db_outage_in_production_fails_safely_before_telegram(
        self,
    ) -> None:
        """[Mục 16 #18] DB outage khi dry_run=False -> fail an toàn trước khi gửi Telegram."""
        tg_token = "555666:TEST_OUTAGE_TOKEN"
        tg_route = respx.post(f"https://api.telegram.org/bot{tg_token}/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        )

        class _OutageRepository:
            def load_app_settings(self) -> dict[str, Any]:
                raise ConnectionError("Supabase PostgreSQL connection refused")

            def __getattr__(self, name: str) -> Any:
                raise ConnectionError(f"DB outage on {name}")

        prod_cfg = load_config(
            CONFIG_DIR,
            env={
                "DRY_RUN": "false",
                "SUPABASE_URL": "https://liveproj.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.valid",
                "GEMINI_API_KEY": "AIzaValidProdTestKey1234567890",
                "GEMINI_MODEL": "gemini-2.5-flash",
                "TELEGRAM_ENABLED": "true",
                "TELEGRAM_BOT_TOKEN": tg_token,
                "TELEGRAM_CHAT_ID": "-100123456",
            },
        )
        tg_client = TelegramClient(bot_token=tg_token, chat_id="-100123456")

        with pytest.raises(ConnectionError, match="Supabase"):
            await run_hourly_job(
                prod_cfg,
                _OutageRepository(),  # type: ignore[arg-type]
                dry_run=False,
                telegram_client=tg_client,
            )
        assert tg_route.call_count == 0

        # Also test mid-run DB outage after run started, before outbox dispatch
        class _MidRunOutageRepo:
            def load_app_settings(self) -> dict[str, Any]:
                return {"bootstrap_completed": True, "telegram_enabled": True}

            def load_source_states(self) -> dict[str, dict[str, Any]]:
                return {}

            def sync_sources(self, _sources: list[SourceConfig]) -> None:
                return None

            def start_run(self, run: RunSummary) -> RunSummary:
                return run

            def finish_run(self, run: RunSummary) -> RunSummary:
                return run

            def upsert_source_health(self, _items: list[Any]) -> None:
                raise ConnectionError("DB lost mid-run during upsert_source_health")

            def __getattr__(self, name: str) -> Any:
                raise ConnectionError(f"DB outage on {name}")

        # Patch crawl_all_sources so mid-run doesn't do real HTTP
        orig_crawl = hourly_mod.crawl_all_sources

        async def _empty_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult()

        hourly_mod.crawl_all_sources = _empty_crawl
        try:
            with pytest.raises(ConnectionError, match="upsert_source_health"):
                await run_hourly_job(
                    prod_cfg,
                    _MidRunOutageRepo(),  # type: ignore[arg-type]
                    dry_run=False,
                    telegram_client=tg_client,
                )
        finally:
            hourly_mod.crawl_all_sources = orig_crawl
        assert tg_route.call_count == 0

    def test_acceptance_19_sql_rls_private_bucket_and_admin_guard_inspection(self) -> None:
        """[Mục 16 #19] SQL RLS & Auth: bật RLS, public.is_admin(), bucket news-cards private."""
        schema_sql = (MIGRATIONS_DIR / "001_initial_schema.sql").read_text(encoding="utf-8")
        rls_sql = (MIGRATIONS_DIR / "002_rls_and_storage.sql").read_text(encoding="utf-8")

        tables = [
            "admin_users",
            "sources",
            "articles",
            "events",
            "event_articles",
            "drafts",
            "ai_cache",
            "daily_recaps",
            "notifications",
            "runs",
            "app_settings",
            "audit_logs",
        ]
        for tbl in tables:
            assert f"create table if not exists public.{tbl}" in schema_sql
            assert f"alter table public.{tbl} enable row level security;" in rls_sql
            assert f"on public.{tbl} for select" in rls_sql
            assert f"on public.{tbl} for insert" in rls_sql
            assert f"on public.{tbl} for update" in rls_sql
            assert f"on public.{tbl} for delete" in rls_sql

        # admin_users insert gated strictly by public.is_admin() so non-admin cannot self-enroll
        assert "create or replace function public.is_admin()" in rls_sql
        assert "revoke all on function public.is_admin() from public;" in rls_sql
        assert (
            'create policy "admin_users_insert_admin"\n'
            "    on public.admin_users for insert\n"
            "    to authenticated\n"
            "    with check (public.is_admin());"
        ) in rls_sql
        assert "using (public.is_admin() and user_id <> auth.uid());" in rls_sql

        # news-cards private bucket (public = false) & admin-only storage policies
        assert "'news-cards'" in rls_sql
        assert "false,\n    5242880,\n    array['image/png']" in rls_sql
        assert "set public = false" in rls_sql
        assert "using (bucket_id = 'news-cards' and public.is_admin())" in rls_sql

        # Authenticated dashboard edits cannot elevate verification_status to verified
        assert "Authenticated edits cannot elevate verification_status to verified" in schema_sql

    def test_acceptance_20_frontend_build_and_secret_scan_inspection(self) -> None:
        """[Mục 16 #20] Frontend build: check-dist-secrets, sourcemap=false, 0 secret src/dist."""
        check_script = (REPO_ROOT / "dashboard" / "scripts" / "check-dist-secrets.mjs").read_text(
            encoding="utf-8"
        )
        for token in ("SERVICE_ROLE", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN"):
            assert token in check_script

        vite_cfg = (REPO_ROOT / "dashboard" / "vite.config.ts").read_text(encoding="utf-8")
        assert "sourcemap: false" in vite_cfg

        forbidden_regexes = (
            re.compile(r"SERVICE_ROLE", re.IGNORECASE),
            re.compile(r"GEMINI_API_KEY", re.IGNORECASE),
            re.compile(r"TELEGRAM_BOT_TOKEN", re.IGNORECASE),
            re.compile(r"sb_secret_[A-Za-z0-9_-]+"),
            re.compile(r"AIza[0-9A-Za-z_-]{35}"),
        )

        # Always scan dashboard/src (excluding __tests__)
        dash_src = REPO_ROOT / "dashboard" / "src"
        for src_file in dash_src.rglob("*"):
            if not src_file.is_file() or "__tests__" in src_file.parts:
                continue
            text = src_file.read_text(encoding="utf-8")
            for rx in forbidden_regexes:
                assert not rx.search(text), f"Forbidden secret pattern {rx.pattern} in {src_file}"

        # When dashboard/dist exists (locally / after build step), inspect every built asset too
        dist_dir = REPO_ROOT / "dashboard" / "dist"
        if dist_dir.is_dir():
            assert (dist_dir / "index.html").is_file()
            for asset in dist_dir.rglob("*"):
                if not asset.is_file():
                    continue
                if asset.suffix.lower() not in {".js", ".mjs", ".css", ".html", ".json", ".svg"}:
                    continue
                content = asset.read_text(encoding="utf-8")
                for rx in forbidden_regexes:
                    assert not rx.search(content), (
                        f"Forbidden secret pattern {rx.pattern} in built asset {asset}"
                    )

    def test_acceptance_21_dashboard_mobile_ui_and_review_suite_inspection(self) -> None:
        """[Mục 16 #21] Dashboard Mobile UI & copy/edit/download/review qua Vitest & UI."""
        css = (REPO_ROOT / "dashboard" / "src" / "index.css").read_text(encoding="utf-8")
        assert "--touch-min: 44px" in css
        assert ".bottom-nav" in css or "--bottom-nav-height" in css

        detail_tsx = (
            REPO_ROOT / "dashboard" / "src" / "pages" / "DraftDetailPage.tsx"
        ).read_text(encoding="utf-8")
        assert "update_draft_with_lock" in detail_tsx
        assert "published_manual" in detail_tsx
        assert "copyTextToClipboard" in detail_tsx
        assert "XPhotoStudio" in detail_tsx or "NewsCardImage" in detail_tsx

        views_test = (
            REPO_ROOT / "dashboard" / "src" / "__tests__" / "dashboardViews.test.tsx"
        ).read_text(encoding="utf-8")
        for expected_case in (
            "update_draft_with_lock",
            "published_manual",
            "40001",
            "admin_users",
            "Copy EN",
        ):
            assert expected_case in views_test

        xlen_test = (
            REPO_ROOT / "dashboard" / "src" / "__tests__" / "xLength.test.ts"
        ).read_text(encoding="utf-8")
        assert "measureXWeightedLength" in xlen_test
        assert "U+1E00..U+1EFF" in xlen_test

    def test_acceptance_22_no_x_auto_publish_apis_or_browser_automation_anywhere(self) -> None:
        """[Mục 16 #22] Manual publish: không có api.twitter.com/api.x.com/tweepy/playwright."""
        forbidden = (
            "api.twitter.com",
            "api.x.com",
            "tweepy",
            "playwright",
            "selenium",
        )
        scan_roots = (
            REPO_ROOT / "src",
            REPO_ROOT / "scripts",
            REPO_ROOT / "dashboard" / "src",
            REPO_ROOT / "dashboard" / "scripts",
        )
        for root in scan_roots:
            for file_path in root.rglob("*"):
                if not file_path.is_file():
                    continue
                if "__tests__" in file_path.parts or file_path.suffix.lower() not in {
                    ".py",
                    ".ts",
                    ".tsx",
                    ".js",
                    ".mjs",
                }:
                    continue
                lowered = file_path.read_text(encoding="utf-8").lower()
                for marker in forbidden:
                    assert marker not in lowered, (
                        f"Prohibited X automation token {marker!r} found in {file_path}"
                    )

        pkg_json = (REPO_ROOT / "dashboard" / "package.json").read_text(encoding="utf-8").lower()
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
        for marker in forbidden:
            assert marker not in pkg_json
            assert marker not in pyproject

    async def test_acceptance_23_daily_recap_at_most_once_per_vn_day_no_duplicate_telegram(
        self, tmp_path: Path
    ) -> None:
        """[Mục 16 #23] Daily recap chạy lại cùng ngày VN -> tối đa 1 recap, không trùng TG."""
        cfg = load_config(CONFIG_DIR, env={"TELEGRAM_ENABLED": "true"})
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={"bootstrap_completed": True, "telegram_enabled": True},
        )
        # 2026-12-06 20:15 Asia/Ho_Chi_Minh == 13:15 UTC
        vn_2015 = datetime(2026, 12, 6, 13, 15, tzinfo=UTC)
        verified_draft = DraftRecord(
            event_id=uuid4(),
            idempotency_key="vn-recap-draft-1:v1",
            status=DraftStatus.READY,
            verification_status=VerificationStatus.VERIFIED,
            topic=Topic.MONETARY_POLICY,
            headline_en="Fed Holds Policy Rate Steady at 4.25%-4.50%",
            headline_vi="Fed giữ nguyên lãi suất điều hành 4,25%-4,50%",
            summary_vi="FOMC giữ nguyên biên độ lãi suất.",
            primary_source_url="https://www.federalreserve.gov/feeds/press_all.xml",
            primary_source_name="Federal Reserve",
            score=ScoreBreakdown(
                economic_impact=26,
                reliability_evidence=28,
                timeliness=18,
                audience_relevance=9,
                novelty=8,
                total_score=89,
                tier="standard",
                eligible_breaking=False,
                eligible_telegram=True,
                eligible_dashboard=True,
            ),
            created_at=vn_2015 - timedelta(hours=1),
            updated_at=vn_2015 - timedelta(hours=1),
        )
        repo.upsert_draft_idempotent(verified_draft)

        r1 = await run_daily_recap_job(cfg, repo, dry_run=True, now=vn_2015)
        r2 = await run_daily_recap_job(
            cfg, repo, dry_run=True, now=vn_2015 + timedelta(minutes=25)
        )
        r3 = await run_daily_recap_job(
            cfg, repo, dry_run=True, now=vn_2015 + timedelta(hours=2)
        )

        assert r1.created is True
        assert r1.enqueued is True
        assert r1.recap is not None
        assert r1.recap.recap_date == date(2026, 12, 6)
        assert r2.created is False and r2.skipped_reason == "already_exists"
        assert r3.created is False and r3.skipped_reason == "already_exists"
        assert len(repo.daily_recaps) == 1
        assert len(repo.outbox) == 1

    async def test_integration_seam_app_settings_scoring_thresholds_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """[Seam 1c] Override scoring_thresholds trong app_settings có hiệu lực ở lượt chạy sau."""
        now = datetime(2026, 12, 6, 5, 7, tzinfo=UTC)
        raw = _make_raw(published_at=now - timedelta(minutes=10), fetched_at=now)

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[raw],
                source_results={
                    "fed_press": SourceCrawlHealth(source_id="fed_press", success=True)
                },
            )

        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        cfg = load_config(CONFIG_DIR, env={"TELEGRAM_ENABLED": "true"})

        # _build_offline_dry_run_ai_output yields: impact(22)+rel(28)+time(16)+aud(8)+nov(7) = 81.
        # Raising telegram_min to 85 via app_settings must suppress Telegram eligibility.
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={
                "bootstrap_completed": True,
                "telegram_enabled": True,
                "scoring_thresholds": {
                    "breaking_min": 95,
                    "telegram_min": 85,
                    "dashboard_min": 50,
                },
            },
        )
        res = await run_hourly_job(cfg, repo, dry_run=True, now=now)
        assert res.run.drafts_created == 1
        draft = next(iter(repo.drafts.values()))
        assert draft.score.total_score < 85
        assert draft.score.eligible_telegram is False
        assert res.run.notifications_queued == 0
        assert len(repo.outbox) == 0
