"""Unit tests for Stage 1C: x_length, post, render, storage, Telegram outbox, and jobs."""

from __future__ import annotations

import io
import json
import unicodedata
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
import respx
from PIL import Image

from economic_wire.ai.gemini import AIInvocationResult
from economic_wire.config import AppConfig, ConfigError, load_config
from economic_wire.content.post import build_post_package
from economic_wire.content.render import (
    DEFAULT_FONTS_DIR,
    VerifiedSeries,
    VerifiedSeriesPoint,
    render_card,
)
from economic_wire.content.x_length import (
    is_within_x_limit,
    split_into_thread,
    weighted_x_length,
)
from economic_wire.crawler.registry import CrawlBatchResult, SourceCrawlHealth
from economic_wire.jobs import hourly as hourly_mod
from economic_wire.jobs.daily_recap import run_daily_recap_job
from economic_wire.jobs.retention import run_retention_job
from economic_wire.main import main as cli_main
from economic_wire.models import (
    AIEditorOutput,
    CardRenderRequest,
    CardTemplate,
    Claim,
    ClaimKind,
    DraftRecord,
    DraftStatus,
    EventCluster,
    EvidenceItem,
    FigureKind,
    ImportanceComponents,
    KeyFigure,
    NormalizedArticle,
    NotificationStatus,
    OutboxNotification,
    PostLanguage,
    RawArticle,
    RiskFlag,
    RunStatus,
    ScoreBreakdown,
    SourceConfig,
    SourceType,
    Topic,
    TrustTier,
    VerificationStatus,
)
from economic_wire.notifications.outbox import OutboxDispatcher
from economic_wire.notifications.telegram import (
    DeliveryOutcome,
    TelegramClient,
    redact_telegram_secrets,
)
from economic_wire.pipeline.cluster import ClusterResult
from economic_wire.pipeline.deduplicate import DeduplicationResult
from economic_wire.pipeline.evidence import EvidenceBundle
from economic_wire.pipeline.quality_gate import QualityGateResult
from economic_wire.storage.repository import LocalDryRunRepository, SupabaseRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"


def _make_article(
    *,
    source_id: str = "fed_press",
    source_name: str = "Federal Reserve",
    trust_tier: TrustTier = TrustTier.OFFICIAL_PRIMARY,
    url: str = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260101a.htm",
    title: str = "Federal Reserve holds policy rate at 4.25%-4.50%",
    fetched_at: datetime | None = None,
) -> NormalizedArticle:
    now = fetched_at or datetime.now(UTC)
    return NormalizedArticle(
        source_id=source_id,
        source_name=source_name,
        source_type=SourceType.RSS,
        trust_tier=trust_tier,
        raw_url=url,
        canonical_url=url,
        title=title,
        normalized_title=title.lower(),
        summary_excerpt="The Committee decided to maintain the target range at 4.25% to 4.50%.",
        content_excerpt="Full policy statement excerpt with verified rate band.",
        content_hash=f"hash-{uuid4().hex[:12]}",
        title_hash=f"thash-{uuid4().hex[:12]}",
        independent_group_key=source_id,
        topics=[Topic.MONETARY_POLICY],
        published_at=now,
        updated_at=now,
        fetched_at=now,
        event_at=now,
    )


def _make_score(total: int, *, eligible_breaking: bool = False) -> ScoreBreakdown:
    remaining = total
    imp = min(30, remaining)
    remaining -= imp
    rel = min(30, remaining)
    remaining -= rel
    tim = min(20, remaining)
    remaining -= tim
    aud = min(10, remaining)
    remaining -= aud
    nov = min(10, remaining)

    tier = (
        "breaking"
        if total >= 90
        else ("standard" if total >= 70 else ("dashboard_only" if total >= 50 else "filtered"))
    )
    return ScoreBreakdown(
        economic_impact=imp,
        reliability_evidence=rel,
        timeliness=tim,
        audience_relevance=aud,
        novelty=nov,
        total_score=total,
        tier=tier,
        eligible_breaking=eligible_breaking,
        eligible_telegram=total >= 70,
        eligible_dashboard=total >= 50,
    )


def _make_gate_result(
    score: ScoreBreakdown,
    *,
    verification_status: VerificationStatus = VerificationStatus.VERIFIED,
    draft_status: DraftStatus = DraftStatus.READY,
    risk_flags: list[RiskFlag] | None = None,
) -> QualityGateResult:
    return QualityGateResult(
        passed=verification_status == VerificationStatus.VERIFIED and score.eligible_dashboard,
        final_verification_status=verification_status,
        suggested_draft_status=draft_status,
        risk_flags=risk_flags or [],
        reasons=[],
        score=score,
    )


class TestXLength:
    def test_weighted_length_urls_vietnamese_nfc_and_emoji(self) -> None:
        assert weighted_x_length("") == 0
        assert weighted_x_length("Fed holds rates") == 15

        # URL always counts as 23 regardless of length; trailing punctuation counts as 1
        long_url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260101a.htm"
        assert weighted_x_length(f"See {long_url}.") == 4 + 23 + 1
        assert weighted_x_length("See (https://t.co/a)") == 5 + 23 + 1

        # Vietnamese Latin Extended Additional (U+1E00..U+1EFF) has weight 2; NFC == NFD
        nfc_sample = "Đà tăng lạm phát quý III/2026: ắ ề ợ ủ"
        nfd_sample = unicodedata.normalize("NFD", nfc_sample)
        assert weighted_x_length(nfc_sample) == weighted_x_length(nfd_sample)

        assert weighted_x_length("a") == 1
        assert weighted_x_length("ắ") == 2
        assert weighted_x_length("ề") == 2
        assert weighted_x_length("ợ") == 2
        assert weighted_x_length("ủ") == 2
        assert weighted_x_length("—") == 1
        assert weighted_x_length("📊") == 2
        assert weighted_x_length("中") == 2

        assert is_within_x_limit("x" * 280) is True
        assert is_within_x_limit("x" * 281) is False

    def test_split_into_thread_preserves_urls_and_numbers(self) -> None:
        short = "Fed held rates steady at 4.25%-4.50%."
        assert split_into_thread(short) == [short]

        url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260101a.htm"
        long_text = (
            "Federal Reserve officials voted 11-1 to keep the benchmark federal funds target "
            "range at 4.25%-4.50% in January 2026 while noting core PCE inflation slowed to "
            "2.6% YoY. Policymakers signaled patience on future cuts as nonfarm payrolls "
            "rose 215,000 and unemployment held at 4.0% across Q1. Market yields climbed "
            f"12 bps on the 10-year note following the statement at {url}"
        )
        parts = split_into_thread(long_text, max_parts=4, limit=280)
        assert 2 <= len(parts) <= 4
        for idx, part in enumerate(parts, start=1):
            assert part.startswith(f"{idx}/{len(parts)} ")
            assert is_within_x_limit(part, 280)

        joined = " ".join(parts)
        assert url in joined
        assert "4.25%-4.50%" in joined
        assert "215,000" in joined
        assert "2.6%" in joined


class TestPostPackage:
    def test_breaking_gating_internal_note_isolation_and_url_safety(self) -> None:
        art = _make_article()
        cluster = EventCluster(
            cluster_key="fed-rate-2026",
            canonical_title=art.title,
            topic=Topic.MONETARY_POLICY,
            articles=[art],
            independent_group_keys=["fed_press"],
            has_official_primary=True,
            verification_status=VerificationStatus.VERIFIED,
        )
        ai_out = AIEditorOutput(
            headline_en="Fed Holds Benchmark Rate at 4.25%-4.50%",
            headline_vi="Fed giữ nguyên lãi suất ở mức 4,25%-4,50%",
            summary_vi="Cục Dự trữ Liên bang giữ nguyên lãi suất điều hành.",
            topic=Topic.MONETARY_POLICY,
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                Claim(
                    text="Target range unchanged at 4.25%-4.50%.",
                    evidence_ids=["ev_1"],
                    kind=ClaimKind.FACT,
                )
            ],
            key_figures=[
                KeyFigure(
                    label="Fed Funds",
                    value="4.25%-4.50%",
                    unit="%",
                    period="Jan 2026",
                    figure_kind=FigureKind.ACTUAL,
                    evidence_ids=["ev_1"],
                )
            ],
            potential_impact_vi="NHẬN ĐỊNH NỘI BỘ: Áp lực tỷ giá USD/VND có thể hạ nhiệt nhẹ.",
            importance_components=ImportanceComponents(
                economic_impact=28, timeliness=18, audience_relevance=9, novelty=9
            ),
            post_en=(
                "BREAKING: Fed holds benchmark rate at 4.25%-4.50%. "
                "NHẬN ĐỊNH NỘI BỘ: Áp lực tỷ giá USD/VND có thể hạ nhiệt nhẹ. "
                "See fake link https://evil-hallucinated.example/fake"
            ),
            post_vi="BREAKING: Fed giữ nguyên lãi suất 4,25%-4,50%.",
            card_headline="Fed Holds Rates at 4.25%-4.50%",
            card_metric="4.25%-4.50%",
        )

        # Case 1: Not eligible_breaking (score 82) -> BREAKING must be stripped
        non_breaking = build_post_package(
            cluster,
            ai_out,
            _make_gate_result(_make_score(82, eligible_breaking=False)),
            brand_name="Economic Wire AI",
        )
        assert non_breaking.is_breaking is False
        assert not non_breaking.post_en.startswith("BREAKING:")
        assert not non_breaking.post_vi.startswith("BREAKING:")
        assert "NHẬN ĐỊNH NỘI BỘ" not in non_breaking.post_en
        assert "NHẬN ĐỊNH NỘI BỘ" in non_breaking.internal_note_vi
        assert "evil-hallucinated.example" not in non_breaking.post_en
        assert art.canonical_url in non_breaking.post_en
        assert is_within_x_limit(non_breaking.post_en)
        assert is_within_x_limit(non_breaking.post_vi)
        assert is_within_x_limit(non_breaking.bilingual_post)

        # Case 2: Score 94 & eligible_breaking=True -> BREAKING allowed
        breaking = build_post_package(
            cluster,
            ai_out,
            _make_gate_result(_make_score(94, eligible_breaking=True)),
            brand_name="Economic Wire AI",
        )
        assert breaking.is_breaking is True
        assert breaking.post_en.startswith("BREAKING: ")
        assert breaking.post_vi.startswith("BREAKING: ")


class TestPillowCardRenderer:
    def test_bundled_ofl_fonts_exist(self) -> None:
        assert (DEFAULT_FONTS_DIR / "OFL.txt").is_file()
        assert (DEFAULT_FONTS_DIR / "BeVietnamPro-Regular.ttf").is_file()
        assert (DEFAULT_FONTS_DIR / "BeVietnamPro-Bold.ttf").is_file()

    @pytest.mark.parametrize("template", list(CardTemplate))
    def test_render_all_five_templates_vietnamese_1200x675(
        self, tmp_path: Path, template: CardTemplate
    ) -> None:
        req = CardRenderRequest(
            draft_id=uuid4(),
            revision=1,
            template=template,
            brand_name="Economic Wire AI",
            topic=Topic.INFLATION,
            headline=(
                "Đà tăng lạm phát quý III/2026 tại khu vực đồng Euro "
                "vượt dự báo trong bối cảnh giá năng lượng biến động mạnh"
            ),
            metric_label="CPI YOY (Q3/2026)",
            metric_value="3.4%",
            metric_delta="↑ +0.3 pp vs prev",
            metric_is_positive=False,
            bullet_points=[
                "Lạm phát lõi duy trì ở mức 2,9% theo số liệu chính thức của Eurostat.",
                "Ngân hàng Trung ương Châu Âu (ECB) theo dõi sát diễn biến tiền lương.",
                "Tác động trực tiếp đến kỳ vọng lãi suất điều hành trong quý IV/2026.",
            ],
            source_attribution="Eurostat / ECB Official Release",
            timestamp_label="2026-10-01 09:00 UTC | 16:00 ICT",
            verification_badge=VerificationStatus.VERIFIED,
            language=PostLanguage.VI,
        )

        series = (
            VerifiedSeries(
                title="Euro Area CPI YoY",
                unit="%",
                source="Eurostat",
                points=[
                    VerifiedSeriesPoint(label="Q1", value=2.4),
                    VerifiedSeriesPoint(label="Q2", value=2.9),
                    VerifiedSeriesPoint(label="Q3", value=3.4),
                ],
            )
            if template == CardTemplate.MACRO_DATA
            else None
        )

        result = render_card(req, output_dir=tmp_path, verified_series=series)
        assert result.width == 1200
        assert result.height == 675
        assert result.storage_path == f"{req.draft_id}/1.png"
        assert result.file_path is not None
        out_file = Path(result.file_path)
        assert out_file.is_file()
        assert len(result.png_bytes) > 5000
        assert "Đà tăng lạm phát quý III/2026" in result.alt_text

        with Image.open(io.BytesIO(result.png_bytes)) as img:
            assert img.format == "PNG"
            assert img.size == (1200, 675)
            colors = img.getcolors(maxcolors=4096)
            assert colors is None or len(colors) > 10


class TestRepositoryAndRetention:
    def test_local_dry_run_repository_and_retention_protection(self, tmp_path: Path) -> None:
        repo = LocalDryRunRepository(output_dir=tmp_path)
        now = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
        old_time = now - timedelta(days=200)

        prot_art = _make_article(
            url="https://www.federalreserve.gov/protected.htm", fetched_at=old_time
        )
        exp_art = _make_article(
            url="https://www.federalreserve.gov/expired.htm", fetched_at=old_time
        )
        repo.upsert_articles([prot_art, exp_art])

        prot_event = EventCluster(
            cluster_key="prot-event",
            canonical_title="Protected Event",
            articles=[prot_art],
            last_updated_at=old_time,
        )
        exp_event = EventCluster(
            cluster_key="exp-event",
            canonical_title="Expired Event",
            articles=[exp_art],
            last_updated_at=old_time,
        )
        repo.upsert_cluster(prot_event)
        repo.upsert_cluster(exp_event)

        prot_card_path = f"{uuid4()}/1.png"
        exp_card_path = f"{uuid4()}/1.png"
        repo.upload_card_png(prot_card_path, b"PNG_PROTECTED")
        repo.upload_card_png(exp_card_path, b"PNG_EXPIRED")
        repo.card_created_at[prot_card_path] = old_time
        repo.card_created_at[exp_card_path] = old_time

        prot_draft = DraftRecord(
            event_id=prot_event.id,
            idempotency_key="prot-event:v1",
            status=DraftStatus.APPROVED,
            verification_status=VerificationStatus.VERIFIED,
            headline_en="Protected Approved Draft",
            headline_vi="Bản nháp đã duyệt",
            summary_vi="Nội dung được bảo vệ.",
            primary_source_url=prot_art.canonical_url,
            card_storage_path=prot_card_path,
            evidence_items=[
                EvidenceItem(
                    evidence_id="ev_1",
                    article_id=prot_art.id,
                    source_id=prot_art.source_id,
                    source_type=prot_art.source_type,
                    trust_tier=prot_art.trust_tier,
                    independent_group_key=prot_art.independent_group_key,
                    url=prot_art.canonical_url,
                    title=prot_art.title,
                )
            ],
            score=_make_score(88),
            created_at=old_time,
            updated_at=old_time,
        )
        exp_draft = DraftRecord(
            event_id=exp_event.id,
            idempotency_key="exp-event:v1",
            status=DraftStatus.NEW,
            verification_status=VerificationStatus.UNVERIFIED,
            headline_en="Expired Unapproved Draft",
            headline_vi="Bản nháp hết hạn",
            summary_vi="Sẽ bị xóa.",
            primary_source_url=exp_art.canonical_url,
            card_storage_path=exp_card_path,
            score=_make_score(55),
            created_at=old_time,
            updated_at=old_time,
        )
        repo.upsert_draft_idempotent(prot_draft)
        repo.upsert_draft_idempotent(exp_draft)

        # Dry run retention: nothing deleted
        dry_report = run_retention_job(
            load_config(CONFIG_DIR, env={}), repo, dry_run=True, now=now
        )
        assert dry_report.dry_run is True
        assert dry_report.protected_drafts == 1
        assert dry_report.drafts_eligible == 1
        assert dry_report.drafts_deleted == 0
        assert exp_draft.id in repo.drafts

        # Live retention: expired draft/article/card removed; protected kept
        live_report = run_retention_job(
            load_config(CONFIG_DIR, env={}), repo, dry_run=False, now=now
        )
        assert live_report.drafts_deleted == 1
        assert live_report.articles_deleted == 1
        assert live_report.images_deleted == 1
        assert prot_draft.id in repo.drafts
        assert prot_art.id in repo.articles
        assert repo.download_card_png(prot_card_path) == b"PNG_PROTECTED"
        assert exp_draft.id not in repo.drafts
        assert exp_art.id not in repo.articles
        assert repo.download_card_png(exp_card_path) is None

    def test_supabase_repository_column_mappings_with_mock_client(self) -> None:
        mock_client = MagicMock()
        art = _make_article()
        cluster = EventCluster(
            cluster_key="cpi-2026-10",
            canonical_title="CPI Update",
            articles=[art],
            revision=3,
        )
        draft = DraftRecord(
            event_id=cluster.id,
            idempotency_key="cpi-2026-10:v3",
            revision=3,
            headline_en="CPI Update",
            headline_vi="Cập nhật CPI",
            summary_vi="Tóm tắt CPI.",
            primary_source_url=art.canonical_url,
            score=_make_score(78),
        )
        src = SourceConfig(
            id="bls_cpi",
            name="BLS",
            type=SourceType.RSS,
            url="https://www.bls.gov/feed/cpi.rss",
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
        )

        captured: dict[str, Any] = {}
        query_methods = (
            "select",
            "update",
            "delete",
            "eq",
            "gte",
            "lt",
            "in_",
            "limit",
            "order",
        )

        def _table_side_effect(name: str) -> MagicMock:
            builder = MagicMock()

            def _exec() -> MagicMock:
                res = MagicMock()
                if name == "sources":
                    res.data = []
                elif name == "drafts":
                    res.data = [] if "get" in captured else [captured["draft_insert"]]
                else:
                    res.data = captured.get(f"{name}_last", [])
                return res

            def _upsert(payload: Any, **_kw: Any) -> MagicMock:
                captured[name] = payload
                captured[f"{name}_last"] = payload if isinstance(payload, list) else [payload]
                return builder

            def _insert(payload: Any, **_kw: Any) -> MagicMock:
                captured["draft_insert"] = payload
                return builder

            for m in query_methods:
                getattr(builder, m).return_value = builder
            builder.upsert.side_effect = _upsert
            builder.insert.side_effect = _insert
            builder.execute.side_effect = _exec
            return builder

        mock_client.table.side_effect = _table_side_effect
        repo = SupabaseRepository(client=mock_client)

        repo.sync_sources([src])
        assert captured["sources"][0]["source_type"] == "rss"

        repo.upsert_articles([art])
        assert "updated_source_at" in captured["articles"][0]
        assert "updated_at" not in captured["articles"][0]

        repo.upsert_cluster(cluster)
        assert captured["events"]["latest_revision"] == 3
        assert "revision" not in captured["events"]

        captured["get"] = True
        repo.upsert_draft_idempotent(draft)
        assert captured["draft_insert"]["total_score"] == 78
        assert captured["draft_insert"]["score_breakdown"]["total_score"] == 78


class TestTelegramAndOutbox:
    @respx.mock
    async def test_telegram_html_escaping_long_caption_split_and_secret_redaction(self) -> None:
        token = "999111:SECRET_BOT_TOKEN_XYZ"
        client = TelegramClient(bot_token=token, chat_id="-100123456")

        photo_route = respx.post(f"https://api.telegram.org/bot{token}/sendPhoto").mock(
            return_value=httpx.Response(200, json={"ok": True, "result": {"message_id": 101}})
        )
        msg_route = respx.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True, "result": {"message_id": 102}})
        )

        long_body = (
            "Headline <script>alert(1)</script> & CPI > 3%\n"
            + ("Chi tiết vĩ mô. " * 90)
        )
        res = await client.send_notification(
            message_text=long_body,
            photo_bytes=b"\x89PNG\r\n\x1a\n...",
            dashboard_url="https://ew.example/#/drafts/1",
            source_url="https://www.federalreserve.gov/press.htm",
        )
        assert res.outcome == DeliveryOutcome.SENT
        assert res.message_ids == [101, 102]
        assert photo_route.called
        assert msg_route.called

        sent_msg_payload = json.loads(msg_route.calls[0].request.content.decode("utf-8"))
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in sent_msg_payload["text"]
        assert "&amp;" in sent_msg_payload["text"]
        buttons = sent_msg_payload["reply_markup"]["inline_keyboard"][0]
        assert [b["text"] for b in buttons] == ["Mở bản tin trên Dashboard", "Xem nguồn"]
        assert all("callback_data" not in b for b in buttons)

        redacted = redact_telegram_secrets(
            f"Error calling https://api.telegram.org/bot{token}/sendPhoto", token
        )
        assert token not in redacted
        assert "***REDACTED***" in redacted

    @respx.mock
    async def test_outbox_429_retry_timeout_delivery_unknown_quota_and_bootstrap(
        self, tmp_path: Path
    ) -> None:
        token = "12345:TEST_TOKEN"
        tg = TelegramClient(bot_token=token, chat_id="-1001")

        # 1. Bootstrap skip test
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={"bootstrap_completed": False},
            write_files=False,
        )
        queued = repo.enqueue_outbox(
            OutboxNotification(
                dedup_key="hist-1",
                chat_id="-1001",
                message_text="Historical 48h item",
            )
        )
        dispatcher = OutboxDispatcher(repo, tg)
        boot_report = await dispatcher.dispatch(
            telegram_enabled=True,
            max_per_run=5,
            max_per_day=10,
            dry_run=False,
        )
        assert boot_report.bootstrap_skipped is True
        assert repo.load_app_settings()["bootstrap_completed"] is True
        assert len([n for n in repo.outbox.values() if n.status == NotificationStatus.SENT]) == 0

        # 2. HTTP 429 retry_after handling (now in recent past so step 3 can claim after backoff)
        respx.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
            return_value=httpx.Response(
                429,
                json={"ok": False, "parameters": {"retry_after": 45}, "description": "Slow down"},
            )
        )
        past_now = datetime.now(UTC) - timedelta(minutes=5)
        r429 = await dispatcher.dispatch(
            telegram_enabled=True, max_per_run=5, max_per_day=10, dry_run=False, now=past_now
        )
        assert r429.retried == 1
        assert repo.outbox[queued.id].status == NotificationStatus.FAILED
        assert repo.outbox[queued.id].next_retry_at == past_now + timedelta(seconds=45)

        # 3. ReadTimeout after POST dispatched -> DELIVERY_UNKNOWN (not re-claimed)
        respx.clear()
        respx.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
            side_effect=httpx.ReadTimeout("timed out after write")
        )
        r_to = await dispatcher.dispatch(
            telegram_enabled=True,
            max_per_run=5,
            max_per_day=10,
            dry_run=False,
            now=datetime.now(UTC),
        )
        assert r_to.delivery_unknown == 1
        assert repo.outbox[queued.id].status == NotificationStatus.DELIVERY_UNKNOWN
        assert repo.claim_outbox(limit=5) == []

        # 4. Daily quota cap (max_per_day = 2)
        respx.clear()
        respx.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True, "result": {"message_id": 555}})
        )
        for i in range(4):
            repo.enqueue_outbox(
                OutboxNotification(
                    dedup_key=f"cap-{i}",
                    chat_id="-1001",
                    message_text=f"Item {i}",
                )
            )
        r_cap = await dispatcher.dispatch(
            telegram_enabled=True,
            max_per_run=5,
            max_per_day=2,
            dry_run=False,
            now=datetime.now(UTC),
        )
        assert r_cap.sent == 2
        r_cap_2 = await dispatcher.dispatch(
            telegram_enabled=True,
            max_per_run=5,
            max_per_day=2,
            dry_run=False,
            now=datetime.now(UTC),
        )
        assert r_cap_2.skipped_reason == "quota_exhausted"


class TestDailyRecapAndHourlyJobs:
    async def test_daily_recap_idempotency_and_verified_filtering(self, tmp_path: Path) -> None:
        cfg = load_config(CONFIG_DIR, env={"TELEGRAM_ENABLED": "true"})
        repo = LocalDryRunRepository(
            output_dir=tmp_path,
            app_settings={"bootstrap_completed": True, "telegram_enabled": True},
        )

        # 2026-12-06 20:15 Asia/Ho_Chi_Minh == 13:15 UTC
        vn_evening = datetime(2026, 12, 6, 13, 15, tzinfo=UTC)
        art = _make_article(fetched_at=vn_evening)
        verified_draft = DraftRecord(
            event_id=uuid4(),
            idempotency_key="recap-v1",
            status=DraftStatus.READY,
            verification_status=VerificationStatus.VERIFIED,
            topic=Topic.MONETARY_POLICY,
            headline_en="Fed Keeps Policy Rate Steady",
            headline_vi="Fed giữ nguyên lãi suất điều hành",
            summary_vi="Thông cáo FOMC giữ nguyên lãi suất.",
            primary_source_url=art.canonical_url,
            primary_source_name="Federal Reserve",
            score=_make_score(86),
            created_at=vn_evening - timedelta(hours=2),
            updated_at=vn_evening - timedelta(hours=2),
        )
        unverified_draft = DraftRecord(
            event_id=uuid4(),
            idempotency_key="recap-unver",
            status=DraftStatus.NEEDS_REVIEW,
            verification_status=VerificationStatus.NEEDS_REVIEW,
            topic=Topic.GOLD,
            headline_en="Unverified Rumor",
            headline_vi="Tin đồn chưa kiểm chứng",
            summary_vi="Chưa có nguồn xác thực.",
            primary_source_url=art.canonical_url,
            score=_make_score(75),
            created_at=vn_evening - timedelta(hours=1),
            updated_at=vn_evening - timedelta(hours=1),
        )
        repo.upsert_draft_idempotent(verified_draft)
        repo.upsert_draft_idempotent(unverified_draft)

        # Before 20:00 VN -> skipped
        early = await run_daily_recap_job(
            cfg,
            repo,
            dry_run=True,
            now=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
        )
        assert early.created is False
        assert early.skipped_reason == "before_recap_hour"

        # After 20:00 VN -> created once, renders DAILY_RECAP PNG, enqueues once
        first = await run_daily_recap_job(cfg, repo, dry_run=True, now=vn_evening)
        assert first.created is True
        assert first.enqueued is True
        assert first.recap is not None
        assert first.recap.recap_date == date(2026, 12, 6)
        assert first.recap.top_draft_ids == [verified_draft.id]
        assert first.recap.card_storage_path is not None
        assert repo.download_card_png(first.recap.card_storage_path) is not None
        assert len(repo.outbox) == 1

        # Second invocation same VN day -> strictly idempotent no-op
        second = await run_daily_recap_job(
            cfg,
            repo,
            dry_run=True,
            now=vn_evening + timedelta(minutes=30),
        )
        assert second.created is False
        assert second.skipped_reason == "already_exists"
        assert len(repo.daily_recaps) == 1
        assert len(repo.outbox) == 1

    async def test_hourly_job_pipeline_bootstrap_and_fail_safe(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # First bootstrap after 20:00 ICT (13:30 UTC): daily_recap must stay suppressed.
        vn_evening = datetime(2026, 12, 6, 13, 30, tzinfo=UTC)
        vn_daytime_next = datetime(2026, 12, 7, 5, 7, tzinfo=UTC)
        art = _make_article()
        art = art.model_copy(
            update={
                "published_at": vn_evening - timedelta(minutes=30),
                "fetched_at": vn_evening - timedelta(minutes=25),
                "event_at": vn_evening - timedelta(minutes=30),
            }
        )
        raw_art = RawArticle(
            source_id="fed_press",
            source_name="Federal Reserve",
            source_type=SourceType.RSS,
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
            url=art.canonical_url,
            title=art.title,
            published_at=art.published_at,
            fetched_at=art.fetched_at,
        )
        batch = CrawlBatchResult(
            articles=[raw_art],
            source_results={"fed_press": SourceCrawlHealth(source_id="fed_press", success=True)},
        )
        cluster = EventCluster(
            cluster_key="fed-jan-2026",
            canonical_title=art.title,
            topic=Topic.MONETARY_POLICY,
            articles=[art],
            independent_group_keys=["fed_press"],
            has_official_primary=True,
            verification_status=VerificationStatus.VERIFIED,
            event_at=art.event_at,
            last_updated_at=vn_evening,
        )
        bundle = EvidenceBundle(
            cluster_id=cluster.id,
            evidence_items=[
                EvidenceItem(
                    evidence_id="ev-1",
                    article_id=art.id,
                    source_id=art.source_id,
                    source_type=art.source_type,
                    trust_tier=art.trust_tier,
                    independent_group_key=art.independent_group_key,
                    url=art.canonical_url,
                    title=art.title,
                    excerpt="Rate kept steady at 4.25%-4.50%.",
                    is_official_primary=True,
                )
            ],
            evidence_hash="ev-hash-1",
            baseline_verification=VerificationStatus.VERIFIED,
            independent_group_count=1,
            has_official_primary=True,
        )

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return batch

        monkeypatch.setattr(hourly_mod, "merge_source_overrides", lambda s, _o: s)
        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        monkeypatch.setattr(hourly_mod, "normalize_articles", lambda *_a, **_kw: [art])
        monkeypatch.setattr(
            hourly_mod,
            "deduplicate_articles",
            lambda arts, **_kw: DeduplicationResult(unique_articles=arts),
        )
        monkeypatch.setattr(
            hourly_mod,
            "cluster_events",
            lambda *_a: ClusterResult(clusters=[cluster], new_clusters=[cluster]),
        )
        monkeypatch.setattr(hourly_mod, "build_evidence_bundle", lambda *_a, **_kw: bundle)
        monkeypatch.setattr(
            hourly_mod,
            "evaluate_quality_gates",
            lambda *_a, **_kw: _make_gate_result(_make_score(84)),
        )

        cfg = load_config(CONFIG_DIR, env={"DRY_RUN": "true", "TELEGRAM_ENABLED": "true"})
        repo = LocalDryRunRepository(output_dir=tmp_path)

        # First run: bootstrap_completed is False -> sets watermark, suppresses outbox enqueue
        res1 = await hourly_mod.run_hourly_job(cfg, repo, dry_run=True, now=vn_evening)
        assert res1.bootstrap_completed_now is True
        assert res1.run.status == RunStatus.SUCCEEDED
        assert res1.run.drafts_created == 1
        assert res1.run.notifications_queued == 0
        assert len(repo.outbox) == 0
        assert (tmp_path / "report_latest.json").is_file()

        # Second run with new revision + --with-ai stubbed client -> queues notification
        cluster_v2 = cluster.model_copy(update={"revision": 2})
        monkeypatch.setattr(
            hourly_mod,
            "cluster_events",
            lambda *_a: ClusterResult(clusters=[cluster_v2], updated_clusters=[cluster_v2]),
        )

        class _FakeAI:
            async def edit_cluster(
                self, _cluster: EventCluster, _evidence: EvidenceBundle
            ) -> AIInvocationResult:
                return AIInvocationResult(
                    output=AIEditorOutput(
                        headline_en="Fed Holds Rates Steady",
                        headline_vi="Fed giữ nguyên lãi suất",
                        summary_vi="Tóm tắt chính thức.",
                        topic=Topic.MONETARY_POLICY,
                        verification_status=VerificationStatus.VERIFIED,
                        importance_components=ImportanceComponents(
                            economic_impact=26,
                            timeliness=17,
                            audience_relevance=9,
                            novelty=8,
                        ),
                        post_en="Fed keeps rates at 4.25%-4.50%.",
                        post_vi="Fed giữ nguyên lãi suất 4,25%-4,50%.",
                        card_headline="Fed Holds Rates",
                        card_metric="4.25%-4.50%",
                    )
                )

        res2 = await hourly_mod.run_hourly_job(
            cfg, repo, dry_run=True, with_ai=True, ai_client=_FakeAI(), now=vn_daytime_next
        )
        assert res2.bootstrap_completed_now is False
        assert res2.run.ai_calls_used == 1
        assert res2.run.notifications_queued == 1
        assert len(repo.outbox) == 1

        # Production fail-fast when DB/secrets missing (DRY_RUN=false)
        prod_cfg = AppConfig.model_validate({**cfg.model_dump(), "dry_run": False})
        with pytest.raises(ConfigError):
            await hourly_mod.run_hourly_job(prod_cfg, repo, dry_run=False)

    async def test_hourly_job_prioritizes_verified_official_and_skips_stale_discovery(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
        stale_art = NormalizedArticle(
            source_id="reuters_gnews",
            source_name="Google News",
            source_type=SourceType.RSS,
            trust_tier=TrustTier.DISCOVERY_ONLY,
            raw_url="https://news.google.com/rss/articles/stale1",
            canonical_url="https://news.google.com/rss/articles/stale1",
            title="Old rumor about minor index",
            normalized_title="old rumor about minor index",
            summary_excerpt="Brief snippet only.",
            content_hash="h-stale",
            title_hash="t-stale",
            topic=Topic.OTHER,
            independent_group_key="reuters",
            is_discovery_only=True,
            published_at=now - timedelta(days=4),
            fetched_at=now,
            event_at=now - timedelta(days=4),
        )
        low_art = NormalizedArticle(
            source_id="cnbc_markets",
            source_name="CNBC",
            source_type=SourceType.RSS,
            trust_tier=TrustTier.REPUTABLE_MEDIA,
            raw_url="https://www.cnbc.com/minor-corporate",
            canonical_url="https://www.cnbc.com/minor-corporate",
            title="Retailer updates store hours",
            normalized_title="retailer updates store hours",
            summary_excerpt="Routine corporate announcement with no macro figures.",
            content_hash="h-low",
            title_hash="t-low",
            topic=Topic.CORPORATE,
            independent_group_key="host:cnbc.com",
            published_at=now - timedelta(hours=3),
            fetched_at=now,
            event_at=now - timedelta(hours=3),
        )
        fed_art = _make_article()
        fed_art = fed_art.model_copy(
            update={
                "published_at": now - timedelta(minutes=30),
                "event_at": now - timedelta(minutes=30),
            }
        )

        stale_cluster = EventCluster(
            cluster_key="stale-rumor",
            canonical_title=stale_art.title,
            topic=Topic.OTHER,
            articles=[stale_art],
            independent_group_keys=["reuters"],
            has_official_primary=False,
            verification_status=VerificationStatus.UNVERIFIED,
            event_at=stale_art.event_at,
            last_updated_at=now,
        )
        low_cluster = EventCluster(
            cluster_key="corp-routine",
            canonical_title=low_art.title,
            topic=Topic.CORPORATE,
            articles=[low_art],
            independent_group_keys=["host:cnbc.com"],
            has_official_primary=False,
            verification_status=VerificationStatus.NEEDS_REVIEW,
            event_at=low_art.event_at,
            last_updated_at=now,
        )
        fed_cluster = EventCluster(
            cluster_key="fed-priority",
            canonical_title=fed_art.title,
            topic=Topic.MONETARY_POLICY,
            articles=[fed_art],
            independent_group_keys=["host:federalreserve.gov"],
            has_official_primary=True,
            verification_status=VerificationStatus.VERIFIED,
            event_at=fed_art.event_at,
            last_updated_at=now,
        )

        async def _fake_crawl(*_a: Any, **_kw: Any) -> CrawlBatchResult:
            return CrawlBatchResult(
                articles=[],
                source_results={
                    "fed_press": SourceCrawlHealth(source_id="fed_press", success=True)
                },
            )

        monkeypatch.setattr(hourly_mod, "merge_source_overrides", lambda s, _o: s)
        monkeypatch.setattr(hourly_mod, "crawl_all_sources", _fake_crawl)
        monkeypatch.setattr(
            hourly_mod,
            "normalize_articles",
            lambda *_a, **_kw: [stale_art, low_art, fed_art],
        )
        monkeypatch.setattr(
            hourly_mod,
            "deduplicate_articles",
            lambda arts, **_kw: DeduplicationResult(unique_articles=arts),
        )
        # Deliberately put stale & low-priority clusters BEFORE fed_cluster
        monkeypatch.setattr(
            hourly_mod,
            "cluster_events",
            lambda *_a: ClusterResult(
                clusters=[stale_cluster, low_cluster, fed_cluster],
                new_clusters=[stale_cluster, low_cluster, fed_cluster],
            ),
        )

        called_keys: list[str] = []

        class _TrackingAI:
            async def edit_cluster(
                self, cl: EventCluster, _ev: Any
            ) -> AIInvocationResult:
                called_keys.append(cl.cluster_key)
                return AIInvocationResult(
                    output=AIEditorOutput(
                        headline_en="Fed Holds Rates Steady",
                        headline_vi="Fed giữ nguyên lãi suất",
                        summary_vi="FOMC giữ nguyên lãi suất ở mức 4.25%-4.50%.",
                        topic=Topic.MONETARY_POLICY,
                        verification_status=VerificationStatus.VERIFIED,
                        claims=[
                            Claim(
                                text="Fed holds rates.",
                                evidence_ids=["ev-1"],
                                kind=ClaimKind.FACT,
                            )
                        ],
                        importance_components=ImportanceComponents(
                            economic_impact=26, timeliness=18, audience_relevance=9, novelty=8
                        ),
                        post_en="Fed holds rates steady.",
                        post_vi="Fed giữ nguyên lãi suất.",
                        card_headline="Fed Holds Rates",
                    )
                )

        cfg = load_config(
            CONFIG_DIR, env={"DRY_RUN": "true", "MAX_AI_CALLS_PER_RUN": "1"}
        )
        repo = LocalDryRunRepository(output_dir=tmp_path)
        res = await hourly_mod.run_hourly_job(
            cfg, repo, dry_run=True, with_ai=True, ai_client=_TrackingAI(), now=now
        )
        assert res.run.ai_calls_used == 1
        assert called_keys == ["fed-priority"]

    def test_cli_check_config_and_retention(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = cli_main(
            [
                "check-config",
                "--config-dir",
                str(CONFIG_DIR),
                "--dry-run",
            ]
        )
        assert code == 0
        out = json.loads(capsys.readouterr().out)
        assert out["effective_dry_run"] is True
        assert out["settings"]["brand_name"] == "Economic Wire AI"

        ret_code = cli_main(
            [
                "retention",
                "--config-dir",
                str(CONFIG_DIR),
                "--output-dir",
                str(tmp_path),
                "--dry-run",
            ]
        )
        assert ret_code == 0
        ret_out = json.loads(capsys.readouterr().out)
        assert ret_out["dry_run"] is True
