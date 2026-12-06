-- Economic Wire AI — Row Level Security (Default Deny) & Private Storage Bucket

-- Helper function checking whether current auth.uid() is an active admin
create or replace function public.is_admin()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
    select exists (
        select 1
        from public.admin_users au
        where au.user_id = auth.uid()
          and au.is_active = true
    );
$$;

revoke all on function public.is_admin() from public;
grant execute on function public.is_admin() to authenticated, service_role;

-- Enable RLS on ALL tables (default deny for anon and non-admin authenticated users)
alter table public.admin_users enable row level security;
alter table public.sources enable row level security;
alter table public.articles enable row level security;
alter table public.events enable row level security;
alter table public.event_articles enable row level security;
alter table public.drafts enable row level security;
alter table public.ai_cache enable row level security;
alter table public.daily_recaps enable row level security;
alter table public.notifications enable row level security;
alter table public.runs enable row level security;
alter table public.app_settings enable row level security;
alter table public.audit_logs enable row level security;

-- admin_users: managed ONLY by service_role or existing active admins
-- Regular authenticated users cannot insert their own auth.uid() because public.is_admin() is false for them.
create policy "admin_users_select_admin"
    on public.admin_users for select
    to authenticated
    using (public.is_admin());

create policy "admin_users_insert_admin"
    on public.admin_users for insert
    to authenticated
    with check (public.is_admin());

create policy "admin_users_update_admin"
    on public.admin_users for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "admin_users_delete_admin"
    on public.admin_users for delete
    to authenticated
    using (public.is_admin() and user_id <> auth.uid());

-- sources
create policy "sources_select_admin"
    on public.sources for select
    to authenticated
    using (public.is_admin());

create policy "sources_insert_admin"
    on public.sources for insert
    to authenticated
    with check (public.is_admin());

create policy "sources_update_admin"
    on public.sources for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "sources_delete_admin"
    on public.sources for delete
    to authenticated
    using (public.is_admin());

-- articles
create policy "articles_select_admin"
    on public.articles for select
    to authenticated
    using (public.is_admin());

create policy "articles_insert_admin"
    on public.articles for insert
    to authenticated
    with check (public.is_admin());

create policy "articles_update_admin"
    on public.articles for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "articles_delete_admin"
    on public.articles for delete
    to authenticated
    using (public.is_admin());

-- events
create policy "events_select_admin"
    on public.events for select
    to authenticated
    using (public.is_admin());

create policy "events_insert_admin"
    on public.events for insert
    to authenticated
    with check (public.is_admin());

create policy "events_update_admin"
    on public.events for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "events_delete_admin"
    on public.events for delete
    to authenticated
    using (public.is_admin());

-- event_articles
create policy "event_articles_select_admin"
    on public.event_articles for select
    to authenticated
    using (public.is_admin());

create policy "event_articles_insert_admin"
    on public.event_articles for insert
    to authenticated
    with check (public.is_admin());

create policy "event_articles_update_admin"
    on public.event_articles for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "event_articles_delete_admin"
    on public.event_articles for delete
    to authenticated
    using (public.is_admin());

-- drafts
create policy "drafts_select_admin"
    on public.drafts for select
    to authenticated
    using (public.is_admin());

create policy "drafts_insert_admin"
    on public.drafts for insert
    to authenticated
    with check (public.is_admin());

create policy "drafts_update_admin"
    on public.drafts for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "drafts_delete_admin"
    on public.drafts for delete
    to authenticated
    using (public.is_admin());

-- ai_cache
create policy "ai_cache_select_admin"
    on public.ai_cache for select
    to authenticated
    using (public.is_admin());

create policy "ai_cache_insert_admin"
    on public.ai_cache for insert
    to authenticated
    with check (public.is_admin());

create policy "ai_cache_update_admin"
    on public.ai_cache for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "ai_cache_delete_admin"
    on public.ai_cache for delete
    to authenticated
    using (public.is_admin());

-- daily_recaps
create policy "daily_recaps_select_admin"
    on public.daily_recaps for select
    to authenticated
    using (public.is_admin());

create policy "daily_recaps_insert_admin"
    on public.daily_recaps for insert
    to authenticated
    with check (public.is_admin());

create policy "daily_recaps_update_admin"
    on public.daily_recaps for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "daily_recaps_delete_admin"
    on public.daily_recaps for delete
    to authenticated
    using (public.is_admin());

-- notifications
create policy "notifications_select_admin"
    on public.notifications for select
    to authenticated
    using (public.is_admin());

create policy "notifications_insert_admin"
    on public.notifications for insert
    to authenticated
    with check (public.is_admin());

create policy "notifications_update_admin"
    on public.notifications for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "notifications_delete_admin"
    on public.notifications for delete
    to authenticated
    using (public.is_admin());

-- runs
create policy "runs_select_admin"
    on public.runs for select
    to authenticated
    using (public.is_admin());

create policy "runs_insert_admin"
    on public.runs for insert
    to authenticated
    with check (public.is_admin());

create policy "runs_update_admin"
    on public.runs for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "runs_delete_admin"
    on public.runs for delete
    to authenticated
    using (public.is_admin());

-- app_settings
create policy "app_settings_select_admin"
    on public.app_settings for select
    to authenticated
    using (public.is_admin());

create policy "app_settings_insert_admin"
    on public.app_settings for insert
    to authenticated
    with check (public.is_admin());

create policy "app_settings_update_admin"
    on public.app_settings for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "app_settings_delete_admin"
    on public.app_settings for delete
    to authenticated
    using (public.is_admin());

-- audit_logs
create policy "audit_logs_select_admin"
    on public.audit_logs for select
    to authenticated
    using (public.is_admin());

create policy "audit_logs_insert_admin"
    on public.audit_logs for insert
    to authenticated
    with check (public.is_admin());

create policy "audit_logs_update_admin"
    on public.audit_logs for update
    to authenticated
    using (public.is_admin())
    with check (public.is_admin());

create policy "audit_logs_delete_admin"
    on public.audit_logs for delete
    to authenticated
    using (public.is_admin());

-- Private Storage bucket for rendered PNG news cards
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'news-cards',
    'news-cards',
    false,
    5242880,
    array['image/png']
)
on conflict (id) do update
set public = false,
    file_size_limit = 5242880,
    allowed_mime_types = array['image/png'];

create policy "news_cards_select_admin"
    on storage.objects for select
    to authenticated
    using (bucket_id = 'news-cards' and public.is_admin());

create policy "news_cards_insert_admin"
    on storage.objects for insert
    to authenticated
    with check (bucket_id = 'news-cards' and public.is_admin());

create policy "news_cards_update_admin"
    on storage.objects for update
    to authenticated
    using (bucket_id = 'news-cards' and public.is_admin())
    with check (bucket_id = 'news-cards' and public.is_admin());

create policy "news_cards_delete_admin"
    on storage.objects for delete
    to authenticated
    using (bucket_id = 'news-cards' and public.is_admin());
