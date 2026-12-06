-- Economic Wire AI — Initial PostgreSQL Schema
-- All timestamps are UTC timestamptz; all primary keys use UUIDs (except natural string keys on sources/app_settings).

create extension if not exists pgcrypto;

-- Shared updated_at trigger
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at := timezone('utc', now());
    return new;
end;
$$;

-- 1. Admin users allowlist for Supabase Auth + RLS
create table if not exists public.admin_users (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null unique references auth.users(id) on delete cascade,
    email text,
    role text not null default 'admin' check (role in ('admin', 'super_admin')),
    is_active boolean not null default true,
    created_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create trigger trg_admin_users_updated_at
    before update on public.admin_users
    for each row execute function public.set_updated_at();

-- 2. Source registry & crawl watermark metadata
create table if not exists public.sources (
    id text primary key,
    name text not null,
    source_type text not null check (source_type in ('rss', 'official_api', 'gdelt', 'permitted_web')),
    url text not null,
    language text not null default 'en',
    region text not null default 'GLOBAL',
    topics jsonb not null default '[]'::jsonb,
    trust_tier text not null check (trust_tier in ('official_primary', 'reputable_media', 'discovery_only')),
    enabled boolean not null default false,
    audit_status text not null default 'pending' check (audit_status in ('pending', 'passed', 'failed', 'disabled')),
    max_items_per_run integer not null default 25 check (max_items_per_run > 0),
    rate_limit jsonb not null default '{}'::jsonb,
    content_access text not null default 'metadata_only' check (content_access in ('metadata_only', 'permitted_excerpt', 'permitted_fulltext')),
    attribution text not null default '',
    notes text not null default '',
    etag text,
    last_modified text,
    last_fetched_at timestamptz,
    last_success_at timestamptz,
    last_error text,
    consecutive_failures integer not null default 0 check (consecutive_failures >= 0),
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create trigger trg_sources_updated_at
    before update on public.sources
    for each row execute function public.set_updated_at();

-- 3. Normalized fetched articles (Layer 1 exact deduplication constraints)
create table if not exists public.articles (
    id uuid primary key default gen_random_uuid(),
    source_id text not null references public.sources(id) on delete restrict,
    source_guid text,
    raw_url text not null,
    canonical_url text not null unique,
    title text not null,
    normalized_title text not null,
    summary_excerpt text not null default '',
    content_excerpt text not null default '',
    content_hash text not null,
    title_hash text not null,
    language text not null default 'en',
    region text not null default 'GLOBAL',
    topics jsonb not null default '[]'::jsonb,
    entities jsonb not null default '[]'::jsonb,
    reporting_period text,
    origin_publisher text,
    independent_group_key text not null,
    is_discovery_only boolean not null default false,
    has_reliable_timestamp boolean not null default true,
    prompt_injection_flagged boolean not null default false,
    published_at timestamptz,
    updated_source_at timestamptz,
    fetched_at timestamptz not null default timezone('utc', now()),
    event_at timestamptz,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create unique index if not exists idx_articles_source_guid_unique
    on public.articles (source_id, source_guid)
    where source_guid is not null;

create index if not exists idx_articles_content_hash on public.articles (content_hash);
create index if not exists idx_articles_title_hash on public.articles (title_hash);
create index if not exists idx_articles_fetched_at on public.articles (fetched_at desc);
create index if not exists idx_articles_published_at on public.articles (published_at desc);

create trigger trg_articles_updated_at
    before update on public.articles
    for each row execute function public.set_updated_at();

-- 4. Clustered economic events
create table if not exists public.events (
    id uuid primary key default gen_random_uuid(),
    cluster_key text not null unique,
    canonical_title text not null,
    topic text not null default 'other' check (
        topic in (
            'monetary_policy', 'inflation', 'jobs', 'gdp', 'fx',
            'gold', 'equities', 'crypto', 'trade', 'corporate', 'other'
        )
    ),
    region text not null default 'GLOBAL',
    entities jsonb not null default '[]'::jsonb,
    reporting_period text,
    event_at timestamptz,
    first_seen_at timestamptz not null default timezone('utc', now()),
    last_updated_at timestamptz not null default timezone('utc', now()),
    independent_group_keys jsonb not null default '[]'::jsonb,
    has_official_primary boolean not null default false,
    verification_status text not null default 'unverified' check (
        verification_status in ('verified', 'needs_review', 'conflicting', 'unverified')
    ),
    latest_revision integer not null default 1 check (latest_revision >= 1),
    what_changed text,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create index if not exists idx_events_last_updated_at on public.events (last_updated_at desc);
create index if not exists idx_events_topic on public.events (topic);

create trigger trg_events_updated_at
    before update on public.events
    for each row execute function public.set_updated_at();

-- 5. Event <-> Article join table
create table if not exists public.event_articles (
    event_id uuid not null references public.events(id) on delete cascade,
    article_id uuid not null references public.articles(id) on delete cascade,
    is_primary_evidence boolean not null default false,
    added_at timestamptz not null default timezone('utc', now()),
    primary key (event_id, article_id)
);

create index if not exists idx_event_articles_article_id on public.event_articles (article_id);

-- 6. Editorial drafts with optimistic concurrency (version_lock) & idempotency
create table if not exists public.drafts (
    id uuid primary key default gen_random_uuid(),
    event_id uuid not null references public.events(id) on delete cascade,
    idempotency_key text not null unique,
    revision integer not null default 1 check (revision >= 1),
    version_lock integer not null default 1 check (version_lock >= 1),
    status text not null default 'new' check (
        status in ('new', 'needs_review', 'ready', 'approved', 'rejected', 'published_manual', 'archived')
    ),
    verification_status text not null default 'needs_review' check (
        verification_status in ('verified', 'needs_review', 'conflicting', 'unverified')
    ),
    topic text not null default 'other' check (
        topic in (
            'monetary_policy', 'inflation', 'jobs', 'gdp', 'fx',
            'gold', 'equities', 'crypto', 'trade', 'corporate', 'other'
        )
    ),
    headline_en text not null,
    headline_vi text not null,
    summary_vi text not null,
    potential_impact_vi text not null default '',
    post_en text not null default '',
    post_vi text not null default '',
    thread_en jsonb not null default '[]'::jsonb,
    thread_vi jsonb not null default '[]'::jsonb,
    card_headline text not null default '',
    card_metric text not null default '',
    card_template text not null default 'STANDARD_HEADLINE' check (
        card_template in ('BREAKING', 'MACRO_DATA', 'MARKET_UPDATE', 'STANDARD_HEADLINE', 'DAILY_RECAP')
    ),
    card_storage_path text,
    card_alt_text text not null default '',
    primary_source_url text not null,
    primary_source_name text not null default '',
    claims jsonb not null default '[]'::jsonb,
    key_figures jsonb not null default '[]'::jsonb,
    evidence_items jsonb not null default '[]'::jsonb,
    risk_flags jsonb not null default '[]'::jsonb,
    score_breakdown jsonb not null default '{}'::jsonb,
    total_score integer not null default 0 check (total_score >= 0 and total_score <= 100),
    is_breaking boolean not null default false,
    what_changed text,
    published_x_url text,
    event_at timestamptz,
    approved_by uuid references auth.users(id) on delete set null,
    approved_at timestamptz,
    published_manual_at timestamptz,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create index if not exists idx_drafts_status_created on public.drafts (status, created_at desc);
create index if not exists idx_drafts_event_revision on public.drafts (event_id, revision desc);
create index if not exists idx_drafts_total_score on public.drafts (total_score desc);

create or replace function public.enforce_draft_locks()
returns trigger
language plpgsql
as $$
begin
    -- Optimistic concurrency: accept either unchanged version_lock (auto-increment)
    -- or exact old.version_lock + 1; reject stale or out-of-sequence version_lock.
    if new.version_lock = old.version_lock then
        new.version_lock := old.version_lock + 1;
    elsif new.version_lock <> old.version_lock + 1 then
        raise exception 'Optimistic lock conflict on drafts (id=%): expected version_lock % or %, got %',
            old.id, old.version_lock, old.version_lock + 1, new.version_lock
            using errcode = '40001';
    end if;

    -- Prevent dashboard JWT edits from bypassing backend verification gates.
    if coalesce(current_setting('request.jwt.claim.role', true), '') = 'authenticated'
       and old.verification_status <> 'verified'
       and new.verification_status = 'verified' then
        raise exception 'Authenticated edits cannot elevate verification_status to verified'
            using errcode = '42501';
    end if;

    new.updated_at := timezone('utc', now());
    return new;
end;
$$;

create trigger trg_drafts_enforce_locks
    before update on public.drafts
    for each row execute function public.enforce_draft_locks();

-- Optimistic concurrency RPC for safe draft edits from dashboard or backend
create or replace function public.update_draft_with_lock(
    p_draft_id uuid,
    p_expected_version integer,
    p_patch jsonb
)
returns public.drafts
language plpgsql
security invoker
set search_path = public
as $$
declare
    v_updated public.drafts;
begin
    update public.drafts d
    set status = coalesce(p_patch->>'status', d.status),
        headline_en = coalesce(p_patch->>'headline_en', d.headline_en),
        headline_vi = coalesce(p_patch->>'headline_vi', d.headline_vi),
        summary_vi = coalesce(p_patch->>'summary_vi', d.summary_vi),
        potential_impact_vi = coalesce(p_patch->>'potential_impact_vi', d.potential_impact_vi),
        post_en = coalesce(p_patch->>'post_en', d.post_en),
        post_vi = coalesce(p_patch->>'post_vi', d.post_vi),
        thread_en = coalesce(p_patch->'thread_en', d.thread_en),
        thread_vi = coalesce(p_patch->'thread_vi', d.thread_vi),
        published_x_url = case
            when p_patch ? 'published_x_url' then nullif(p_patch->>'published_x_url', '')
            else d.published_x_url
        end,
        approved_by = case
            when p_patch ? 'approved_by' then nullif(p_patch->>'approved_by', '')::uuid
            else d.approved_by
        end,
        approved_at = case
            when p_patch ? 'approved_at' then nullif(p_patch->>'approved_at', '')::timestamptz
            else d.approved_at
        end,
        published_manual_at = case
            when p_patch ? 'published_manual_at' then nullif(p_patch->>'published_manual_at', '')::timestamptz
            else d.published_manual_at
        end,
        version_lock = p_expected_version + 1
    where d.id = p_draft_id
      and d.version_lock = p_expected_version
    returning d.* into v_updated;

    if not found then
        raise exception 'Draft % not found or version_lock % is stale', p_draft_id, p_expected_version
            using errcode = '40001';
    end if;

    return v_updated;
end;
$$;

-- 7. Gemini AI response cache
create table if not exists public.ai_cache (
    id uuid primary key default gen_random_uuid(),
    cache_key text not null unique,
    evidence_hash text not null,
    model text not null,
    prompt_version text not null,
    response_json jsonb not null,
    token_usage jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default timezone('utc', now()),
    expires_at timestamptz,
    unique (evidence_hash, model, prompt_version)
);

create index if not exists idx_ai_cache_expires_at on public.ai_cache (expires_at);

-- 8. Daily recaps (max 1 per local date + timezone)
create table if not exists public.daily_recaps (
    id uuid primary key default gen_random_uuid(),
    recap_date date not null,
    timezone text not null default 'Asia/Ho_Chi_Minh',
    headline_en text not null,
    headline_vi text not null,
    summary_vi text not null,
    post_en text not null default '',
    post_vi text not null default '',
    top_draft_ids jsonb not null default '[]'::jsonb,
    card_storage_path text,
    card_alt_text text not null default '',
    sent_to_telegram boolean not null default false,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now()),
    unique (recap_date, timezone)
);

create trigger trg_daily_recaps_updated_at
    before update on public.daily_recaps
    for each row execute function public.set_updated_at();

-- 9. Persistent Telegram outbox with dedup, lease, retry, and delivery_unknown
create table if not exists public.notifications (
    id uuid primary key default gen_random_uuid(),
    draft_id uuid references public.drafts(id) on delete set null,
    recap_id uuid references public.daily_recaps(id) on delete set null,
    kind text not null default 'draft_alert' check (kind in ('draft_alert', 'daily_recap')),
    dedup_key text not null unique,
    chat_id text not null,
    message_text text not null,
    photo_storage_path text,
    dashboard_url text,
    source_url text,
    status text not null default 'pending' check (
        status in ('pending', 'leased', 'sent', 'failed', 'delivery_unknown', 'skipped', 'cancelled')
    ),
    lease_token text,
    lease_expires_at timestamptz,
    attempts integer not null default 0 check (attempts >= 0),
    next_retry_at timestamptz,
    telegram_message_ids jsonb not null default '[]'::jsonb,
    last_error text,
    sent_at timestamptz,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create index if not exists idx_notifications_claimable
    on public.notifications (status, next_retry_at, lease_expires_at, created_at);
create index if not exists idx_notifications_sent_at on public.notifications (sent_at desc);

create trigger trg_notifications_updated_at
    before update on public.notifications
    for each row execute function public.set_updated_at();

-- Atomic outbox lease RPC (service_role only)
create or replace function public.claim_outbox_notifications(
    p_limit integer default 5,
    p_lease_token text default null,
    p_lease_seconds integer default 120
)
returns setof public.notifications
language plpgsql
security definer
set search_path = public
as $$
declare
    v_token text := coalesce(nullif(p_lease_token, ''), gen_random_uuid()::text);
    v_now timestamptz := timezone('utc', now());
    v_expires timestamptz := v_now + make_interval(secs => greatest(p_lease_seconds, 10));
begin
    return query
    with candidates as (
        select n.id
        from public.notifications n
        where (
            (n.status in ('pending', 'failed') and (n.next_retry_at is null or n.next_retry_at <= v_now))
            or (n.status = 'leased' and n.lease_expires_at is not null and n.lease_expires_at <= v_now)
        )
        order by n.created_at asc
        limit greatest(p_limit, 0)
        for update skip locked
    )
    update public.notifications n
    set status = 'leased',
        lease_token = v_token,
        lease_expires_at = v_expires,
        attempts = n.attempts + 1,
        updated_at = v_now
    from candidates c
    where n.id = c.id
    returning n.*;
end;
$$;

revoke all on function public.claim_outbox_notifications(integer, text, integer) from public, anon, authenticated;
grant execute on function public.claim_outbox_notifications(integer, text, integer) to service_role;

-- 10. Job runs telemetry & quota tracking
create table if not exists public.runs (
    id uuid primary key default gen_random_uuid(),
    job_name text not null default 'hourly',
    dry_run boolean not null default true,
    status text not null default 'running' check (status in ('running', 'succeeded', 'partial', 'failed')),
    started_at timestamptz not null default timezone('utc', now()),
    finished_at timestamptz,
    sources_checked integer not null default 0 check (sources_checked >= 0),
    sources_failed integer not null default 0 check (sources_failed >= 0),
    articles_fetched integer not null default 0 check (articles_fetched >= 0),
    articles_new integer not null default 0 check (articles_new >= 0),
    events_clustered integer not null default 0 check (events_clustered >= 0),
    ai_calls_used integer not null default 0 check (ai_calls_used >= 0),
    ai_cache_hits integer not null default 0 check (ai_cache_hits >= 0),
    drafts_created integer not null default 0 check (drafts_created >= 0),
    drafts_updated integer not null default 0 check (drafts_updated >= 0),
    notifications_queued integer not null default 0 check (notifications_queued >= 0),
    notifications_sent integer not null default 0 check (notifications_sent >= 0),
    source_errors jsonb not null default '{}'::jsonb,
    notes text not null default '',
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create index if not exists idx_runs_started_at on public.runs (started_at desc);

create trigger trg_runs_updated_at
    before update on public.runs
    for each row execute function public.set_updated_at();

-- 11. Runtime app settings (strict key whitelist)
create table if not exists public.app_settings (
    key text primary key check (
        key in (
            'brand_name',
            'timezone',
            'default_post_language',
            'telegram_enabled',
            'max_notifications_per_run',
            'max_notifications_per_day',
            'max_ai_calls_per_run',
            'max_ai_calls_per_day',
            'lookback_hours',
            'daily_recap_enabled',
            'daily_recap_hour_local',
            'retention_days',
            'scoring_thresholds',
            'bootstrap_completed'
        )
    ),
    value jsonb not null,
    description text not null default '',
    updated_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default timezone('utc', now()),
    updated_at timestamptz not null default timezone('utc', now())
);

create trigger trg_app_settings_updated_at
    before update on public.app_settings
    for each row execute function public.set_updated_at();

-- 12. Audit logs
create table if not exists public.audit_logs (
    id uuid primary key default gen_random_uuid(),
    actor_id uuid references auth.users(id) on delete set null,
    actor_type text not null default 'system' check (actor_type in ('system', 'admin', 'runner')),
    action text not null,
    entity_type text not null,
    entity_id text not null,
    details jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default timezone('utc', now())
);

create index if not exists idx_audit_logs_created_at on public.audit_logs (created_at desc);
create index if not exists idx_audit_logs_entity on public.audit_logs (entity_type, entity_id);
