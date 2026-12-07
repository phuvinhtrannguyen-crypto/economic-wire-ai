export type Topic =
  | 'monetary_policy'
  | 'inflation'
  | 'jobs'
  | 'gdp'
  | 'fx'
  | 'gold'
  | 'equities'
  | 'crypto'
  | 'trade'
  | 'corporate'
  | 'other';

export type VerificationStatus =
  | 'verified'
  | 'needs_review'
  | 'conflicting'
  | 'unverified';

export type DraftStatus =
  | 'new'
  | 'needs_review'
  | 'ready'
  | 'approved'
  | 'rejected'
  | 'published_manual'
  | 'archived';

export type CardTemplate =
  | 'BREAKING'
  | 'MACRO_DATA'
  | 'MARKET_UPDATE'
  | 'STANDARD_HEADLINE'
  | 'DAILY_RECAP';

export type SourceType = 'rss' | 'official_api' | 'gdelt' | 'permitted_web';
export type TrustTier = 'official_primary' | 'reputable_media' | 'discovery_only';
export type AuditStatus = 'pending' | 'passed' | 'failed' | 'disabled';
export type ContentAccess = 'metadata_only' | 'permitted_excerpt' | 'permitted_fulltext';

export type RunStatus = 'running' | 'succeeded' | 'partial' | 'failed';
export type NotificationKind = 'draft_alert' | 'daily_recap';
export type NotificationStatus =
  | 'pending'
  | 'leased'
  | 'sent'
  | 'failed'
  | 'delivery_unknown'
  | 'skipped'
  | 'cancelled';

export interface AdminUserRow {
  id: string;
  user_id: string;
  email: string | null;
  role: 'admin' | 'super_admin';
  is_active: boolean;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface ManagedAccountRow {
  user_id: string;
  email: string | null;
  auth_created_at: string;
  last_sign_in_at: string | null;
  admin_role: 'admin' | 'super_admin' | null;
  is_active: boolean | null;
}

export interface ClaimItem {
  text: string;
  evidence_ids: string[];
  kind: 'fact' | 'reported' | 'forecast' | string;
}

export interface KeyFigureItem {
  label: string;
  value: string;
  unit?: string;
  period?: string;
  figure_kind?: 'actual' | 'forecast' | 'previous' | 'revised' | string;
  seasonal_adjustment?: string | null;
  evidence_ids?: string[];
}

export interface SuggestedImageItem {
  url: string;
  thumb_url?: string;
  title?: string;
  source?: string;
  license?: string;
}

export interface EvidenceItem {
  evidence_id: string;
  article_id?: string;
  source_id?: string;
  source_name?: string;
  source_type?: SourceType | string;
  trust_tier?: TrustTier | string;
  independent_group_key?: string;
  url: string;
  title: string;
  excerpt?: string;
  published_at?: string | null;
  language?: string;
  is_official_primary?: boolean;
}

export interface ScoreBreakdown {
  economic_impact?: number;
  reliability_evidence?: number;
  timeliness?: number;
  audience_relevance?: number;
  novelty?: number;
  total_score?: number;
  tier?: 'breaking' | 'standard' | 'dashboard_only' | 'filtered' | string;
  eligible_breaking?: boolean;
  eligible_telegram?: boolean;
  eligible_dashboard?: boolean;
  blocking_reasons?: string[];
}

export interface DraftRow {
  id: string;
  event_id: string;
  idempotency_key: string;
  revision: number;
  version_lock: number;
  status: DraftStatus;
  verification_status: VerificationStatus;
  topic: Topic;
  region?: string;
  article_language?: string;
  headline_en: string;
  headline_vi: string;
  summary_vi: string;
  article_en: string;
  potential_impact_vi: string;
  post_en: string;
  post_vi: string;
  thread_en: string[];
  thread_vi: string[];
  card_headline: string;
  card_metric: string;
  card_template: CardTemplate;
  card_storage_path: string | null;
  card_alt_text: string;
  source_image_url?: string | null;
  suggested_images?: SuggestedImageItem[];
  image_search_queries?: string[];
  reply_source_text?: string;
  primary_source_url: string;
  primary_source_name: string;
  claims: ClaimItem[];
  key_figures: KeyFigureItem[];
  evidence_items: EvidenceItem[];
  risk_flags: string[];
  score_breakdown: ScoreBreakdown;
  total_score: number;
  is_breaking: boolean;
  what_changed: string | null;
  published_x_url: string | null;
  event_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  published_manual_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EventRow {
  id: string;
  cluster_key: string;
  canonical_title: string;
  topic: Topic;
  region: string;
  entities: string[];
  reporting_period: string | null;
  event_at: string | null;
  first_seen_at: string;
  last_updated_at: string;
  independent_group_keys: string[];
  has_official_primary: boolean;
  verification_status: VerificationStatus;
  latest_revision: number;
  what_changed: string | null;
  created_at: string;
  updated_at: string;
}

export interface SourceRow {
  id: string;
  name: string;
  source_type: SourceType;
  url: string;
  language: string;
  region: string;
  topics: string[];
  trust_tier: TrustTier;
  enabled: boolean;
  audit_status: AuditStatus;
  max_items_per_run: number;
  rate_limit: Record<string, unknown>;
  content_access: ContentAccess;
  attribution: string;
  notes: string;
  etag: string | null;
  last_modified: string | null;
  last_fetched_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  created_at: string;
  updated_at: string;
}

export interface RunRow {
  id: string;
  job_name: string;
  dry_run: boolean;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  sources_checked: number;
  sources_failed: number;
  articles_fetched: number;
  articles_new: number;
  events_clustered: number;
  ai_calls_used: number;
  ai_cache_hits: number;
  drafts_created: number;
  drafts_updated: number;
  notifications_queued: number;
  notifications_sent: number;
  source_errors: Record<string, string>;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface NotificationRow {
  id: string;
  draft_id: string | null;
  recap_id: string | null;
  kind: NotificationKind;
  dedup_key: string;
  chat_id: string;
  message_text: string;
  photo_storage_path: string | null;
  dashboard_url: string | null;
  source_url: string | null;
  status: NotificationStatus;
  lease_token: string | null;
  lease_expires_at: string | null;
  attempts: number;
  next_retry_at: string | null;
  telegram_message_ids: number[];
  last_error: string | null;
  sent_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AiCacheRow {
  id: string;
  cache_key: string;
  evidence_hash: string;
  model: string;
  prompt_version: string;
  token_usage: Record<string, unknown>;
  created_at: string;
  expires_at: string | null;
}

export type AppSettingKey =
  | 'brand_name'
  | 'timezone'
  | 'default_post_language'
  | 'telegram_enabled'
  | 'max_notifications_per_run'
  | 'max_notifications_per_day'
  | 'max_ai_calls_per_run'
  | 'max_ai_calls_per_day'
  | 'lookback_hours'
  | 'daily_recap_enabled'
  | 'daily_recap_hour_local'
  | 'retention_days'
  | 'scoring_thresholds'
  | 'bootstrap_completed';

export interface AppSettingRow {
  key: AppSettingKey;
  value: unknown;
  description: string;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScoringThresholdsSetting {
  breaking_min: number;
  telegram_min: number;
  dashboard_min: number;
}
