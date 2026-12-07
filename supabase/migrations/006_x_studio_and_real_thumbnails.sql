-- Economic Wire AI — X Publishing Studio & Real-Photo Thumbnail Suggestions

alter table public.drafts
    add column if not exists source_image_url text,
    add column if not exists suggested_images jsonb not null default '[]'::jsonb,
    add column if not exists image_search_queries jsonb not null default '[]'::jsonb,
    add column if not exists reply_source_text text not null default '';

-- Allow real photos (PNG / JPEG / WebP) uploaded or Ctrl+V pasted by admins into private bucket
update storage.buckets
set allowed_mime_types = array['image/png', 'image/jpeg', 'image/webp'],
    file_size_limit = 8388608
where id = 'news-cards';

-- Refresh update_draft_with_lock to support persisting selected real photo or pasted storage path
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
        reply_source_text = coalesce(p_patch->>'reply_source_text', d.reply_source_text),
        source_image_url = case
            when p_patch ? 'source_image_url' then nullif(p_patch->>'source_image_url', '')
            else d.source_image_url
        end,
        card_storage_path = case
            when p_patch ? 'card_storage_path' then nullif(p_patch->>'card_storage_path', '')
            else d.card_storage_path
        end,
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
