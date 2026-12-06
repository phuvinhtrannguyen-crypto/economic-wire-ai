"""Unit tests for Stage 0 configuration loading, secret redaction, and domain models."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from economic_wire.config import (
    ConfigError,
    load_config,
    parse_bool_strict,
    validate_production_secrets,
)
from economic_wire.models import (
    AIEditorOutput,
    AuditStatus,
    CardRenderRequest,
    CardRenderResult,
    CardTemplate,
    Claim,
    ClaimKind,
    ContentAccess,
    DailyRecapRecord,
    DraftRecord,
    DraftStatus,
    EventCluster,
    EvidenceItem,
    FigureKind,
    ImportanceComponents,
    KeyFigure,
    NormalizedArticle,
    NotificationKind,
    NotificationStatus,
    OutboxNotification,
    PostLanguage,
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

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"


class TestParseBoolStrict:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (True, True),
            (False, False),
            ("true", True),
            ("TRUE", True),
            (" 1 ", True),
            ("yes", True),
            ("on", True),
            ("false", False),
            ("FALSE", False),
            (" 0 ", False),
            ("no", False),
            ("off", False),
        ],
    )
    def test_valid_booleans(self, raw: object, expected: bool) -> None:
        assert parse_bool_strict(raw) is expected

    @pytest.mark.parametrize(
        "raw",
        ["", " ", "maybe", "2", "-1", "tru", None, 1, 0, []],
    )
    def test_invalid_booleans_raise_value_error(self, raw: object) -> None:
        with pytest.raises(ValueError):
            parse_bool_strict(raw)


class TestLoadConfigAndSecrets:
    def test_load_default_yaml_configs(self) -> None:
        cfg = load_config(CONFIG_DIR, env={})
        assert cfg.settings.brand_name == "Economic Wire AI"
        assert cfg.timezone == "Asia/Ho_Chi_Minh"
        assert cfg.settings.cron_schedule == "7 * * * *"
        assert cfg.settings.lookback_hours == 48
        assert cfg.default_post_language == PostLanguage.EN
        assert cfg.dry_run is True
        assert cfg.telegram_enabled is False
        assert cfg.settings.max_notifications_per_run == 5
        assert cfg.settings.max_notifications_per_day == 10
        assert cfg.settings.max_ai_calls_per_run == 15
        assert cfg.settings.max_ai_calls_per_day == 120
        assert cfg.settings.max_input_chars == 6000
        assert cfg.settings.max_articles_per_source == 25
        assert cfg.settings.http.timeout_seconds == 15
        assert cfg.settings.http.max_response_bytes == 2_097_152

        assert cfg.scoring.weights.economic_impact == 30
        assert cfg.scoring.weights.reliability_evidence == 30
        assert cfg.scoring.weights.timeliness == 20
        assert cfg.scoring.weights.audience_relevance == 10
        assert cfg.scoring.weights.novelty == 10
        assert cfg.scoring.thresholds.breaking_min == 90
        assert cfg.scoring.thresholds.telegram_min == 70
        assert cfg.scoring.thresholds.dashboard_min == 50
        assert RiskFlag.PROMPT_INJECTION_DETECTED in cfg.scoring.blocking_risk_flags

        assert len(cfg.sources) >= 22
        assert any(s.enabled for s in cfg.sources)
        assert all((not s.enabled) or (s.audit_status == AuditStatus.PASSED) for s in cfg.sources)
        assert all(s.audit_status in {AuditStatus.PASSED, AuditStatus.FAILED} for s in cfg.sources)

    def test_env_overrides_and_strict_bool_rejection(self) -> None:
        cfg = load_config(
            CONFIG_DIR,
            env={
                "DRY_RUN": "false",
                "TELEGRAM_ENABLED": "true",
                "MAX_AI_CALLS_PER_RUN": "8",
                "DEFAULT_POST_LANGUAGE": "bilingual",
            },
        )
        assert cfg.dry_run is False
        assert cfg.telegram_enabled is True
        assert cfg.settings.max_ai_calls_per_run == 8
        assert cfg.default_post_language == PostLanguage.BILINGUAL

        with pytest.raises(ValueError):
            load_config(CONFIG_DIR, env={"DRY_RUN": "not_a_bool"})

    def test_secrets_are_redacted_across_all_serializations(self) -> None:
        secrets = {
            "SUPABASE_URL": "https://abcxyz.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "sb-secret-role-key-value-998877",
            "GEMINI_API_KEY": "AIzaSySecretTestKey123456789",
            "GEMINI_MODEL": "gemini-2.5-flash",
            "TELEGRAM_BOT_TOKEN": "123456:ABC-DEF-telegram-secret",
            "TELEGRAM_CHAT_ID": "-1009988776655",
        }
        cfg = load_config(CONFIG_DIR, env=secrets)

        serialized_views = [
            repr(cfg),
            str(cfg),
            cfg.model_dump_json(),
            str(cfg.model_dump()),
            json.dumps(cfg.redacted_dict()),
        ]
        for secret_key in ("SUPABASE_SERVICE_ROLE_KEY", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN"):
            secret_val = secrets[secret_key]
            for view in serialized_views:
                assert secret_val not in view

        assert secrets["TELEGRAM_CHAT_ID"] not in repr(cfg)
        assert secrets["TELEGRAM_CHAT_ID"] not in json.dumps(cfg.redacted_dict())

    def test_validate_production_secrets(self) -> None:
        empty_cfg = load_config(CONFIG_DIR, env={})
        with pytest.raises(ConfigError) as exc_info:
            validate_production_secrets(empty_cfg)
        assert "SUPABASE_URL" in str(exc_info.value)
        assert "GEMINI_API_KEY" in str(exc_info.value)

        placeholder_cfg = load_config(
            CONFIG_DIR,
            env={
                "SUPABASE_URL": "https://your-project-ref.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "your-supabase-service-role-key-placeholder",
                "GEMINI_API_KEY": "your-gemini-api-key-placeholder",
                "GEMINI_MODEL": "gemini-2.5-flash",
            },
        )
        with pytest.raises(ConfigError):
            validate_production_secrets(placeholder_cfg)

        valid_no_tg = load_config(
            CONFIG_DIR,
            env={
                "SUPABASE_URL": "https://liveproject.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.valid",
                "GEMINI_API_KEY": "AIzaRealLookingKeyForValidationTest",
                "GEMINI_MODEL": "gemini-2.5-flash",
                "TELEGRAM_ENABLED": "false",
            },
        )
        validate_production_secrets(valid_no_tg)

        tg_missing = load_config(
            CONFIG_DIR,
            env={
                "SUPABASE_URL": "https://liveproject.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.valid",
                "GEMINI_API_KEY": "AIzaRealLookingKeyForValidationTest",
                "GEMINI_MODEL": "gemini-2.5-flash",
                "TELEGRAM_ENABLED": "true",
            },
        )
        with pytest.raises(ConfigError) as tg_exc:
            validate_production_secrets(tg_missing)
        assert "TELEGRAM_BOT_TOKEN" in str(tg_exc.value)
        assert "TELEGRAM_CHAT_ID" in str(tg_exc.value)


class TestDomainModels:
    def test_source_and_article_url_and_utc_validation(self) -> None:
        src = SourceConfig(
            id="fed_test",
            name="Fed Test",
            type=SourceType.RSS,
            url="https://www.federalreserve.gov/feeds/press_all.xml",
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
            content_access=ContentAccess.PERMITTED_EXCERPT,
        )
        assert src.enabled is False

        with pytest.raises(ValidationError):
            RawArticle(
                source_id="fed_test",
                source_type=SourceType.RSS,
                trust_tier=TrustTier.OFFICIAL_PRIMARY,
                url="javascript:alert(1)",
                title="Bad URL",
            )

        vn_offset = timezone(timedelta(hours=7))
        raw = RawArticle(
            source_id="fed_test",
            source_type=SourceType.RSS,
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
            url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20260101a.htm",
            title="FOMC holds rate steady",
            published_at=datetime(2026, 1, 1, 20, 0, tzinfo=vn_offset),
        )
        assert raw.published_at is not None
        assert raw.published_at.tzinfo == UTC
        assert raw.published_at.hour == 13

    def test_pipeline_ai_draft_outbox_and_recap_models(self) -> None:
        art_id = uuid4()
        ev_id = uuid4()
        draft_id = uuid4()

        norm = NormalizedArticle(
            id=art_id,
            source_id="fed_press",
            source_type=SourceType.RSS,
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
            raw_url="https://www.federalreserve.gov/press/1.htm?utm_source=x",
            canonical_url="https://www.federalreserve.gov/press/1.htm",
            title="Fed keeps rates unchanged",
            normalized_title="fed keeps rates unchanged",
            content_hash="abc123",
            title_hash="def456",
            independent_group_key="federal_reserve",
            topics=[Topic.MONETARY_POLICY],
        )

        evidence = EvidenceItem(
            evidence_id="ev_1",
            article_id=art_id,
            source_id="fed_press",
            source_type=SourceType.RSS,
            trust_tier=TrustTier.OFFICIAL_PRIMARY,
            independent_group_key="federal_reserve",
            url=norm.canonical_url,
            title=norm.title,
            excerpt="Target range kept at 4.25%-4.50%.",
            is_official_primary=True,
        )

        ai_out = AIEditorOutput(
            headline_en="Fed Holds Rates at 4.25%-4.50%",
            headline_vi="Fed giu nguyen lai suat o muc 4,25%-4,50%",
            summary_vi="Fed giu nguyen lai suat dieu hanh.",
            topic=Topic.MONETARY_POLICY,
            verification_status=VerificationStatus.VERIFIED,
            claims=[
                Claim(
                    text="Target range held at 4.25%-4.50%",
                    evidence_ids=["ev_1"],
                    kind=ClaimKind.FACT,
                )
            ],
            key_figures=[
                KeyFigure(
                    label="Fed Funds Target",
                    value="4.25%-4.50%",
                    unit="%",
                    period="Jan 2026",
                    figure_kind=FigureKind.ACTUAL,
                    evidence_ids=["ev_1"],
                )
            ],
            importance_components=ImportanceComponents(
                economic_impact=28,
                timeliness=18,
                audience_relevance=9,
                novelty=9,
            ),
            post_en="Fed keeps target range at 4.25%-4.50%.",
        )
        assert ai_out.verification_status == VerificationStatus.VERIFIED

        cluster = EventCluster(
            id=ev_id,
            cluster_key="fed-jan-2026",
            canonical_title=norm.title,
            topic=Topic.MONETARY_POLICY,
            articles=[norm],
            independent_group_keys=["federal_reserve"],
            has_official_primary=True,
            verification_status=VerificationStatus.VERIFIED,
        )
        assert cluster.revision == 1

        with pytest.raises(ValidationError):
            ScoreBreakdown(
                economic_impact=28,
                reliability_evidence=28,
                timeliness=18,
                audience_relevance=9,
                novelty=9,
                total_score=50,
            )

        score = ScoreBreakdown(
            economic_impact=28,
            reliability_evidence=28,
            timeliness=18,
            audience_relevance=9,
            novelty=9,
            total_score=92,
            tier="breaking",
            eligible_breaking=True,
            eligible_telegram=True,
            eligible_dashboard=True,
        )

        draft = DraftRecord(
            id=draft_id,
            event_id=ev_id,
            idempotency_key="fed-jan-2026:v1",
            status=DraftStatus.READY,
            verification_status=VerificationStatus.VERIFIED,
            topic=Topic.MONETARY_POLICY,
            headline_en=ai_out.headline_en,
            headline_vi=ai_out.headline_vi,
            summary_vi=ai_out.summary_vi,
            post_en=ai_out.post_en,
            card_template=CardTemplate.BREAKING,
            primary_source_url=norm.canonical_url,
            claims=ai_out.claims,
            key_figures=ai_out.key_figures,
            evidence_items=[evidence],
            score=score,
            is_breaking=True,
        )
        roundtrip = DraftRecord.model_validate_json(draft.model_dump_json())
        assert roundtrip.version_lock == 1
        assert roundtrip.score.total_score == 92

        outbox = OutboxNotification(
            draft_id=draft_id,
            kind=NotificationKind.DRAFT_ALERT,
            dedup_key="draft:fed-jan-2026:v1",
            chat_id="-100123",
            message_text="BREAKING: Fed holds rates",
            status=NotificationStatus.PENDING,
        )
        assert outbox.attempts == 0

        run = RunSummary(status=RunStatus.SUCCEEDED, articles_fetched=10, drafts_created=1)
        assert run.dry_run is True

        recap = DailyRecapRecord(
            recap_date=date(2026, 1, 1),
            headline_en="Daily Macro Recap",
            headline_vi="Tong hop vi mo ngay",
            summary_vi="Tom tat cuoi ngay.",
            top_draft_ids=[draft_id],
        )
        assert recap.sent_to_telegram is False

        render_req = CardRenderRequest(
            draft_id=draft_id,
            template=CardTemplate.MACRO_DATA,
            headline=ai_out.headline_en,
        )
        render_res = CardRenderResult(
            draft_id=render_req.draft_id,
            template=render_req.template,
            storage_path=f"{draft_id}/1.png",
            alt_text="Economic Wire AI card for Fed Holds Rates",
        )
        assert render_res.width == 1200
        assert render_res.height == 675


class TestSqlMigrationsPresent:
    def test_migrations_define_required_tables_rls_and_storage(self) -> None:
        schema_sql = (MIGRATIONS_DIR / "001_initial_schema.sql").read_text(encoding="utf-8")
        rls_sql = (MIGRATIONS_DIR / "002_rls_and_storage.sql").read_text(encoding="utf-8")

        required_tables = [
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
        for table in required_tables:
            assert f"create table if not exists public.{table}" in schema_sql
            assert f"alter table public.{table} enable row level security;" in rls_sql

        assert "version_lock integer not null default 1" in schema_sql
        assert "delivery_unknown" in schema_sql
        assert "public.is_admin()" in rls_sql
        assert "'news-cards'" in rls_sql
