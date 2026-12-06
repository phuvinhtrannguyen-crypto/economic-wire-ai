# Hướng dẫn tạo tài khoản Admin (Supabase Auth + `public.admin_users`)

> Tài khoản quản trị Dashboard **không cho phép tự đăng ký công khai** (`public signup` bị tắt). Mọi truy cập Dashboard đều bị khóa bởi Row Level Security (`public.is_admin()`). Người dùng thường không thể tự thêm mình vào `public.admin_users`.

Thao tác dưới đây làm hoàn toàn trên trình duyệt điện thoại hoặc máy tính qua **Supabase Dashboard**.

---

## Bước 1: Tắt đăng ký công khai trong Supabase Auth

1. Mở project trên [Supabase Dashboard](https://supabase.com/dashboard).
2. Vào **Authentication** -> **Sign In / Providers** (hoặc **Configuration -> Providers**).
3. Trong mục **Email**, đảm bảo **Enable Email provider** đang bật, và **Confirm email** bật (hoặc tắt public signup nếu hiển thị tùy chọn **Allow new users to sign up** -> chuyển về **OFF** ở **Authentication -> Sign In / Providers -> User Signups**).
   > Khi **Allow new users to sign up** tắt, không ai bên ngoài tự tạo user Auth được; chỉ Admin dùng giao diện Supabase mới tạo được user.

---

## Bước 2: Tạo user quản trị trong Authentication

1. Vào **Authentication** -> **Users**.
2. Bấm **Add user** -> chọn **Create new user**.
3. Nhập:
   - **Email:** email bạn dùng đăng nhập Dashboard (ví dụ `admin@domain.com`).
   - **Password:** mật khẩu mạnh (>= 12 ký tự, lưu vào trình quản lý mật khẩu trên điện thoại).
   - Bật **Auto Confirm User** (`true`).
4. Bấm **Create user**.
5. Sau khi tạo xong, bấm vào dòng user vừa tạo và **copy giá trị `User UID`** (dạng UUID, ví dụ `a1b2c3d4-e5f6-4789-abcd-1234567890ef`).

---

## Bước 3: Cấp quyền trong bảng `public.admin_users` qua SQL Editor

1. Vào **SQL Editor** trên thanh bên Supabase -> bấm **New query**.
2. Dán đoạn SQL sau, thay `<USER_UID>` và `<ADMIN_EMAIL>` bằng giá trị thật ở Bước 2 rồi bấm **Run**:

```sql
insert into public.admin_users (user_id, email, role, is_active)
values (
    '<USER_UID>'::uuid,
    '<ADMIN_EMAIL>',
    'super_admin',
    true
)
on conflict (user_id) do update
set email = excluded.email,
    role = excluded.role,
    is_active = true,
    updated_at = timezone('utc', now());
```

3. Kiểm tra lại kết quả bằng truy vấn:

```sql
select id, user_id, email, role, is_active, created_at
from public.admin_users;
```

Đảm bảo dòng vừa thêm có `is_active = true` và `role = 'super_admin'` (hoặc `'admin'`).

---

## Bước 4: Kiểm thử đăng nhập & bảo mật

1. Mở URL Dashboard GitHub Pages của bạn (ví dụ `https://<username>.github.io/economic-wire-ai/`).
2. Đăng nhập bằng Email và Password đã tạo ở Bước 2.
3. Nếu đăng nhập bằng một tài khoản Auth khác **không** có trong `public.admin_users` (hoặc có `is_active = false`), Dashboard sẽ chặn với màn hình **"Tài khoản chưa được cấp quyền admin"** và mọi truy vấn DB/Storage đều bị PostgreSQL RLS từ chối.

---

## Thu hồi quyền hoặc thêm quản trị viên thứ 2

- **Tắt tạm quyền admin** (chạy trong SQL Editor):
  ```sql
  update public.admin_users
  set is_active = false
  where email = '<ADMIN_EMAIL>';
  ```
- **Xóa hẳn admin** (lưu ý policy `admin_users_delete_admin` không cho tự xóa chính `auth.uid()` từ Dashboard, nên dùng SQL Editor với quyền `postgres`/`service_role`):
  ```sql
  delete from public.admin_users
  where email = '<ADMIN_EMAIL>';
  ```
