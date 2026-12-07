"""Domain enums and Pydantic v2 models for Economic Wire AI."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from urllib.parse import urlparse
from uuid import UUID, uuid4

from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator


def utc_now() -> datetime:
    """Return the current UTC timestamp."""
    return datetime.now(UTC)


def ensure_utc_datetime(value: datetime | str | None) -> datetime | None:
    """Normalize a datetime (or ISO string) to timezone-aware UTC."""
    if value is None:
        return None
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return None
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        parsed = datetime.fromisoformat(normalized)
        dt = parsed
    elif isinstance(value, datetime):
        dt = value
    else:
        raise TypeError(f"Expected datetime or ISO string, got {type(value).__name__}")

    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def ensure_required_utc_datetime(value: datetime | str) -> datetime:
    """Normalize a required datetime to timezone-aware UTC."""
    dt = ensure_utc_datetime(value)
    if dt is None:
        raise ValueError("Timestamp cannot be null or empty")
    return dt


def validate_http_url(value: Any) -> str:
    """Validate an HTTP(S) URL and return it as a stripped string."""
    raw = str(value).strip() if value is not None else ""
    if not raw:
        raise ValueError("URL must not be empty")
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"URL scheme must be http or https, got {parsed.scheme!r}")
    if not parsed.netloc:
        raise ValueError(f"URL must include a valid host/netloc: {raw!r}")
    return raw


HttpUrlStr = Annotated[str, BeforeValidator(validate_http_url)]
UtcDatetime = Annotated[datetime, BeforeValidator(ensure_required_utc_datetime)]
OptionalUtcDatetime = Annotated[datetime | None, BeforeValidator(ensure_utc_datetime)]


class SourceType(StrEnum):
    RSS = "rss"
    OFFICIAL_API = "official_api"
    GDELT = "gdelt"
    PERMITTED_WEB = "permitted_web"


class TrustTier(StrEnum):
    OFFICIAL_PRIMARY = "official_primary"
    REPUTABLE_MEDIA = "reputable_media"
    DISCOVERY_ONLY = "discovery_only"


class ContentAccess(StrEnum):
    METADATA_ONLY = "metadata_only"
    PERMITTED_EXCERPT = "permitted_excerpt"
    PERMITTED_FULLTEXT = "permitted_fulltext"


class AuditStatus(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    DISABLED = "disabled"


class Topic(StrEnum):
    MONETARY_POLICY = "monetary_policy"
    INFLATION = "inflation"
    JOBS = "jobs"
    GDP = "gdp"
    FX = "fx"
    GOLD = "gold"
    EQUITIES = "equities"
    CRYPTO = "crypto"
    TRADE = "trade"
    CORPORATE = "corporate"
    OTHER = "other"


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    NEEDS_REVIEW = "needs_review"
    CONFLICTING = "conflicting"
    UNVERIFIED = "unverified"


class ClaimKind(StrEnum):
    FACT = "fact"
    REPORTED = "reported"
    FORECAST = "forecast"


class FigureKind(StrEnum):
    ACTUAL = "actual"
    FORECAST = "forecast"
    PREVIOUS = "previous"
    REVISED = "revised"


class RiskFlag(StrEnum):
    UNVERIFIED_CLAIM = "unverified_claim"
    MISSING_EVIDENCE = "missing_evidence"
    CONFLICTING_SOURCES = "conflicting_sources"
    MISSING_TIMESTAMP = "missing_timestamp"
    INVALID_URL = "invalid_url"
    LENGTH_VIOLATION = "length_violation"
    HALLUCINATED_FIGURE = "hallucinated_figure"
    PROMPT_INJECTION_DETECTED = "prompt_injection_detected"
    DISCOVERY_ONLY_SOURCE = "discovery_only_source"
    STALE_NEWS = "stale_news"


class PostLanguage(StrEnum):
    EN = "en"
    VI = "vi"
    BILINGUAL = "bilingual"


class DraftStatus(StrEnum):
    NEW = "new"
    NEEDS_REVIEW = "needs_review"
    READY = "ready"
    APPROVED = "approved"
    REJECTED = "rejected"
    PUBLISHED_MANUAL = "published_manual"
    ARCHIVED = "archived"


class NotificationStatus(StrEnum):
    PENDING = "pending"
    LEASED = "leased"
    SENT = "sent"
    FAILED = "failed"
    DELIVERY_UNKNOWN = "delivery_unknown"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class NotificationKind(StrEnum):
    DRAFT_ALERT = "draft_alert"
    DAILY_RECAP = "daily_recap"


class CardTemplate(StrEnum):
    BREAKING = "BREAKING"
    MACRO_DATA = "MACRO_DATA"
    MARKET_UPDATE = "MARKET_UPDATE"
    STANDARD_HEADLINE = "STANDARD_HEADLINE"
    DAILY_RECAP = "DAILY_RECAP"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class RateLimitConfig(BaseModel):
    requests_per_minute: float = Field(default=10.0, gt=0)
    min_interval_seconds: float = Field(default=5.0, ge=0)
    max_concurrency: int = Field(default=1, ge=1, le=8)


class SourceConfig(BaseModel):
    id: str = Field(min_length=1, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1)
    type: SourceType
    url: HttpUrlStr
    language: str = Field(default="en", min_length=2)
    region: str = Field(default="GLOBAL", min_length=2)
    topics: list[Topic] = Field(default_factory=list)
    trust_tier: TrustTier
    enabled: bool = False
    audit_status: AuditStatus = AuditStatus.PENDING
    max_items_per_run: int = Field(default=25, ge=1, le=200)
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)
    content_access: ContentAccess = ContentAccess.METADATA_ONLY
    attribution: str = ""
    notes: str = ""
    etag: str | None = None
    last_modified: str | None = None
    independent_group_key: str | None = None


class RawArticle(BaseModel):
    source_id: str = Field(min_length=1)
    source_name: str = ""
    source_type: SourceType
    trust_tier: TrustTier
    content_access: ContentAccess = ContentAccess.METADATA_ONLY
    source_guid: str | None = None
    url: HttpUrlStr
    title: str = Field(min_length=1)
    summary_raw: str | None = None
    content_raw: str | None = None
    author: str | None = None
    language: str = "en"
    region: str = "GLOBAL"
    topics: list[Topic] = Field(default_factory=list)
    published_at: OptionalUtcDatetime = None
    updated_at: OptionalUtcDatetime = None
    fetched_at: UtcDatetime = Field(default_factory=utc_now)
    origin_publisher: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class NormalizedArticle(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    source_id: str = Field(min_length=1)
    source_name: str = ""
    source_type: SourceType
    trust_tier: TrustTier
    content_access: ContentAccess = ContentAccess.METADATA_ONLY
    source_guid: str | None = None
    raw_url: HttpUrlStr
    canonical_url: HttpUrlStr
    title: str = Field(min_length=1)
    normalized_title: str = Field(min_length=1)
    summary_excerpt: str = ""
    content_excerpt: str = ""
    content_hash: str = Field(min_length=1)
    title_hash: str = Field(min_length=1)
    language: str = "en"
    region: str = "GLOBAL"
    topics: list[Topic] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    reporting_period: str | None = None
    origin_publisher: str | None = None
    independent_group_key: str = Field(min_length=1)
    is_discovery_only: bool = False
    has_reliable_timestamp: bool = True
    prompt_injection_flagged: bool = False
    image_url: str | None = None
    published_at: OptionalUtcDatetime = None
    updated_at: OptionalUtcDatetime = None
    fetched_at: UtcDatetime = Field(default_factory=utc_now)
    event_at: OptionalUtcDatetime = None


class EvidenceItem(BaseModel):
    evidence_id: str = Field(min_length=1)
    article_id: UUID
    source_id: str = Field(min_length=1)
    source_name: str = ""
    source_type: SourceType
    trust_tier: TrustTier
    independent_group_key: str = Field(min_length=1)
    url: HttpUrlStr
    title: str = Field(min_length=1)
    excerpt: str = ""
    published_at: OptionalUtcDatetime = None
    language: str = "en"
    is_official_primary: bool = False


class Claim(BaseModel):
    text: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)
    kind: ClaimKind


class KeyFigure(BaseModel):
    label: str = Field(min_length=1)
    value: str = Field(min_length=1)
    unit: str = ""
    period: str = ""
    figure_kind: FigureKind = FigureKind.ACTUAL
    seasonal_adjustment: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class ImportanceComponents(BaseModel):
    economic_impact: int = Field(ge=0, le=30)
    timeliness: int = Field(ge=0, le=20)
    audience_relevance: int = Field(ge=0, le=10)
    novelty: int = Field(ge=0, le=10)


class SuggestedImage(BaseModel):
    url: HttpUrlStr
    thumb_url: str = ""
    title: str = ""
    source: str = ""
    license: str = ""


class AIEditorOutput(BaseModel):
    headline_en: str = Field(min_length=1)
    headline_vi: str = Field(min_length=1)
    summary_vi: str = Field(min_length=1)
    article_en: str = ""
    x_worthiness: Literal["high", "medium", "skip"] = "high"
    image_search_queries: list[str] = Field(default_factory=list)
    topic: Topic
    event_at: OptionalUtcDatetime = None
    verification_status: VerificationStatus
    claims: list[Claim] = Field(default_factory=list)
    key_figures: list[KeyFigure] = Field(default_factory=list)
    potential_impact_vi: str = ""
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    importance_components: ImportanceComponents
    post_en: str = ""
    post_vi: str = ""
    thread_en: list[str] = Field(default_factory=list)
    thread_vi: list[str] = Field(default_factory=list)
    card_headline: str = ""
    card_metric: str = ""
    what_changed: str | None = None


class EventCluster(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    cluster_key: str = Field(min_length=1)
    canonical_title: str = Field(min_length=1)
    topic: Topic = Topic.OTHER
    region: str = "GLOBAL"
    entities: list[str] = Field(default_factory=list)
    reporting_period: str | None = None
    event_at: OptionalUtcDatetime = None
    first_seen_at: UtcDatetime = Field(default_factory=utc_now)
    last_updated_at: UtcDatetime = Field(default_factory=utc_now)
    articles: list[NormalizedArticle] = Field(default_factory=list)
    independent_group_keys: list[str] = Field(default_factory=list)
    has_official_primary: bool = False
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    revision: int = Field(default=1, ge=1)
    what_changed: str | None = None


class ScoreBreakdown(BaseModel):
    economic_impact: int = Field(ge=0, le=30)
    reliability_evidence: int = Field(ge=0, le=30)
    timeliness: int = Field(ge=0, le=20)
    audience_relevance: int = Field(ge=0, le=10)
    novelty: int = Field(ge=0, le=10)
    total_score: int = Field(ge=0, le=100)
    tier: Literal["breaking", "standard", "dashboard_only", "filtered"] = "filtered"
    eligible_breaking: bool = False
    eligible_telegram: bool = False
    eligible_dashboard: bool = False
    blocking_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_sum(self) -> ScoreBreakdown:
        expected_sum = (
            self.economic_impact
            + self.reliability_evidence
            + self.timeliness
            + self.audience_relevance
            + self.novelty
        )
        if self.total_score != expected_sum:
            raise ValueError(
                f"total_score ({self.total_score}) must equal component sum ({expected_sum})"
            )
        return self


class DraftRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    event_id: UUID
    idempotency_key: str = Field(min_length=1)
    revision: int = Field(default=1, ge=1)
    version_lock: int = Field(default=1, ge=1)
    status: DraftStatus = DraftStatus.NEW
    verification_status: VerificationStatus = VerificationStatus.NEEDS_REVIEW
    topic: Topic = Topic.OTHER
    region: str = "GLOBAL"
    article_language: str = "en"
    headline_en: str = Field(min_length=1)
    headline_vi: str = Field(min_length=1)
    summary_vi: str = Field(min_length=1)
    article_en: str = ""
    potential_impact_vi: str = ""
    post_en: str = ""
    post_vi: str = ""
    thread_en: list[str] = Field(default_factory=list)
    thread_vi: list[str] = Field(default_factory=list)
    card_headline: str = ""
    card_metric: str = ""
    card_template: CardTemplate = CardTemplate.STANDARD_HEADLINE
    card_storage_path: str | None = None
    card_alt_text: str = ""
    source_image_url: str | None = None
    suggested_images: list[SuggestedImage] = Field(default_factory=list)
    image_search_queries: list[str] = Field(default_factory=list)
    reply_source_text: str = ""
    primary_source_url: HttpUrlStr
    primary_source_name: str = ""
    claims: list[Claim] = Field(default_factory=list)
    key_figures: list[KeyFigure] = Field(default_factory=list)
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    score: ScoreBreakdown
    is_breaking: bool = False
    what_changed: str | None = None
    published_x_url: str | None = None
    event_at: OptionalUtcDatetime = None
    approved_by: UUID | None = None
    approved_at: OptionalUtcDatetime = None
    published_manual_at: OptionalUtcDatetime = None
    created_at: UtcDatetime = Field(default_factory=utc_now)
    updated_at: UtcDatetime = Field(default_factory=utc_now)

    @field_validator("published_x_url")
    @classmethod
    def _validate_optional_x_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return validate_http_url(value)


class OutboxNotification(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    draft_id: UUID | None = None
    recap_id: UUID | None = None
    kind: NotificationKind = NotificationKind.DRAFT_ALERT
    dedup_key: str = Field(min_length=1)
    chat_id: str = Field(min_length=1)
    message_text: str = Field(min_length=1)
    photo_storage_path: str | None = None
    dashboard_url: str | None = None
    source_url: str | None = None
    status: NotificationStatus = NotificationStatus.PENDING
    lease_token: str | None = None
    lease_expires_at: OptionalUtcDatetime = None
    attempts: int = Field(default=0, ge=0)
    next_retry_at: OptionalUtcDatetime = None
    telegram_message_ids: list[int] = Field(default_factory=list)
    last_error: str | None = None
    sent_at: OptionalUtcDatetime = None
    created_at: UtcDatetime = Field(default_factory=utc_now)
    updated_at: UtcDatetime = Field(default_factory=utc_now)


class RunSummary(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    job_name: str = "hourly"
    dry_run: bool = True
    status: RunStatus = RunStatus.RUNNING
    started_at: UtcDatetime = Field(default_factory=utc_now)
    finished_at: OptionalUtcDatetime = None
    sources_checked: int = Field(default=0, ge=0)
    sources_failed: int = Field(default=0, ge=0)
    articles_fetched: int = Field(default=0, ge=0)
    articles_new: int = Field(default=0, ge=0)
    events_clustered: int = Field(default=0, ge=0)
    ai_calls_used: int = Field(default=0, ge=0)
    ai_cache_hits: int = Field(default=0, ge=0)
    drafts_created: int = Field(default=0, ge=0)
    drafts_updated: int = Field(default=0, ge=0)
    notifications_queued: int = Field(default=0, ge=0)
    notifications_sent: int = Field(default=0, ge=0)
    source_errors: dict[str, str] = Field(default_factory=dict)
    notes: str = ""


class DailyRecapRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    recap_date: date
    timezone: str = "Asia/Ho_Chi_Minh"
    headline_en: str = Field(min_length=1)
    headline_vi: str = Field(min_length=1)
    summary_vi: str = Field(min_length=1)
    post_en: str = ""
    post_vi: str = ""
    top_draft_ids: list[UUID] = Field(default_factory=list)
    card_storage_path: str | None = None
    card_alt_text: str = ""
    sent_to_telegram: bool = False
    created_at: UtcDatetime = Field(default_factory=utc_now)
    updated_at: UtcDatetime = Field(default_factory=utc_now)


class CardRenderRequest(BaseModel):
    draft_id: UUID
    revision: int = Field(default=1, ge=1)
    template: CardTemplate = CardTemplate.STANDARD_HEADLINE
    brand_name: str = "Economic Wire AI"
    topic: Topic = Topic.OTHER
    region: str = "GLOBAL"
    article_language: str = "en"
    headline: str = Field(min_length=1)
    subtitle: str = ""
    read_time_label: str = ""
    metric_label: str = ""
    metric_value: str = ""
    metric_delta: str = ""
    metric_is_positive: bool | None = None
    bullet_points: list[str] = Field(default_factory=list)
    source_attribution: str = ""
    timestamp_label: str = ""
    verification_badge: VerificationStatus = VerificationStatus.VERIFIED
    language: PostLanguage = PostLanguage.EN
    width: int = Field(default=1200, ge=100)
    height: int = Field(default=675, ge=100)


class CardRenderResult(BaseModel):
    draft_id: UUID
    revision: int = Field(default=1, ge=1)
    template: CardTemplate
    png_bytes: bytes = b""
    file_path: str | None = None
    storage_path: str = ""
    alt_text: str = Field(min_length=1)
    width: int = Field(default=1200, ge=100)
    height: int = Field(default=675, ge=100)
