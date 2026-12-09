"""Persistence repository protocol, in-memory/local dry-run store, and Supabase backend."""

from __future__ import annotations

import json
import threading
import time as time_mod
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Protocol, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field, SecretStr
from supabase import Client, create_client

from economic_wire.config import RetentionConfig
from economic_wire.models import (
    AIEditorOutput,
    AuditStatus,
    CardTemplate,
    Claim,
    ContentAccess,
    DailyRecapRecord,
    DraftRecord,
    DraftStatus,
    EventCluster,
    EvidenceItem,
    KeyFigure,
    NormalizedArticle,
    NotificationKind,
    NotificationStatus,
    OutboxNotification,
    RateLimitConfig,
    RiskFlag,
    RunStatus,
    RunSummary,
    ScoreBreakdown,
    SourceConfig,
    SourceType,
    SuggestedImage,
    Topic,
    TrustTier,
    VerificationStatus,
    ensure_utc_datetime,
    utc_now,
)

NEWS_CARDS_BUCKET = "news-cards"
PROTECTED_DRAFT_STATUSES = frozenset({DraftStatus.APPROVED, DraftStatus.PUBLISHED_MANUAL})


class KnownArticleKeys(BaseModel):
    """Deduplication lookup keys across recent articles."""

    canonical_urls: set[str] = Field(default_factory=set)
    source_guids: set[str] = Field(default_factory=set)
    source_guid_pairs: set[tuple[str, str]] = Field(default_factory=set)
    content_hashes: set[str] = Field(default_factory=set)
    title_hashes: set[str] = Field(default_factory=set)
    recent_articles: list[NormalizedArticle] = Field(default_factory=list)


class RetentionReport(BaseModel):
    """Summary of retention scan and cleanup actions."""

    dry_run: bool = True
    protected_drafts: int = 0
    protected_articles: int = 0
    protected_images: int = 0
    drafts_eligible: int = 0
    drafts_deleted: int = 0
    articles_eligible: int = 0
    articles_deleted: int = 0
    excerpts_eligible: int = 0
    excerpts_scrubbed: int = 0
    logs_eligible: int = 0
    logs_deleted: int = 0
    ai_cache_eligible: int = 0
    ai_cache_deleted: int = 0
    images_eligible: int = 0
    images_deleted: int = 0


class RepositoryProtocol(Protocol):
    """Consistent storage contract implemented by LocalDryRunRepository and SupabaseRepository."""

    def sync_sources(self, sources: list[SourceConfig]) -> None: ...

    def load_source_states(self) -> dict[str, dict[str, Any]]: ...

    def upsert_source_health(self, health_items: list[Any]) -> None: ...

    def get_known_article_keys(
        self, lookback_hours: int = 48, *, now: datetime | None = None
    ) -> KnownArticleKeys: ...

    def upsert_articles(self, articles: list[NormalizedArticle]) -> list[NormalizedArticle]: ...

    def load_recent_clusters(
        self, lookback_hours: int = 48, *, now: datetime | None = None
    ) -> list[EventCluster]: ...

    def upsert_cluster(self, cluster: EventCluster) -> EventCluster: ...

    def get_ai_cache(
        self, evidence_hash: str, model: str, prompt_version: str
    ) -> AIEditorOutput | None: ...

    def save_ai_cache(
        self,
        evidence_hash: str,
        model: str,
        prompt_version: str,
        output: AIEditorOutput,
        token_usage: dict[str, Any] | None = None,
        ttl_days: int = 30,
    ) -> None: ...

    def get_draft_by_idempotency_key(self, idempotency_key: str) -> DraftRecord | None: ...

    def upsert_draft_idempotent(self, draft: DraftRecord) -> DraftRecord: ...

    def list_verified_drafts_for_local_date(
        self, target_date: date, timezone_name: str = "Asia/Ho_Chi_Minh"
    ) -> list[DraftRecord]: ...

    def upload_card_png(self, storage_path: str, png_bytes: bytes) -> str: ...

    def download_card_png(self, storage_path: str) -> bytes | None: ...

    def create_signed_card_url(
        self, storage_path: str, expires_in_seconds: int = 3600
    ) -> str | None: ...

    def enqueue_outbox(self, notification: OutboxNotification) -> OutboxNotification: ...

    def claim_outbox(
        self,
        limit: int = 5,
        lease_token: str | None = None,
        lease_seconds: int = 120,
    ) -> list[OutboxNotification]: ...

    def mark_outbox_sent(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        telegram_message_ids: list[int],
    ) -> None: ...

    def mark_outbox_retry(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        next_retry_at: datetime,
        error: str,
        permanent: bool = False,
    ) -> None: ...

    def mark_outbox_delivery_unknown(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        error: str,
    ) -> None: ...

    def count_notifications_sent_today(self, timezone_name: str = "Asia/Ho_Chi_Minh") -> int: ...

    def count_ai_calls_today(self, timezone_name: str = "Asia/Ho_Chi_Minh") -> int: ...

    def start_run(self, run: RunSummary) -> RunSummary: ...

    def finish_run(self, run: RunSummary) -> RunSummary: ...

    def load_app_settings(self) -> dict[str, Any]: ...

    def set_app_setting(self, key: str, value: Any, description: str = "") -> None: ...

    def get_daily_recap(
        self, recap_date: date, timezone_name: str = "Asia/Ho_Chi_Minh"
    ) -> DailyRecapRecord | None: ...

    def save_daily_recap(self, recap: DailyRecapRecord) -> DailyRecapRecord: ...

    def run_retention_cleanup(
        self,
        *,
        retention: RetentionConfig | None = None,
        dry_run: bool = True,
        now: datetime | None = None,
    ) -> RetentionReport: ...


def _local_day_bounds_utc(
    target_date: date, timezone_name: str
) -> tuple[datetime, datetime]:
    tz = ZoneInfo(timezone_name)
    start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def _today_start_utc(timezone_name: str, now: datetime | None = None) -> datetime:
    tz = ZoneInfo(timezone_name)
    ref = (now or utc_now()).astimezone(tz)
    start_utc, _ = _local_day_bounds_utc(ref.date(), timezone_name)
    return start_utc


def _iso_or_none(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    utc_dt = ensure_utc_datetime(dt)
    return utc_dt.isoformat() if utc_dt is not None else None


def _read_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _source_to_row(src: SourceConfig) -> dict[str, Any]:
    return {
        "id": src.id,
        "name": src.name,
        "source_type": src.type.value,
        "url": src.url,
        "language": src.language,
        "region": src.region,
        "topics": [t.value for t in src.topics],
        "trust_tier": src.trust_tier.value,
        "enabled": src.enabled,
        "audit_status": src.audit_status.value,
        "max_items_per_run": src.max_items_per_run,
        "rate_limit": src.rate_limit.model_dump(mode="json"),
        "content_access": src.content_access.value,
        "attribution": src.attribution,
        "notes": src.notes,
        "etag": src.etag,
        "last_modified": src.last_modified,
    }


def _article_to_row(article: NormalizedArticle) -> dict[str, Any]:
    return {
        "id": str(article.id),
        "source_id": article.source_id,
        "source_guid": article.source_guid,
        "raw_url": article.raw_url,
        "canonical_url": article.canonical_url,
        "title": article.title,
        "normalized_title": article.normalized_title,
        "summary_excerpt": article.summary_excerpt,
        "content_excerpt": article.content_excerpt,
        "content_hash": article.content_hash,
        "title_hash": article.title_hash,
        "language": article.language,
        "region": article.region,
        "topics": [t.value for t in article.topics],
        "entities": list(article.entities),
        "reporting_period": article.reporting_period,
        "origin_publisher": article.origin_publisher,
        "independent_group_key": article.independent_group_key,
        "is_discovery_only": article.is_discovery_only,
        "has_reliable_timestamp": article.has_reliable_timestamp,
        "prompt_injection_flagged": article.prompt_injection_flagged,
        "published_at": _iso_or_none(article.published_at),
        "updated_source_at": _iso_or_none(article.updated_at),
        "fetched_at": _iso_or_none(article.fetched_at),
        "event_at": _iso_or_none(article.event_at),
    }


def _row_to_article(
    row: Mapping[str, Any],
    *,
    source_lookup: Mapping[str, Mapping[str, Any]] | None = None,
) -> NormalizedArticle:
    src_id = str(row["source_id"])
    src_meta = source_lookup.get(src_id, {}) if source_lookup else {}
    return NormalizedArticle(
        id=UUID(str(row["id"])),
        source_id=src_id,
        source_name=str(row.get("source_name") or src_meta.get("name") or ""),
        source_type=SourceType(
            str(row.get("source_type") or src_meta.get("source_type") or SourceType.RSS.value)
        ),
        trust_tier=TrustTier(
            str(
                row.get("trust_tier")
                or src_meta.get("trust_tier")
                or TrustTier.REPUTABLE_MEDIA.value
            )
        ),
        content_access=ContentAccess(
            str(
                row.get("content_access")
                or src_meta.get("content_access")
                or ContentAccess.METADATA_ONLY.value
            )
        ),
        source_guid=row.get("source_guid"),
        raw_url=str(row["raw_url"]),
        canonical_url=str(row["canonical_url"]),
        title=str(row["title"]),
        normalized_title=str(row["normalized_title"]),
        summary_excerpt=str(row.get("summary_excerpt") or ""),
        content_excerpt=str(row.get("content_excerpt") or ""),
        content_hash=str(row["content_hash"]),
        title_hash=str(row["title_hash"]),
        language=str(row.get("language") or "en"),
        region=str(row.get("region") or "GLOBAL"),
        topics=[Topic(t) for t in (row.get("topics") or [])],
        entities=list(row.get("entities") or []),
        reporting_period=row.get("reporting_period"),
        origin_publisher=row.get("origin_publisher"),
        independent_group_key=str(row["independent_group_key"]),
        is_discovery_only=bool(row.get("is_discovery_only", False)),
        has_reliable_timestamp=bool(row.get("has_reliable_timestamp", True)),
        prompt_injection_flagged=bool(row.get("prompt_injection_flagged", False)),
        published_at=row.get("published_at"),
        updated_at=row.get("updated_source_at"),
        fetched_at=row.get("fetched_at") or utc_now(),
        event_at=row.get("event_at"),
    )


def _cluster_to_row(cluster: EventCluster) -> dict[str, Any]:
    return {
        "id": str(cluster.id),
        "cluster_key": cluster.cluster_key,
        "canonical_title": cluster.canonical_title,
        "topic": cluster.topic.value,
        "region": cluster.region,
        "entities": list(cluster.entities),
        "reporting_period": cluster.reporting_period,
        "event_at": _iso_or_none(cluster.event_at),
        "first_seen_at": _iso_or_none(cluster.first_seen_at),
        "last_updated_at": _iso_or_none(cluster.last_updated_at),
        "independent_group_keys": list(cluster.independent_group_keys),
        "has_official_primary": cluster.has_official_primary,
        "verification_status": cluster.verification_status.value,
        "latest_revision": cluster.revision,
        "what_changed": cluster.what_changed,
    }


def _row_to_cluster(
    row: Mapping[str, Any], articles: list[NormalizedArticle]
) -> EventCluster:
    return EventCluster(
        id=UUID(str(row["id"])),
        cluster_key=str(row["cluster_key"]),
        canonical_title=str(row["canonical_title"]),
        topic=Topic(str(row.get("topic") or Topic.OTHER.value)),
        region=str(row.get("region") or "GLOBAL"),
        entities=list(row.get("entities") or []),
        reporting_period=row.get("reporting_period"),
        event_at=row.get("event_at"),
        first_seen_at=row.get("first_seen_at") or utc_now(),
        last_updated_at=row.get("last_updated_at") or utc_now(),
        articles=articles,
        independent_group_keys=list(row.get("independent_group_keys") or []),
        has_official_primary=bool(row.get("has_official_primary", False)),
        verification_status=VerificationStatus(
            str(row.get("verification_status") or VerificationStatus.UNVERIFIED.value)
        ),
        revision=int(row.get("latest_revision") or 1),
        what_changed=row.get("what_changed"),
    )


def _draft_to_row(draft: DraftRecord) -> dict[str, Any]:
    return {
        "id": str(draft.id),
        "event_id": str(draft.event_id),
        "idempotency_key": draft.idempotency_key,
        "revision": draft.revision,
        "version_lock": draft.version_lock,
        "status": draft.status.value,
        "verification_status": draft.verification_status.value,
        "topic": draft.topic.value,
        "region": draft.region,
        "article_language": draft.article_language,
        "headline_en": draft.headline_en,
        "headline_vi": draft.headline_vi,
        "summary_vi": draft.summary_vi,
        "article_en": draft.article_en,
        "potential_impact_vi": draft.potential_impact_vi,
        "post_en": draft.post_en,
        "post_vi": draft.post_vi,
        "thread_en": list(draft.thread_en),
        "thread_vi": list(draft.thread_vi),
        "card_headline": draft.card_headline,
        "card_metric": draft.card_metric,
        "card_template": draft.card_template.value,
        "card_storage_path": draft.card_storage_path,
        "card_alt_text": draft.card_alt_text,
        "source_image_url": draft.source_image_url,
        "suggested_images": [img.model_dump(mode="json") for img in draft.suggested_images],
        "image_search_queries": list(draft.image_search_queries),
        "reply_source_text": draft.reply_source_text,
        "primary_source_url": draft.primary_source_url,
        "primary_source_name": draft.primary_source_name,
        "claims": [c.model_dump(mode="json") for c in draft.claims],
        "key_figures": [k.model_dump(mode="json") for k in draft.key_figures],
        "evidence_items": [e.model_dump(mode="json") for e in draft.evidence_items],
        "risk_flags": [r.value for r in draft.risk_flags],
        "score_breakdown": draft.score.model_dump(mode="json"),
        "total_score": draft.score.total_score,
        "is_breaking": draft.is_breaking,
        "what_changed": draft.what_changed,
        "published_x_url": draft.published_x_url,
        "event_at": _iso_or_none(draft.event_at),
        "approved_by": str(draft.approved_by) if draft.approved_by else None,
        "approved_at": _iso_or_none(draft.approved_at),
        "published_manual_at": _iso_or_none(draft.published_manual_at),
    }


def _row_to_draft(row: Mapping[str, Any]) -> DraftRecord:
    raw_score = dict(row.get("score_breakdown") or {})
    if "total_score" not in raw_score:
        raw_score["total_score"] = int(row.get("total_score") or 0)
    return DraftRecord(
        id=UUID(str(row["id"])),
        event_id=UUID(str(row["event_id"])),
        idempotency_key=str(row["idempotency_key"]),
        revision=int(row.get("revision") or 1),
        version_lock=int(row.get("version_lock") or 1),
        status=DraftStatus(str(row.get("status") or DraftStatus.NEW.value)),
        verification_status=VerificationStatus(
            str(row.get("verification_status") or VerificationStatus.NEEDS_REVIEW.value)
        ),
        topic=Topic(str(row.get("topic") or Topic.OTHER.value)),
        region=str(row.get("region") or "GLOBAL"),
        article_language=str(row.get("article_language") or "en"),
        headline_en=str(row["headline_en"]),
        headline_vi=str(row["headline_vi"]),
        summary_vi=str(row["summary_vi"]),
        article_en=str(row.get("article_en") or ""),
        potential_impact_vi=str(row.get("potential_impact_vi") or ""),
        post_en=str(row.get("post_en") or ""),
        post_vi=str(row.get("post_vi") or ""),
        thread_en=list(row.get("thread_en") or []),
        thread_vi=list(row.get("thread_vi") or []),
        card_headline=str(row.get("card_headline") or ""),
        card_metric=str(row.get("card_metric") or ""),
        card_template=CardTemplate(
            str(row.get("card_template") or CardTemplate.STANDARD_HEADLINE.value)
        ),
        card_storage_path=row.get("card_storage_path"),
        card_alt_text=str(row.get("card_alt_text") or ""),
        source_image_url=row.get("source_image_url"),
        suggested_images=[
            SuggestedImage.model_validate(img) for img in (row.get("suggested_images") or [])
        ],
        image_search_queries=[str(q) for q in (row.get("image_search_queries") or [])],
        reply_source_text=str(row.get("reply_source_text") or ""),
        primary_source_url=str(row["primary_source_url"]),
        primary_source_name=str(row.get("primary_source_name") or ""),
        claims=[Claim.model_validate(c) for c in (row.get("claims") or [])],
        key_figures=[KeyFigure.model_validate(k) for k in (row.get("key_figures") or [])],
        evidence_items=[EvidenceItem.model_validate(e) for e in (row.get("evidence_items") or [])],
        risk_flags=[RiskFlag(r) for r in (row.get("risk_flags") or [])],
        score=ScoreBreakdown.model_validate(raw_score),
        is_breaking=bool(row.get("is_breaking", False)),
        what_changed=row.get("what_changed"),
        published_x_url=row.get("published_x_url"),
        event_at=row.get("event_at"),
        approved_by=UUID(str(row["approved_by"])) if row.get("approved_by") else None,
        approved_at=row.get("approved_at"),
        published_manual_at=row.get("published_manual_at"),
        created_at=row.get("created_at") or utc_now(),
        updated_at=row.get("updated_at") or utc_now(),
    )


def _outbox_to_row(n: OutboxNotification) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "draft_id": str(n.draft_id) if n.draft_id else None,
        "recap_id": str(n.recap_id) if n.recap_id else None,
        "kind": n.kind.value,
        "dedup_key": n.dedup_key,
        "chat_id": n.chat_id,
        "message_text": n.message_text,
        "photo_storage_path": n.photo_storage_path,
        "dashboard_url": n.dashboard_url,
        "source_url": n.source_url,
        "status": n.status.value,
        "lease_token": n.lease_token,
        "lease_expires_at": _iso_or_none(n.lease_expires_at),
        "attempts": n.attempts,
        "next_retry_at": _iso_or_none(n.next_retry_at),
        "telegram_message_ids": list(n.telegram_message_ids),
        "last_error": n.last_error,
        "sent_at": _iso_or_none(n.sent_at),
    }


def _row_to_outbox(row: Mapping[str, Any]) -> OutboxNotification:
    return OutboxNotification(
        id=UUID(str(row["id"])),
        draft_id=UUID(str(row["draft_id"])) if row.get("draft_id") else None,
        recap_id=UUID(str(row["recap_id"])) if row.get("recap_id") else None,
        kind=NotificationKind(str(row.get("kind") or NotificationKind.DRAFT_ALERT.value)),
        dedup_key=str(row["dedup_key"]),
        chat_id=str(row["chat_id"]),
        message_text=str(row["message_text"]),
        photo_storage_path=row.get("photo_storage_path"),
        dashboard_url=row.get("dashboard_url"),
        source_url=row.get("source_url"),
        status=NotificationStatus(str(row.get("status") or NotificationStatus.PENDING.value)),
        lease_token=row.get("lease_token"),
        lease_expires_at=row.get("lease_expires_at"),
        attempts=int(row.get("attempts") or 0),
        next_retry_at=row.get("next_retry_at"),
        telegram_message_ids=[int(x) for x in (row.get("telegram_message_ids") or [])],
        last_error=row.get("last_error"),
        sent_at=row.get("sent_at"),
        created_at=row.get("created_at") or utc_now(),
        updated_at=row.get("updated_at") or utc_now(),
    )


def _recap_to_row(recap: DailyRecapRecord) -> dict[str, Any]:
    return {
        "id": str(recap.id),
        "recap_date": recap.recap_date.isoformat(),
        "timezone": recap.timezone,
        "headline_en": recap.headline_en,
        "headline_vi": recap.headline_vi,
        "summary_vi": recap.summary_vi,
        "post_en": recap.post_en,
        "post_vi": recap.post_vi,
        "top_draft_ids": [str(uid) for uid in recap.top_draft_ids],
        "card_storage_path": recap.card_storage_path,
        "card_alt_text": recap.card_alt_text,
        "sent_to_telegram": recap.sent_to_telegram,
    }


def _row_to_recap(row: Mapping[str, Any]) -> DailyRecapRecord:
    raw_date = row["recap_date"]
    parsed_date = date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
    return DailyRecapRecord(
        id=UUID(str(row["id"])),
        recap_date=parsed_date,
        timezone=str(row.get("timezone") or "Asia/Ho_Chi_Minh"),
        headline_en=str(row["headline_en"]),
        headline_vi=str(row["headline_vi"]),
        summary_vi=str(row["summary_vi"]),
        post_en=str(row.get("post_en") or ""),
        post_vi=str(row.get("post_vi") or ""),
        top_draft_ids=[UUID(str(uid)) for uid in (row.get("top_draft_ids") or [])],
        card_storage_path=row.get("card_storage_path"),
        card_alt_text=str(row.get("card_alt_text") or ""),
        sent_to_telegram=bool(row.get("sent_to_telegram", False)),
        created_at=row.get("created_at") or utc_now(),
        updated_at=row.get("updated_at") or utc_now(),
    )


def _run_to_row(run: RunSummary) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "job_name": run.job_name,
        "dry_run": run.dry_run,
        "status": run.status.value,
        "started_at": _iso_or_none(run.started_at),
        "finished_at": _iso_or_none(run.finished_at),
        "sources_checked": run.sources_checked,
        "sources_failed": run.sources_failed,
        "articles_fetched": run.articles_fetched,
        "articles_new": run.articles_new,
        "events_clustered": run.events_clustered,
        "ai_calls_used": run.ai_calls_used,
        "ai_cache_hits": run.ai_cache_hits,
        "drafts_created": run.drafts_created,
        "drafts_updated": run.drafts_updated,
        "notifications_queued": run.notifications_queued,
        "notifications_sent": run.notifications_sent,
        "source_errors": dict(run.source_errors),
        "notes": run.notes,
    }


def _row_to_run(row: Mapping[str, Any]) -> RunSummary:
    return RunSummary(
        id=UUID(str(row["id"])),
        job_name=str(row.get("job_name") or "hourly"),
        dry_run=bool(row.get("dry_run", True)),
        status=RunStatus(str(row.get("status") or RunStatus.RUNNING.value)),
        started_at=row.get("started_at") or utc_now(),
        finished_at=row.get("finished_at"),
        sources_checked=int(row.get("sources_checked") or 0),
        sources_failed=int(row.get("sources_failed") or 0),
        articles_fetched=int(row.get("articles_fetched") or 0),
        articles_new=int(row.get("articles_new") or 0),
        events_clustered=int(row.get("events_clustered") or 0),
        ai_calls_used=int(row.get("ai_calls_used") or 0),
        ai_cache_hits=int(row.get("ai_cache_hits") or 0),
        drafts_created=int(row.get("drafts_created") or 0),
        drafts_updated=int(row.get("drafts_updated") or 0),
        notifications_queued=int(row.get("notifications_queued") or 0),
        notifications_sent=int(row.get("notifications_sent") or 0),
        source_errors=dict(row.get("source_errors") or {}),
        notes=str(row.get("notes") or ""),
    )


class LocalDryRunRepository:
    """In-memory and local-disk repository for dry-run execution and unit tests."""

    def __init__(
        self,
        output_dir: Path | str | None = None,
        *,
        app_settings: dict[str, Any] | None = None,
        write_files: bool = True,
    ) -> None:
        self.output_dir = Path(output_dir) if output_dir is not None else Path("dry_run_output")
        self.write_files = write_files
        self._lock = threading.RLock()
        self.sources: dict[str, dict[str, Any]] = {}
        self.articles: dict[UUID, NormalizedArticle] = {}
        self.clusters: dict[UUID, EventCluster] = {}
        self.ai_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.drafts: dict[UUID, DraftRecord] = {}
        self.cards: dict[str, bytes] = {}
        self.card_created_at: dict[str, datetime] = {}
        self.outbox: dict[UUID, OutboxNotification] = {}
        self.runs: dict[UUID, RunSummary] = {}
        self.app_settings: dict[str, Any] = dict(app_settings or {})
        self.daily_recaps: dict[tuple[date, str], DailyRecapRecord] = {}
        self.audit_logs: list[dict[str, Any]] = []

    def sync_sources(self, sources: list[SourceConfig]) -> None:
        with self._lock:
            for src in sources:
                if src.id not in self.sources:
                    row = _source_to_row(src)
                    row.update(
                        {
                            "last_fetched_at": None,
                            "last_success_at": None,
                            "last_error": None,
                            "consecutive_failures": 0,
                        }
                    )
                    self.sources[src.id] = row

    def load_source_states(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self.sources.items()}

    def upsert_source_health(self, health_items: list[Any]) -> None:
        with self._lock:
            for item in health_items:
                src_id = str(_read_attr_or_key(item, "source_id"))
                row = self.sources.setdefault(
                    src_id,
                    {
                        "id": src_id,
                        "name": src_id,
                        "source_type": SourceType.RSS.value,
                        "url": "https://example.invalid",
                        "enabled": False,
                        "audit_status": AuditStatus.PENDING.value,
                        "rate_limit": RateLimitConfig().model_dump(mode="json"),
                        "consecutive_failures": 0,
                    },
                )
                fetched_at = _read_attr_or_key(item, "fetched_at") or utc_now()
                error = _read_attr_or_key(item, "error")
                success = _read_attr_or_key(item, "success")
                if success is None:
                    success = error is None
                etag = _read_attr_or_key(item, "etag")
                last_modified = _read_attr_or_key(item, "last_modified")

                if etag is not None:
                    row["etag"] = etag
                if last_modified is not None:
                    row["last_modified"] = last_modified
                row["last_fetched_at"] = _iso_or_none(fetched_at)
                if success:
                    row["last_success_at"] = _iso_or_none(fetched_at)
                    row["last_error"] = None
                    row["consecutive_failures"] = 0
                else:
                    row["last_error"] = str(error or "crawl_failed")[:500]
                    row["consecutive_failures"] = int(row.get("consecutive_failures") or 0) + 1

    def get_known_article_keys(
        self, lookback_hours: int = 48, *, now: datetime | None = None
    ) -> KnownArticleKeys:
        with self._lock:
            cutoff = (now or utc_now()) - timedelta(hours=lookback_hours)
            keys = KnownArticleKeys()
            for art in self.articles.values():
                if art.fetched_at >= cutoff:
                    keys.canonical_urls.add(art.canonical_url)
                    if art.source_guid:
                        keys.source_guids.add(f"{art.source_id}:{art.source_guid}")
                        keys.source_guid_pairs.add((art.source_id, art.source_guid))
                    keys.content_hashes.add(art.content_hash)
                    keys.title_hashes.add(art.title_hash)
                    keys.recent_articles.append(art.model_copy(deep=True))
            return keys

    def upsert_articles(self, articles: list[NormalizedArticle]) -> list[NormalizedArticle]:
        with self._lock:
            saved: list[NormalizedArticle] = []
            by_url = {a.canonical_url: a.id for a in self.articles.values()}
            by_guid = {
                (a.source_id, a.source_guid): a.id
                for a in self.articles.values()
                if a.source_guid is not None
            }
            for art in articles:
                existing_id = by_url.get(art.canonical_url)
                if existing_id is None and art.source_guid is not None:
                    existing_id = by_guid.get((art.source_id, art.source_guid))
                stored = art.model_copy(update={"id": existing_id or art.id}, deep=True)
                self.articles[stored.id] = stored
                by_url[stored.canonical_url] = stored.id
                if stored.source_guid is not None:
                    by_guid[(stored.source_id, stored.source_guid)] = stored.id
                saved.append(stored.model_copy(deep=True))
            return saved

    def load_recent_clusters(
        self, lookback_hours: int = 48, *, now: datetime | None = None
    ) -> list[EventCluster]:
        with self._lock:
            cutoff = (now or utc_now()) - timedelta(hours=lookback_hours)
            return [
                c.model_copy(deep=True)
                for c in self.clusters.values()
                if c.last_updated_at >= cutoff
            ]

    def upsert_cluster(self, cluster: EventCluster) -> EventCluster:
        with self._lock:
            existing_id = next(
                (c.id for c in self.clusters.values() if c.cluster_key == cluster.cluster_key),
                None,
            )
            stored = cluster.model_copy(update={"id": existing_id or cluster.id}, deep=True)
            self.clusters[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_ai_cache(
        self, evidence_hash: str, model: str, prompt_version: str
    ) -> AIEditorOutput | None:
        with self._lock:
            entry = self.ai_cache.get((evidence_hash, model, prompt_version))
            if entry is None:
                return None
            expires_at: datetime | None = entry.get("expires_at")
            if expires_at is not None and expires_at <= utc_now():
                return None
            return AIEditorOutput.model_validate(entry["response_json"])

    def save_ai_cache(
        self,
        evidence_hash: str,
        model: str,
        prompt_version: str,
        output: AIEditorOutput,
        token_usage: dict[str, Any] | None = None,
        ttl_days: int = 30,
    ) -> None:
        with self._lock:
            self.ai_cache[(evidence_hash, model, prompt_version)] = {
                "response_json": output.model_dump(mode="json"),
                "token_usage": dict(token_usage or {}),
                "created_at": utc_now(),
                "expires_at": utc_now() + timedelta(days=ttl_days),
            }

    def get_draft_by_idempotency_key(self, idempotency_key: str) -> DraftRecord | None:
        with self._lock:
            for d in self.drafts.values():
                if d.idempotency_key == idempotency_key:
                    return d.model_copy(deep=True)
            return None

    def upsert_draft_idempotent(self, draft: DraftRecord) -> DraftRecord:
        with self._lock:
            existing = next(
                (d for d in self.drafts.values() if d.idempotency_key == draft.idempotency_key),
                None,
            )
            if existing is not None:
                if existing.status in PROTECTED_DRAFT_STATUSES or existing.status in {
                    DraftStatus.REJECTED,
                    DraftStatus.ARCHIVED,
                }:
                    return existing.model_copy(deep=True)
                updated = draft.model_copy(
                    update={
                        "id": existing.id,
                        "version_lock": existing.version_lock + 1,
                        "created_at": existing.created_at,
                        "updated_at": utc_now(),
                    },
                    deep=True,
                )
                self.drafts[existing.id] = updated
                return updated.model_copy(deep=True)

            stored = draft.model_copy(deep=True)
            self.drafts[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_verified_drafts_for_local_date(
        self, target_date: date, timezone_name: str = "Asia/Ho_Chi_Minh"
    ) -> list[DraftRecord]:
        start_utc, end_utc = _local_day_bounds_utc(target_date, timezone_name)
        with self._lock:
            matches = [
                d.model_copy(deep=True)
                for d in self.drafts.values()
                if d.verification_status == VerificationStatus.VERIFIED
                and start_utc <= d.created_at < end_utc
            ]
            matches.sort(key=lambda d: (d.score.total_score, d.created_at), reverse=True)
            return matches

    def upload_card_png(self, storage_path: str, png_bytes: bytes) -> str:
        with self._lock:
            self.cards[storage_path] = png_bytes
            self.card_created_at[storage_path] = utc_now()
            if self.write_files:
                target = self.output_dir / "cards" / storage_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(png_bytes)
            return storage_path

    def download_card_png(self, storage_path: str) -> bytes | None:
        with self._lock:
            if storage_path in self.cards:
                return self.cards[storage_path]
            if self.write_files:
                target = self.output_dir / "cards" / storage_path
                if target.is_file():
                    return target.read_bytes()
            return None

    def create_signed_card_url(
        self, storage_path: str, expires_in_seconds: int = 3600
    ) -> str | None:
        _ = expires_in_seconds
        with self._lock:
            if storage_path not in self.cards:
                return None
            if self.write_files:
                target = (self.output_dir / "cards" / storage_path).resolve()
                return target.as_uri()
            return f"memory://{NEWS_CARDS_BUCKET}/{storage_path}"

    def enqueue_outbox(self, notification: OutboxNotification) -> OutboxNotification:
        with self._lock:
            existing = next(
                (n for n in self.outbox.values() if n.dedup_key == notification.dedup_key),
                None,
            )
            if existing is not None:
                return existing.model_copy(deep=True)
            stored = notification.model_copy(deep=True)
            self.outbox[stored.id] = stored
            return stored.model_copy(deep=True)

    def claim_outbox(
        self,
        limit: int = 5,
        lease_token: str | None = None,
        lease_seconds: int = 120,
    ) -> list[OutboxNotification]:
        if limit <= 0:
            return []
        now = utc_now()
        token = lease_token or str(uuid4())
        expires = now + timedelta(seconds=max(lease_seconds, 10))
        with self._lock:
            ordered = sorted(self.outbox.values(), key=lambda n: n.created_at)
            claimed: list[OutboxNotification] = []
            for n in ordered:
                if len(claimed) >= limit:
                    break
                retry_ready = n.status in {
                    NotificationStatus.PENDING,
                    NotificationStatus.FAILED,
                } and (n.next_retry_at is None or n.next_retry_at <= now)
                expired_lease = (
                    n.status == NotificationStatus.LEASED
                    and n.lease_expires_at is not None
                    and n.lease_expires_at <= now
                )
                if retry_ready or expired_lease:
                    n.status = NotificationStatus.LEASED
                    n.lease_token = token
                    n.lease_expires_at = expires
                    n.attempts += 1
                    n.updated_at = now
                    claimed.append(n.model_copy(deep=True))
            return claimed

    def mark_outbox_sent(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        telegram_message_ids: list[int],
    ) -> None:
        now = utc_now()
        with self._lock:
            n = self.outbox.get(notification_id)
            if n is None or n.lease_token != lease_token:
                return
            n.status = NotificationStatus.SENT
            n.telegram_message_ids = list(telegram_message_ids)
            n.sent_at = now
            n.lease_token = None
            n.lease_expires_at = None
            n.last_error = None
            n.updated_at = now

    def mark_outbox_retry(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        next_retry_at: datetime,
        error: str,
        permanent: bool = False,
    ) -> None:
        now = utc_now()
        with self._lock:
            n = self.outbox.get(notification_id)
            if n is None or n.lease_token != lease_token:
                return
            n.status = NotificationStatus.CANCELLED if permanent else NotificationStatus.FAILED
            n.next_retry_at = None if permanent else ensure_utc_datetime(next_retry_at)
            n.last_error = error[:500]
            n.lease_token = None
            n.lease_expires_at = None
            n.updated_at = now

    def mark_outbox_delivery_unknown(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        error: str,
    ) -> None:
        now = utc_now()
        with self._lock:
            n = self.outbox.get(notification_id)
            if n is None or n.lease_token != lease_token:
                return
            n.status = NotificationStatus.DELIVERY_UNKNOWN
            n.last_error = error[:500]
            n.lease_token = None
            n.lease_expires_at = None
            n.updated_at = now

    def count_notifications_sent_today(self, timezone_name: str = "Asia/Ho_Chi_Minh") -> int:
        start_utc = _today_start_utc(timezone_name)
        with self._lock:
            return sum(
                1
                for n in self.outbox.values()
                if n.status == NotificationStatus.SENT
                and n.sent_at is not None
                and n.sent_at >= start_utc
            )

    def count_ai_calls_today(self, timezone_name: str = "Asia/Ho_Chi_Minh") -> int:
        start_utc = _today_start_utc(timezone_name)
        with self._lock:
            return sum(
                r.ai_calls_used for r in self.runs.values() if r.started_at >= start_utc
            )

    def start_run(self, run: RunSummary) -> RunSummary:
        with self._lock:
            stored = run.model_copy(deep=True)
            self.runs[stored.id] = stored
            return stored.model_copy(deep=True)

    def finish_run(self, run: RunSummary) -> RunSummary:
        with self._lock:
            stored = run.model_copy(
                update={"finished_at": run.finished_at or utc_now()}, deep=True
            )
            self.runs[stored.id] = stored
            if self.write_files:
                self._write_dry_run_report(stored)
            return stored.model_copy(deep=True)

    def _write_dry_run_report(self, run: RunSummary) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        runs_dir = self.output_dir / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "run": run.model_dump(mode="json"),
            "drafts": [
                {
                    "id": str(d.id),
                    "status": d.status.value,
                    "verification_status": d.verification_status.value,
                    "topic": d.topic.value,
                    "total_score": d.score.total_score,
                    "is_breaking": d.is_breaking,
                    "headline_en": d.headline_en,
                    "headline_vi": d.headline_vi,
                    "post_en": d.post_en,
                    "post_vi": d.post_vi,
                    "card_storage_path": d.card_storage_path,
                    "primary_source_url": d.primary_source_url,
                }
                for d in self.drafts.values()
            ],
            "outbox_count": len(self.outbox),
            "daily_recaps": [r.model_dump(mode="json") for r in self.daily_recaps.values()],
        }
        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        (runs_dir / f"{run.id}.json").write_text(serialized, encoding="utf-8")
        (self.output_dir / "report_latest.json").write_text(serialized, encoding="utf-8")

    def load_app_settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self.app_settings)

    def set_app_setting(self, key: str, value: Any, description: str = "") -> None:
        _ = description
        with self._lock:
            self.app_settings[key] = value

    def get_daily_recap(
        self, recap_date: date, timezone_name: str = "Asia/Ho_Chi_Minh"
    ) -> DailyRecapRecord | None:
        with self._lock:
            recap = self.daily_recaps.get((recap_date, timezone_name))
            return recap.model_copy(deep=True) if recap is not None else None

    def save_daily_recap(self, recap: DailyRecapRecord) -> DailyRecapRecord:
        with self._lock:
            key = (recap.recap_date, recap.timezone)
            existing = self.daily_recaps.get(key)
            if existing is not None:
                return existing.model_copy(deep=True)
            stored = recap.model_copy(deep=True)
            self.daily_recaps[key] = stored
            return stored.model_copy(deep=True)

    def run_retention_cleanup(
        self,
        *,
        retention: RetentionConfig | None = None,
        dry_run: bool = True,
        now: datetime | None = None,
    ) -> RetentionReport:
        cfg = retention or RetentionConfig()
        ref = now or utc_now()
        drafts_cutoff = ref - timedelta(days=cfg.drafts_evidence_days)
        logs_cutoff = ref - timedelta(days=cfg.logs_days)
        excerpts_cutoff = ref - timedelta(days=cfg.raw_excerpts_days)
        images_cutoff = ref - timedelta(days=cfg.images_days)

        with self._lock:
            protected_draft_ids: set[UUID] = set()
            protected_event_ids: set[UUID] = set()
            protected_article_ids: set[UUID] = set()
            protected_images: set[str] = set()

            for d in self.drafts.values():
                if d.status in PROTECTED_DRAFT_STATUSES:
                    protected_draft_ids.add(d.id)
                    protected_event_ids.add(d.event_id)
                    if d.card_storage_path:
                        protected_images.add(d.card_storage_path)
                    for ev in d.evidence_items:
                        protected_article_ids.add(ev.article_id)

            for cid in protected_event_ids:
                cluster = self.clusters.get(cid)
                if cluster is not None:
                    for art in cluster.articles:
                        protected_article_ids.add(art.id)

            drafts_to_delete = [
                d.id
                for d in self.drafts.values()
                if d.id not in protected_draft_ids and d.created_at < drafts_cutoff
            ]
            articles_to_delete = [
                a.id
                for a in self.articles.values()
                if a.id not in protected_article_ids and a.fetched_at < drafts_cutoff
            ]
            excerpts_to_scrub = [
                a.id
                for a in self.articles.values()
                if a.id not in protected_article_ids
                and a.fetched_at < excerpts_cutoff
                and (a.summary_excerpt or a.content_excerpt)
            ]
            logs_to_delete = [
                r.id
                for r in self.runs.values()
                if r.started_at < logs_cutoff
            ]
            ai_cache_to_delete = [
                k
                for k, v in self.ai_cache.items()
                if (v.get("expires_at") is not None and v["expires_at"] < ref)
                or v["created_at"] < logs_cutoff
            ]
            images_to_delete = [
                path
                for path, created_at in self.card_created_at.items()
                if path not in protected_images and created_at < images_cutoff
            ]

            report = RetentionReport(
                dry_run=dry_run,
                protected_drafts=len(protected_draft_ids),
                protected_articles=len(protected_article_ids),
                protected_images=len(protected_images),
                drafts_eligible=len(drafts_to_delete),
                articles_eligible=len(articles_to_delete),
                excerpts_eligible=len(excerpts_to_scrub),
                logs_eligible=len(logs_to_delete),
                ai_cache_eligible=len(ai_cache_to_delete),
                images_eligible=len(images_to_delete),
            )

            if not dry_run:
                for did in drafts_to_delete:
                    self.drafts.pop(did, None)
                for aid in articles_to_delete:
                    self.articles.pop(aid, None)
                for aid in excerpts_to_scrub:
                    stored_art = self.articles.get(aid)
                    if stored_art is not None:
                        stored_art.summary_excerpt = ""
                        stored_art.content_excerpt = ""
                for rid in logs_to_delete:
                    self.runs.pop(rid, None)
                for ck in ai_cache_to_delete:
                    self.ai_cache.pop(ck, None)
                for img_path in images_to_delete:
                    self.cards.pop(img_path, None)
                    self.card_created_at.pop(img_path, None)
                    disk_file = self.output_dir / "cards" / img_path
                    if self.write_files and disk_file.is_file():
                        disk_file.unlink()

                report.drafts_deleted = len(drafts_to_delete)
                report.articles_deleted = len(articles_to_delete)
                report.excerpts_scrubbed = len(excerpts_to_scrub)
                report.logs_deleted = len(logs_to_delete)
                report.ai_cache_deleted = len(ai_cache_to_delete)
                report.images_deleted = len(images_to_delete)

            return report


class SupabaseRepository:
    """Production repository backed by Supabase PostgreSQL + private Storage (`news-cards`)."""

    def __init__(
        self,
        supabase_url: str = "",
        service_role_key: str | SecretStr = "",
        *,
        client: Client | None = None,
    ) -> None:
        self._supabase_url = supabase_url
        self._raw_key = ""
        if client is not None:
            self._client = client
        else:
            raw_key = (
                service_role_key.get_secret_value()
                if isinstance(service_role_key, SecretStr)
                else service_role_key
            )
            if not supabase_url or not raw_key:
                raise ValueError("Supabase URL and service_role_key are required")
            self._raw_key = raw_key
            self._client = create_client(supabase_url, raw_key)

    def _run_with_reconnect(self, op: Callable[[], Any]) -> Any:
        """Retry once with a fresh Supabase HTTP client if Cloudflare drops idle HTTP/2."""
        for attempt in range(3):
            try:
                return op()
            except httpx.TransportError:
                if attempt >= 2 or not self._supabase_url or not self._raw_key:
                    raise
                time_mod.sleep(0.6 * (attempt + 1))
                self._client = create_client(self._supabase_url, self._raw_key)
        return op()

    def sync_sources(self, sources: list[SourceConfig]) -> None:
        if not sources:
            return
        rows = [_source_to_row(s) for s in sources]
        self._client.table("sources").upsert(
            cast(Any, rows), on_conflict="id", ignore_duplicates=True
        ).execute()

    def load_source_states(self) -> dict[str, dict[str, Any]]:
        resp = self._client.table("sources").select("*").execute()
        rows = cast(list[dict[str, Any]], resp.data or [])
        return {str(r["id"]): r for r in rows}

    def upsert_source_health(self, health_items: list[Any]) -> None:
        if not health_items:
            return
        existing = self.load_source_states()
        for item in health_items:
            src_id = str(_read_attr_or_key(item, "source_id"))
            current = existing.get(src_id, {})
            fetched_at = _read_attr_or_key(item, "fetched_at") or utc_now()
            error = _read_attr_or_key(item, "error")
            success = _read_attr_or_key(item, "success")
            if success is None:
                success = error is None

            patch: dict[str, Any] = {"last_fetched_at": _iso_or_none(fetched_at)}
            etag = _read_attr_or_key(item, "etag")
            last_modified = _read_attr_or_key(item, "last_modified")
            if etag is not None:
                patch["etag"] = etag
            if last_modified is not None:
                patch["last_modified"] = last_modified

            if success:
                patch["last_success_at"] = _iso_or_none(fetched_at)
                patch["last_error"] = None
                patch["consecutive_failures"] = 0
            else:
                patch["last_error"] = str(error or "crawl_failed")[:500]
                patch["consecutive_failures"] = int(current.get("consecutive_failures") or 0) + 1

            self._client.table("sources").update(cast(Any, patch)).eq("id", src_id).execute()

    def get_known_article_keys(
        self, lookback_hours: int = 48, *, now: datetime | None = None
    ) -> KnownArticleKeys:
        cutoff = ((now or utc_now()) - timedelta(hours=lookback_hours)).isoformat()
        sources_map = self.load_source_states()
        resp = (
            self._client.table("articles")
            .select("*")
            .gte("fetched_at", cutoff)
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        keys = KnownArticleKeys()
        for r in rows:
            art = _row_to_article(r, source_lookup=sources_map)
            keys.canonical_urls.add(art.canonical_url)
            if art.source_guid:
                keys.source_guids.add(f"{art.source_id}:{art.source_guid}")
                keys.source_guid_pairs.add((art.source_id, art.source_guid))
            keys.content_hashes.add(art.content_hash)
            keys.title_hashes.add(art.title_hash)
            keys.recent_articles.append(art)
        return keys

    def upsert_articles(self, articles: list[NormalizedArticle]) -> list[NormalizedArticle]:
        if not articles:
            return []
        sources_map = self.load_source_states()

        # Deduplicate in-batch by canonical_url and (source_id, source_guid)
        deduped_rows: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        seen_guids: set[tuple[str, str]] = set()
        for art in articles:
            if art.canonical_url in seen_urls:
                continue
            if art.source_guid is not None and (art.source_id, art.source_guid) in seen_guids:
                continue
            seen_urls.add(art.canonical_url)
            if art.source_guid is not None:
                seen_guids.add((art.source_id, art.source_guid))
            deduped_rows.append(_article_to_row(art))

        resp = (
            self._client.table("articles")
            .upsert(cast(Any, deduped_rows), on_conflict="canonical_url")
            .execute()
        )
        saved_rows = cast(list[dict[str, Any]], resp.data or [])
        return [_row_to_article(r, source_lookup=sources_map) for r in saved_rows]

    def load_recent_clusters(
        self, lookback_hours: int = 48, *, now: datetime | None = None
    ) -> list[EventCluster]:
        cutoff = ((now or utc_now()) - timedelta(hours=lookback_hours)).isoformat()
        sources_map = self.load_source_states()
        events_resp = (
            self._client.table("events")
            .select("*")
            .gte("last_updated_at", cutoff)
            .execute()
        )
        event_rows = cast(list[dict[str, Any]], events_resp.data or [])
        if not event_rows:
            return []

        event_ids = [str(r["id"]) for r in event_rows]
        join_resp = (
            self._client.table("event_articles")
            .select("event_id,article_id")
            .in_("event_id", event_ids)
            .execute()
        )
        join_rows = cast(list[dict[str, Any]], join_resp.data or [])
        article_ids = list({str(j["article_id"]) for j in join_rows})

        articles_by_id: dict[str, NormalizedArticle] = {}
        if article_ids:
            art_resp = (
                self._client.table("articles")
                .select("*")
                .in_("id", article_ids)
                .execute()
            )
            for ar in cast(list[dict[str, Any]], art_resp.data or []):
                articles_by_id[str(ar["id"])] = _row_to_article(ar, source_lookup=sources_map)

        by_event: dict[str, list[NormalizedArticle]] = {}
        for j in join_rows:
            aid = str(j["article_id"])
            if aid in articles_by_id:
                by_event.setdefault(str(j["event_id"]), []).append(articles_by_id[aid])

        return [_row_to_cluster(er, by_event.get(str(er["id"]), [])) for er in event_rows]

    def upsert_cluster(self, cluster: EventCluster) -> EventCluster:
        row = _cluster_to_row(cluster)
        resp = self._run_with_reconnect(
            lambda: self._client.table("events")
            .upsert(cast(Any, row), on_conflict="cluster_key")
            .execute()
        )
        saved_rows = cast(list[dict[str, Any]], resp.data or [])
        saved_row = saved_rows[0] if saved_rows else row
        event_id = str(saved_row["id"])

        if cluster.articles:
            join_rows = [
                {
                    "event_id": event_id,
                    "article_id": str(art.id),
                    "is_primary_evidence": art.trust_tier == TrustTier.OFFICIAL_PRIMARY,
                }
                for art in cluster.articles
            ]
            self._run_with_reconnect(
                lambda: self._client.table("event_articles")
                .upsert(cast(Any, join_rows), on_conflict="event_id,article_id")
                .execute()
            )

        return _row_to_cluster(saved_row, cluster.articles)

    def get_ai_cache(
        self, evidence_hash: str, model: str, prompt_version: str
    ) -> AIEditorOutput | None:
        cache_key = f"{evidence_hash}:{model}:{prompt_version}"
        resp = (
            self._client.table("ai_cache")
            .select("*")
            .eq("cache_key", cache_key)
            .limit(1)
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        if not rows:
            return None
        row = rows[0]
        expires_at = ensure_utc_datetime(row.get("expires_at"))
        if expires_at is not None and expires_at <= utc_now():
            return None
        return AIEditorOutput.model_validate(row["response_json"])

    def save_ai_cache(
        self,
        evidence_hash: str,
        model: str,
        prompt_version: str,
        output: AIEditorOutput,
        token_usage: dict[str, Any] | None = None,
        ttl_days: int = 30,
    ) -> None:
        cache_key = f"{evidence_hash}:{model}:{prompt_version}"
        expires_at = (utc_now() + timedelta(days=ttl_days)).isoformat()
        row = {
            "cache_key": cache_key,
            "evidence_hash": evidence_hash,
            "model": model,
            "prompt_version": prompt_version,
            "response_json": output.model_dump(mode="json"),
            "token_usage": dict(token_usage or {}),
            "expires_at": expires_at,
        }
        self._client.table("ai_cache").upsert(
            cast(Any, row), on_conflict="cache_key"
        ).execute()

    def get_draft_by_idempotency_key(self, idempotency_key: str) -> DraftRecord | None:
        resp = (
            self._client.table("drafts")
            .select("*")
            .eq("idempotency_key", idempotency_key)
            .limit(1)
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_draft(rows[0]) if rows else None

    def upsert_draft_idempotent(self, draft: DraftRecord) -> DraftRecord:
        existing = self.get_draft_by_idempotency_key(draft.idempotency_key)
        if existing is not None:
            if existing.status in PROTECTED_DRAFT_STATUSES or existing.status in {
                DraftStatus.REJECTED,
                DraftStatus.ARCHIVED,
            }:
                return existing
            patch = _draft_to_row(draft)
            patch.pop("id", None)
            patch["version_lock"] = existing.version_lock
            resp = (
                self._client.table("drafts")
                .update(cast(Any, patch))
                .eq("id", str(existing.id))
                .execute()
            )
            rows = cast(list[dict[str, Any]], resp.data or [])
            return _row_to_draft(rows[0]) if rows else existing

        row = _draft_to_row(draft)
        resp = self._client.table("drafts").insert(cast(Any, row)).execute()
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_draft(rows[0]) if rows else draft

    def list_verified_drafts_for_local_date(
        self, target_date: date, timezone_name: str = "Asia/Ho_Chi_Minh"
    ) -> list[DraftRecord]:
        start_utc, end_utc = _local_day_bounds_utc(target_date, timezone_name)
        resp = (
            self._client.table("drafts")
            .select("*")
            .eq("verification_status", VerificationStatus.VERIFIED.value)
            .gte("created_at", start_utc.isoformat())
            .lt("created_at", end_utc.isoformat())
            .order("total_score", desc=True)
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        return [_row_to_draft(r) for r in rows]

    def upload_card_png(self, storage_path: str, png_bytes: bytes) -> str:
        self._run_with_reconnect(
            lambda: self._client.storage.from_(NEWS_CARDS_BUCKET).upload(
                path=storage_path,
                file=png_bytes,
                file_options={"content-type": "image/png", "upsert": "true"},
            )
        )
        return storage_path

    def download_card_png(self, storage_path: str) -> bytes | None:
        try:
            data = self._client.storage.from_(NEWS_CARDS_BUCKET).download(storage_path)
            return data if isinstance(data, bytes) else bytes(data)
        except Exception:
            return None

    def create_signed_card_url(
        self, storage_path: str, expires_in_seconds: int = 3600
    ) -> str | None:
        res = self._client.storage.from_(NEWS_CARDS_BUCKET).create_signed_url(
            storage_path, expires_in_seconds
        )
        if isinstance(res, Mapping):
            signed = res.get("signedURL") or res.get("signedUrl")
            return str(signed) if signed else None
        return None

    def enqueue_outbox(self, notification: OutboxNotification) -> OutboxNotification:
        existing_resp = (
            self._client.table("notifications")
            .select("*")
            .eq("dedup_key", notification.dedup_key)
            .limit(1)
            .execute()
        )
        existing_rows = cast(list[dict[str, Any]], existing_resp.data or [])
        if existing_rows:
            return _row_to_outbox(existing_rows[0])

        row = _outbox_to_row(notification)
        resp = self._client.table("notifications").insert(cast(Any, row)).execute()
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_outbox(rows[0]) if rows else notification

    def claim_outbox(
        self,
        limit: int = 5,
        lease_token: str | None = None,
        lease_seconds: int = 120,
    ) -> list[OutboxNotification]:
        if limit <= 0:
            return []
        token = lease_token or str(uuid4())
        resp = self._client.rpc(
            "claim_outbox_notifications",
            {
                "p_limit": limit,
                "p_lease_token": token,
                "p_lease_seconds": lease_seconds,
            },
        ).execute()
        rows = cast(list[dict[str, Any]], resp.data or [])
        return [_row_to_outbox(r) for r in rows]

    def mark_outbox_sent(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        telegram_message_ids: list[int],
    ) -> None:
        now = utc_now().isoformat()
        patch = {
            "status": NotificationStatus.SENT.value,
            "telegram_message_ids": list(telegram_message_ids),
            "sent_at": now,
            "lease_token": None,
            "lease_expires_at": None,
            "last_error": None,
        }
        (
            self._client.table("notifications")
            .update(cast(Any, patch))
            .eq("id", str(notification_id))
            .eq("lease_token", lease_token)
            .execute()
        )

    def mark_outbox_retry(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        next_retry_at: datetime,
        error: str,
        permanent: bool = False,
    ) -> None:
        patch: dict[str, Any] = {
            "status": (
                NotificationStatus.CANCELLED.value
                if permanent
                else NotificationStatus.FAILED.value
            ),
            "next_retry_at": None if permanent else _iso_or_none(next_retry_at),
            "last_error": error[:500],
            "lease_token": None,
            "lease_expires_at": None,
        }
        (
            self._client.table("notifications")
            .update(cast(Any, patch))
            .eq("id", str(notification_id))
            .eq("lease_token", lease_token)
            .execute()
        )

    def mark_outbox_delivery_unknown(
        self,
        notification_id: UUID,
        *,
        lease_token: str,
        error: str,
    ) -> None:
        patch = {
            "status": NotificationStatus.DELIVERY_UNKNOWN.value,
            "last_error": error[:500],
            "lease_token": None,
            "lease_expires_at": None,
        }
        (
            self._client.table("notifications")
            .update(cast(Any, patch))
            .eq("id", str(notification_id))
            .eq("lease_token", lease_token)
            .execute()
        )

    def count_notifications_sent_today(self, timezone_name: str = "Asia/Ho_Chi_Minh") -> int:
        start_utc = _today_start_utc(timezone_name).isoformat()
        resp = (
            self._client.table("notifications")
            .select("id")
            .eq("status", NotificationStatus.SENT.value)
            .gte("sent_at", start_utc)
            .execute()
        )
        return len(resp.data or [])

    def count_ai_calls_today(self, timezone_name: str = "Asia/Ho_Chi_Minh") -> int:
        start_utc = _today_start_utc(timezone_name).isoformat()
        resp = (
            self._client.table("runs")
            .select("ai_calls_used")
            .gte("started_at", start_utc)
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        return sum(int(r.get("ai_calls_used") or 0) for r in rows)

    def start_run(self, run: RunSummary) -> RunSummary:
        row = _run_to_row(run)
        resp = self._client.table("runs").insert(cast(Any, row)).execute()
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_run(rows[0]) if rows else run

    def finish_run(self, run: RunSummary) -> RunSummary:
        final_run = run.model_copy(update={"finished_at": run.finished_at or utc_now()})
        row = _run_to_row(final_run)
        row.pop("id", None)
        resp = (
            self._client.table("runs")
            .update(cast(Any, row))
            .eq("id", str(final_run.id))
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_run(rows[0]) if rows else final_run

    def load_app_settings(self) -> dict[str, Any]:
        resp = self._client.table("app_settings").select("key,value").execute()
        rows = cast(list[dict[str, Any]], resp.data or [])
        return {str(r["key"]): r["value"] for r in rows}

    def set_app_setting(self, key: str, value: Any, description: str = "") -> None:
        row = {"key": key, "value": value, "description": description}
        self._client.table("app_settings").upsert(
            cast(Any, row), on_conflict="key"
        ).execute()

    def get_daily_recap(
        self, recap_date: date, timezone_name: str = "Asia/Ho_Chi_Minh"
    ) -> DailyRecapRecord | None:
        resp = (
            self._client.table("daily_recaps")
            .select("*")
            .eq("recap_date", recap_date.isoformat())
            .eq("timezone", timezone_name)
            .limit(1)
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_recap(rows[0]) if rows else None

    def save_daily_recap(self, recap: DailyRecapRecord) -> DailyRecapRecord:
        existing = self.get_daily_recap(recap.recap_date, recap.timezone)
        if existing is not None:
            return existing
        row = _recap_to_row(recap)
        resp = (
            self._client.table("daily_recaps")
            .upsert(cast(Any, row), on_conflict="recap_date,timezone")
            .execute()
        )
        rows = cast(list[dict[str, Any]], resp.data or [])
        return _row_to_recap(rows[0]) if rows else recap

    def run_retention_cleanup(
        self,
        *,
        retention: RetentionConfig | None = None,
        dry_run: bool = True,
        now: datetime | None = None,
    ) -> RetentionReport:
        cfg = retention or RetentionConfig()
        ref = now or utc_now()
        drafts_cutoff = (ref - timedelta(days=cfg.drafts_evidence_days)).isoformat()
        logs_cutoff = (ref - timedelta(days=cfg.logs_days)).isoformat()
        excerpts_cutoff = (ref - timedelta(days=cfg.raw_excerpts_days)).isoformat()
        images_cutoff = (ref - timedelta(days=cfg.images_days)).isoformat()

        # Identify protected drafts (approved / published_manual) & linked articles/cards
        prot_resp = (
            self._client.table("drafts")
            .select("id,event_id,card_storage_path,evidence_items")
            .in_("status", [s.value for s in PROTECTED_DRAFT_STATUSES])
            .execute()
        )
        prot_rows = cast(list[dict[str, Any]], prot_resp.data or [])
        protected_draft_ids = {str(r["id"]) for r in prot_rows}
        protected_event_ids = {str(r["event_id"]) for r in prot_rows}
        protected_images = {
            str(r["card_storage_path"]) for r in prot_rows if r.get("card_storage_path")
        }
        protected_article_ids: set[str] = set()
        for r in prot_rows:
            for ev in r.get("evidence_items") or []:
                if isinstance(ev, Mapping) and ev.get("article_id"):
                    protected_article_ids.add(str(ev["article_id"]))

        if protected_event_ids:
            ea_resp = (
                self._client.table("event_articles")
                .select("article_id")
                .in_("event_id", list(protected_event_ids))
                .execute()
            )
            for ea in cast(list[dict[str, Any]], ea_resp.data or []):
                protected_article_ids.add(str(ea["article_id"]))

        # Eligible old drafts
        old_drafts_resp = (
            self._client.table("drafts")
            .select("id,card_storage_path")
            .lt("created_at", drafts_cutoff)
            .execute()
        )
        old_draft_rows = cast(list[dict[str, Any]], old_drafts_resp.data or [])
        drafts_to_delete = [
            str(r["id"]) for r in old_draft_rows if str(r["id"]) not in protected_draft_ids
        ]

        # Eligible old articles
        old_art_resp = (
            self._client.table("articles")
            .select("id")
            .lt("fetched_at", drafts_cutoff)
            .execute()
        )
        articles_to_delete = [
            str(r["id"])
            for r in cast(list[dict[str, Any]], old_art_resp.data or [])
            if str(r["id"]) not in protected_article_ids
        ]

        # Eligible excerpts to scrub
        excerpt_resp = (
            self._client.table("articles")
            .select("id,summary_excerpt,content_excerpt")
            .lt("fetched_at", excerpts_cutoff)
            .execute()
        )
        excerpts_to_scrub = [
            str(r["id"])
            for r in cast(list[dict[str, Any]], excerpt_resp.data or [])
            if str(r["id"]) not in protected_article_ids
            and (r.get("summary_excerpt") or r.get("content_excerpt"))
        ]

        # Eligible logs & AI cache
        old_runs_resp = (
            self._client.table("runs").select("id").lt("started_at", logs_cutoff).execute()
        )
        logs_to_delete = [
            str(r["id"]) for r in cast(list[dict[str, Any]], old_runs_resp.data or [])
        ]

        old_cache_resp = (
            self._client.table("ai_cache")
            .select("id,created_at,expires_at")
            .execute()
        )
        ai_cache_to_delete = []
        for r in cast(list[dict[str, Any]], old_cache_resp.data or []):
            exp = ensure_utc_datetime(r.get("expires_at"))
            created = ensure_utc_datetime(r.get("created_at"))
            if (exp is not None and exp < ref) or (
                created is not None and created < ref - timedelta(days=cfg.logs_days)
            ):
                ai_cache_to_delete.append(str(r["id"]))

        # Eligible old card images
        old_img_resp = (
            self._client.table("drafts")
            .select("card_storage_path")
            .lt("created_at", images_cutoff)
            .execute()
        )
        images_to_delete = [
            str(r["card_storage_path"])
            for r in cast(list[dict[str, Any]], old_img_resp.data or [])
            if r.get("card_storage_path") and str(r["card_storage_path"]) not in protected_images
        ]

        report = RetentionReport(
            dry_run=dry_run,
            protected_drafts=len(protected_draft_ids),
            protected_articles=len(protected_article_ids),
            protected_images=len(protected_images),
            drafts_eligible=len(drafts_to_delete),
            articles_eligible=len(articles_to_delete),
            excerpts_eligible=len(excerpts_to_scrub),
            logs_eligible=len(logs_to_delete),
            ai_cache_eligible=len(ai_cache_to_delete),
            images_eligible=len(images_to_delete),
        )

        if not dry_run:
            if drafts_to_delete:
                self._client.table("drafts").delete().in_("id", drafts_to_delete).execute()
            if articles_to_delete:
                self._client.table("articles").delete().in_("id", articles_to_delete).execute()
            if excerpts_to_scrub:
                (
                    self._client.table("articles")
                    .update(cast(Any, {"summary_excerpt": "", "content_excerpt": ""}))
                    .in_("id", excerpts_to_scrub)
                    .execute()
                )
            if logs_to_delete:
                self._client.table("runs").delete().in_("id", logs_to_delete).execute()
            if ai_cache_to_delete:
                self._client.table("ai_cache").delete().in_("id", ai_cache_to_delete).execute()
            if images_to_delete:
                self._client.storage.from_(NEWS_CARDS_BUCKET).remove(images_to_delete)

            report.drafts_deleted = len(drafts_to_delete)
            report.articles_deleted = len(articles_to_delete)
            report.excerpts_scrubbed = len(excerpts_to_scrub)
            report.logs_deleted = len(logs_to_delete)
            report.ai_cache_deleted = len(ai_cache_to_delete)
            report.images_deleted = len(images_to_delete)

        return report
