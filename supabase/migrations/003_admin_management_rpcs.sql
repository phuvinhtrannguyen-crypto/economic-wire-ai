-- Economic Wire AI — Admin Account Management RPCs & Super Admin Guard
-- Allows super_admin users on the Dashboard to list existing Auth accounts,
-- grant/revoke admin access by email, and tighten admin_users write policies.

-- 1. Helper checking active super_admin role
create or replace function public.is_super_admin()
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
          and au.role = 'super_admin'
    );
$$;

revoke all on function public.is_super_admin() from public;
grant execute on function public.is_super_admin() to authenticated, service_role;

-- 2. Tighten admin_users write policies so only super_admin can mutate roles
drop policy if exists "admin_users_insert_admin" on public.admin_users;
drop policy if exists "admin_users_update_admin" on public.admin_users;
drop policy if exists "admin_users_delete_admin" on public.admin_users;

create policy "admin_users_insert_super_admin"
    on public.admin_users for insert
    to authenticated
    with check (public.is_super_admin());

create policy "admin_users_update_super_admin"
    on public.admin_users for update
    to authenticated
    using (public.is_super_admin())
    with check (public.is_super_admin());

create policy "admin_users_delete_super_admin"
    on public.admin_users for delete
    to authenticated
    using (public.is_super_admin() and user_id <> auth.uid());

-- 3. List Auth accounts + current admin status (super_admin only)
create or replace function public.list_managed_accounts()
returns table (
    user_id uuid,
    email text,
    auth_created_at timestamptz,
    last_sign_in_at timestamptz,
    admin_role text,
    is_active boolean
)
language plpgsql
security definer
set search_path = public, auth
as $$
begin
    if not public.is_super_admin() then
        raise exception 'Chỉ super_admin mới có quyền xem danh sách tài khoản'
            using errcode = '42501';
    end if;

    return query
    select
        u.id as user_id,
        u.email::text as email,
        u.created_at as auth_created_at,
        u.last_sign_in_at as last_sign_in_at,
        au.role as admin_role,
        au.is_active as is_active
    from auth.users u
    left join public.admin_users au on au.user_id = u.id
    order by u.created_at desc
    limit 100;
end;
$$;

revoke all on function public.list_managed_accounts() from public, anon;
grant execute on function public.list_managed_accounts() to authenticated, service_role;

-- 4. Grant or update admin role for an existing Auth user by email (super_admin only)
create or replace function public.grant_admin_by_email(
    p_email text,
    p_role text default 'admin'
)
returns public.admin_users
language plpgsql
security definer
set search_path = public, auth
as $$
declare
    v_email text := lower(trim(coalesce(p_email, '')));
    v_uid uuid;
    v_row public.admin_users;
begin
    if not public.is_super_admin() then
        raise exception 'Chỉ super_admin mới có quyền cấp quyền quản trị'
            using errcode = '42501';
    end if;

    if v_email = '' then
        raise exception 'Email không được để trống'
            using errcode = '22023';
    end if;

    if p_role not in ('admin', 'super_admin') then
        raise exception 'Vai trò không hợp lệ: %', p_role
            using errcode = '22023';
    end if;

    select u.id
    into v_uid
    from auth.users u
    where lower(u.email) = v_email
    limit 1;

    if v_uid is null then
        raise exception 'Chưa có tài khoản Auth cho email %. Hãy tạo tài khoản trước.', v_email
            using errcode = 'P0002';
    end if;

    insert into public.admin_users (user_id, email, role, is_active, created_by)
    values (v_uid, v_email, p_role, true, auth.uid())
    on conflict (user_id) do update
    set email = excluded.email,
        role = excluded.role,
        is_active = true,
        updated_at = timezone('utc', now())
    returning * into v_row;

    insert into public.audit_logs (actor_id, actor_type, action, entity_type, entity_id, details)
    values (
        auth.uid(),
        'admin',
        'grant_admin_role',
        'admin_users',
        v_uid::text,
        jsonb_build_object('email', v_email, 'role', p_role)
    );

    return v_row;
end;
$$;

revoke all on function public.grant_admin_by_email(text, text) from public, anon;
grant execute on function public.grant_admin_by_email(text, text) to authenticated, service_role;

-- 5. Update role or active status of an admin user (prevents self-lockout/self-demotion)
create or replace function public.set_admin_status(
    p_target_user_id uuid,
    p_role text,
    p_is_active boolean
)
returns public.admin_users
language plpgsql
security definer
set search_path = public
as $$
declare
    v_row public.admin_users;
begin
    if not public.is_super_admin() then
        raise exception 'Chỉ super_admin mới có quyền chỉnh sửa trạng thái quản trị'
            using errcode = '42501';
    end if;

    if p_role not in ('admin', 'super_admin') then
        raise exception 'Vai trò không hợp lệ: %', p_role
            using errcode = '22023';
    end if;

    if p_target_user_id = auth.uid() and (not p_is_active or p_role <> 'super_admin') then
        raise exception 'Không thể tự khóa hoặc tự hạ cấp tài khoản super_admin đang đăng nhập'
            using errcode = '42501';
    end if;

    update public.admin_users au
    set role = p_role,
        is_active = p_is_active,
        updated_at = timezone('utc', now())
    where au.user_id = p_target_user_id
    returning * into v_row;

    if not found then
        raise exception 'Không tìm thấy bản ghi admin_users cho user %', p_target_user_id
            using errcode = 'P0002';
    end if;

    insert into public.audit_logs (actor_id, actor_type, action, entity_type, entity_id, details)
    values (
        auth.uid(),
        'admin',
        'set_admin_status',
        'admin_users',
        p_target_user_id::text,
        jsonb_build_object('role', p_role, 'is_active', p_is_active)
    );

    return v_row;
end;
$$;

revoke all on function public.set_admin_status(uuid, text, boolean) from public, anon;
grant execute on function public.set_admin_status(uuid, text, boolean) to authenticated, service_role;
