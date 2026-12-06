-- Economic Wire AI — Country Desks & Per-Country Native Article Language

alter table public.drafts
    add column if not exists region text not null default 'GLOBAL',
    add column if not exists article_language text not null default 'en';

create index if not exists idx_drafts_region_score
    on public.drafts (region, total_score desc);

-- Backfill region from linked events and map native language
update public.drafts d
set region = coalesce(nullif(e.region, ''), 'GLOBAL'),
    article_language = case
        when e.region = 'VN' then 'vi'
        when e.region = 'JP' then 'ja'
        when e.region = 'CN' then 'zh'
        when e.region = 'KR' then 'ko'
        else 'en'
    end
from public.events e
where d.event_id = e.id;

-- Refresh update_draft_with_lock composite return signature after table alteration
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
        article_en = coalesce(p_patch->>'article_en', d.article_en),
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
