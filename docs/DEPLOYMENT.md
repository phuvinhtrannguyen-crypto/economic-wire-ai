# Hướng dẫn Triển khai (Deployment Guide)

Tài liệu này hướng dẫn từng bước triển khai **Economic Wire AI** trên điện thoại hoặc trình duyệt web thông qua **Supabase**, **Google AI Studio**, **Telegram**, và **GitHub** (Actions + Pages), hoàn toàn trong hạn mức miễn phí.

---

## Tổng quan những gì bạn cần chuẩn bị (ngoài workspace)

1. Tài khoản **GitHub** (đã fork/push repository `economic-wire-ai`).
2. Tài khoản **Supabase** (Free tier).
3. **Gemini API Key** từ Google AI Studio (Free/Pay-as-you-go).
4. **Telegram Bot** (`@BotFather`) và ID nhóm/kênh nhận tin (tùy chọn lúc mới cài, giữ `TELEGRAM_ENABLED=false` cho đến khi kiểm tra xong).

---

## Bước 1: Tạo Supabase Project & Chạy SQL Migrations

1. Đăng nhập [Supabase Dashboard](https://supabase.com/dashboard) -> **New Project** -> đặt tên (ví dụ `economic-wire-ai`), chọn Region gần Việt Nam (Singapore `ap-southeast-1`), lưu lại Database Password.
2. Đợi project khởi tạo xong, mở menu **SQL Editor** -> bấm **New query**.
3. Mở file [`supabase/migrations/001_initial_schema.sql`](../supabase/migrations/001_initial_schema.sql) trên GitHub, bấm nút **Copy raw file**, dán vào SQL Editor rồi bấm **Run** (đảm bảo báo *Success*).
4. Tạo query mới thứ hai, copy toàn bộ nội dung [`supabase/migrations/002_rls_and_storage.sql`](../supabase/migrations/002_rls_and_storage.sql), dán vào SQL Editor và bấm **Run**.
5. Kiểm tra nhanh: vào **Table Editor** thấy đủ 12 bảng (`admin_users`, `sources`, `articles`, `events`, `event_articles`, `drafts`, `ai_cache`, `daily_recaps`, `notifications`, `runs`, `app_settings`, `audit_logs`) và vào **Storage** thấy bucket `news-cards` có nhãn **Private**.

---

## Bước 2: Tạo tài khoản Admin & Tắt đăng ký công khai

Thực hiện theo đúng hướng dẫn trong [`scripts/setup_admin.md`](../scripts/setup_admin.md):
1. Tắt public signup trong **Authentication -> Sign In / Providers -> User Signups**.
2. Tạo 1 user bằng **Authentication -> Users -> Add user** (bật **Auto Confirm User**).
3. Chạy lệnh `insert into public.admin_users ...` trong **SQL Editor** để cấp quyền `super_admin`.

---

## Bước 3: Lấy các khóa API (Supabase, Gemini, Telegram)

1. **Lấy khóa Supabase:** Vào **Project Settings -> API** trên Supabase:
   - Copy **Project URL** -> dùng cho `SUPABASE_URL` và `VITE_SUPABASE_URL`.
   - Copy **`anon` `public` key** -> dùng cho `VITE_SUPABASE_ANON_KEY`.
   - Copy **`service_role` `secret` key** -> dùng cho `SUPABASE_SERVICE_ROLE_KEY`. *(Tuyệt đối không đưa key này vào bất kỳ biến `VITE_*` nào).*
2. **Lấy Gemini API Key:** Mở [Google AI Studio](https://aistudio.google.com/apikey) -> **Create API key** -> lưu vào `GEMINI_API_KEY`. Chọn model đã xác minh trên tài khoản của bạn (ví dụ `gemini-3.5-flash-lite`) cho biến `GEMINI_MODEL`.
3. **Tạo Telegram Bot (nếu dùng thông báo):**
   - Nhắn `/newbot` cho `@BotFather` trên Telegram để lấy `TELEGRAM_BOT_TOKEN`.
   - Thêm bot vào kênh/nhóm nhận tin (cấp quyền gửi tin nhắn & ảnh nếu là Channel) rồi lấy `TELEGRAM_CHAT_ID` (dạng `-100...` cho group/channel hoặc số dương cho chat cá nhân).

---

## Bước 4: Cấu hình Secrets & Variables trên GitHub Web

Trên trình duyệt (hoặc app GitHub mobile ở chế độ web), mở repository của bạn -> **Settings -> Secrets and variables -> Actions**.

### 4.1. Tab **Secrets** (New repository secret)

| Tên Secret | Giá trị | Bắt buộc khi |
|---|---|---|
| `SUPABASE_URL` | `https://<project-ref>.supabase.co` | Chạy production (`DRY_RUN=false`) |
| `SUPABASE_SERVICE_ROLE_KEY` | Khóa `service_role` của Supabase | Chạy production (`DRY_RUN=false`) |
| `GEMINI_API_KEY` | API key từ Google AI Studio | Chạy production hoặc `--with-ai` |
| `TELEGRAM_BOT_TOKEN` | Token từ `@BotFather` | Khi bật `TELEGRAM_ENABLED=true` |
| `TELEGRAM_CHAT_ID` | ID nhóm/kênh/chat Telegram nhận tin | Khi bật `TELEGRAM_ENABLED=true` |

### 4.2. Tab **Variables** (New repository variable)

| Tên Variable | Giá trị khuyến nghị | Ghi chú |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model ID Gemini hợp lệ (không hardcode trong code) |
| `VITE_SUPABASE_URL` | `https://<project-ref>.supabase.co` | URL công khai cho Dashboard SPA |
| `VITE_SUPABASE_ANON_KEY` | Khóa `anon public` của Supabase | An toàn trên frontend nhờ RLS `public.is_admin()` |
| `VITE_BASE_PATH` | `/<ten-repo>/` | Để trống workflow tự lấy `/<ten-repo>/`; đặt `/` nếu dùng custom domain |
| `DASHBOARD_URL` | `https://<username>.github.io/<ten-repo>/` | Link mở nhanh Dashboard trên nút Telegram |
| `TELEGRAM_ENABLED` | `false` | Giữ `false` lúc mới dựng; bật sau khi bootstrap xong |
| `TIMEZONE` | `Asia/Ho_Chi_Minh` | Múi giờ hiển thị và tính Daily Recap |
| `DEFAULT_POST_LANGUAGE` | `en` | `en`, `vi`, hoặc `bilingual` |
| `LOG_LEVEL` | `INFO` | `INFO` hoặc `WARNING` |

---

## Bước 5: Bật GitHub Pages & Deploy Dashboard

1. Vào **Settings -> Pages** trên GitHub.
2. Tại **Build and deployment -> Source**, chọn **GitHub Actions**.
3. Vào tab **Actions -> Deploy Dashboard -> Run workflow** (hoặc push thay đổi trong thư mục `dashboard/` lên nhánh `main`).
4. Đợi job `build` và `deploy` hoàn thành. Mở link GitHub Pages hiển thị ở bước `Deploy to GitHub Pages`, đăng nhập bằng tài khoản admin đã tạo ở Bước 2 để kiểm tra 6 màn hình hoạt động bình thường.

---

## Bước 6: Chạy thử Dry-Run & Hoàn tất Bootstrap 48h

1. Vào **Actions -> Hourly News Bot -> Run workflow**:
   - Lần 1: giữ `dry_run: true`, `with_ai: false` -> bấm **Run workflow**.
   - Kiểm tra log xanh và tải artifact `dry-run-preview-<run_id>` (chứa `report_latest.json` và ảnh PNG xem thử trong `cards/`).
2. Chạy lần 2 để đồng bộ dữ liệu ban đầu và ghi **bootstrap watermark** (tránh spam 48h tin cũ):
   - Đảm bảo `TELEGRAM_ENABLED` đang là `false`.
   - Vào **Actions -> Hourly News Bot -> Run workflow**, chọn `dry_run: false`, `with_ai: false` (hoặc `true` nếu muốn AI biên tập ngay).
   - Sau lượt chạy này, bảng `app_settings` sẽ có `bootstrap_completed = true`.
3. Từ giờ phút 07 mỗi giờ (`7 * * * *` UTC), `news_bot.yml` sẽ tự động chạy `DRY_RUN=false`. Khi muốn nhận thông báo Telegram thật, hãy bật công tắc **Bật gửi Telegram** trong trang **Cài đặt** trên Dashboard (hoặc đổi Variable `TELEGRAM_ENABLED` thành `true`).

---

## Bước 7: Chạy kiểm tra cục bộ (Local Development — tùy chọn)

Nếu bạn thao tác trên máy Windows có `.venv` và Node.js:

```powershell
# 1. Sao chép mẫu biến môi trường (chỉ dùng local, không bao giờ commit .env)
Copy-Item .env.example .env

# 2. Kiểm tra cấu hình an toàn
.venv\Scripts\python.exe -m economic_wire.main check-config --dry-run

# 3. Chạy thử toàn bộ pipeline offline (không ghi DB, không gửi Telegram, không gọi AI)
.venv\Scripts\python.exe -m economic_wire.main hourly --dry-run

# 4. Chạy smoke test offline (tùy chọn cờ --live-gemini / --live-supabase / --send-telegram-test)
.venv\Scripts\python.exe scripts/smoke_test.py

# 5. Kiểm tra chất lượng mã nguồn & Dashboard
.venv\Scripts\python.exe -m ruff check src scripts tests
.venv\Scripts\python.exe -m mypy src scripts
.venv\Scripts\python.exe -m pytest -v
cd dashboard
npx tsc --noEmit
npm run test
npm run build
npm run check:secrets
```
