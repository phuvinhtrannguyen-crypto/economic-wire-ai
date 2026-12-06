# Tài liệu Vận hành (Operations Runbook)

Tài liệu dành cho vận hành hàng ngày trên **điện thoại** (Telegram + Dashboard SPA trên GitHub Pages + GitHub Mobile/Web) và xử lý sự cố thực tế.

---

## 1. Quy trình duyệt tin & đăng X thủ công hàng ngày

1. Khi có tin đạt ngưỡng `telegram_min` (mặc định 70 điểm) và đạt trạng thái `verified` (không có `risk_flags` chặn), bot gửi ảnh PNG `1200x675` + tóm tắt qua Telegram kèm 2 nút:
   - **Mở bản tin trên Dashboard**: mở thẳng màn hình Chi tiết trên GitHub Pages.
   - **Xem nguồn**: mở URL nguồn gốc đã được kiểm chứng.
2. Trên Dashboard (tối ưu thao tác một tay trên điện thoại):
   - Mở **Hộp tin**, lọc theo trạng thái (`Sẵn sàng`, `Cần xem xét`, `Chờ duyệt`) hoặc mức độ (`BREAKING`).
   - Vào **Chi tiết**, kiểm tra:
     - Huy hiệu xác minh (`VERIFIED` / `NEEDS_REVIEW` / `CONFLICTING`), `risk_flags`, danh sách **Claims**, **Key Figures**, và **Evidence Items** trích từ nguồn gốc.
     - Lịch sử **Revisions** (nếu số liệu được điều chỉnh, hệ thống sinh `revision = 2` kèm `what_changed` riêng biệt, không ghi đè bản cũ).
   - Nếu muốn chỉnh câu chữ bài X (EN / VI / Song ngữ / Thread): sửa trực tiếp và theo dõi bộ đếm weighted X v3 (`<= 280` ký tự có trọng số). Bấm **Lưu chỉnh sửa** (bảo vệ bằng `version_lock`).
   - Bấm **Sao chép bài đăng**, **Tải ảnh PNG**, **Sao chép Alt Text** -> mở ứng dụng X trên điện thoại và đăng thủ công.
   - Quay lại Dashboard bấm **Đánh dấu đã đăng X thủ công**, dán URL bài đăng X (tùy chọn, hợp lệ dạng `https://x.com/.../status/...`) và xác nhận.

> **Lưu ý:** Hệ thống không bao giờ tự động đăng lên X hay tự sửa bài X đã đăng khi có `revision` mới. Nếu có cập nhật số liệu ở `revision = 2`, bạn tự cân nhắc đăng bài cập nhật hoặc reply thread thủ công.

---

## 2. Trạng thái 24 Nguồn tin (theo Live Audit `docs/SOURCE_AUDIT.md`)

Kiểm tra thực tế ngày `2026-12-06T11:29Z` bằng `scripts/check_sources.py` cho thấy **19 nguồn đạt (`enabled: true`, `audit_status: passed`)** và **5 nguồn tắt (`enabled: false`, `audit_status: failed`)**:

### 2.1. 19 nguồn đang bật (`passed`)
- **Chính thống / Tổ chức quốc tế (`official_primary`):**
  1. `fed_press` — Federal Reserve All Press Releases (`rss`, `permitted_excerpt`)
  2. `fed_monetary` — Federal Reserve Monetary Policy Releases (`rss`, `permitted_excerpt`)
  3. `bea_news` — U.S. Bureau of Economic Analysis (`rss`, `permitted_excerpt`)
  4. `us_treasury` — U.S. Department of the Treasury (`permitted_web`, `metadata_only`)
  5. `ecb_press` — European Central Bank (`rss`, `permitted_excerpt`)
  6. `boe_news` — Bank of England (`rss`, `permitted_excerpt`)
  7. `worldbank_news` — World Bank JSON API v2 (`official_api`, `permitted_excerpt`; lưu ý `lnchdt` đôi khi chứa ngày phát hành tương lai)
  8. `eurostat_news` — Eurostat News Releases (`rss`, `permitted_excerpt`)
  9. `bis_press` — Bank for International Settlements (`rss`, `permitted_excerpt`)
  10. `boj_whatsnew` — Bank of Japan (`rss`, `permitted_excerpt`)
  11. `nso_vietnam` — Cục Thống kê Việt Nam (`permitted_web`, `metadata_only`)
  12. `sbv_vietnam` — Ngân hàng Nhà nước Việt Nam (`permitted_web`, `metadata_only`; **lưu ý độ trễ cao ~41s**, lỗi timeout được cô lập không ảnh hưởng 18 nguồn còn lại)
- **Báo chí uy tín (`reputable_media`, `metadata_only`):**
  13. `cnbc_economy` — CNBC Economy (`rss`)
  14. `cnbc_markets` — CNBC Finance & Markets (`rss`)
  15. `vnexpress_kinhdoanh` — VnExpress Kinh doanh (`rss`)
  16. `vneconomy_news` — VnEconomy Kinh tế Việt Nam (`rss`)
- **Phát hiện đầu mối (`discovery_only`, `metadata_only`, không tính là xác nhận độc lập khi trùng nguồn gốc):**
  17. `reuters_gnews` — Reuters Macro via Google News RSS
  18. `bloomberg_gnews` — Bloomberg Macro via Google News RSS
  19. `gnews_vn_macro` — Google News RSS Kinh tế & Vĩ mô Việt Nam

### 2.2. 5 nguồn bị tắt mặc định (`failed`)
1. `bls_news` — Bị WAF của `bls.gov` trả `HTTP 403 Access Denied` (tắt mặc định, không giả mạo header).
2. `imf_news` — URL `/en/News/RSS` trả `HTTP 404` (`Blob not found`).
3. `oecd_news` — Trả `HTTP 403` Cloudflare Managed Challenge (`cf-mitigated: challenge`), không vượt anti-bot challenge.
4. `investing_news` — `www.investing.com` phân giải về `127.0.0.1` trên môi trường audit -> bị bộ lọc SSRF chặn.
5. `gdelt_macro` — Thường xuyên gặp `HTTP 429` (giới hạn 1 req/5s) hoặc `RemoteProtocolError` / `ReadTimeout`; tắt mặc định để giữ ổn định batch theo giờ.

---

## 3. Xử lý sự cố thường gặp

### 3.1. Gặp HTTP 429 (Rate Limit / Quota)
- **Crawler nguồn tin (`429`):** Crawler tự động đọc header `Retry-After` và exponential backoff tối đa `retry_max_attempts` (3 lần). Nếu vẫn 429, nguồn đó ghi lỗi vào `sources.last_error` và `runs.source_errors`, các nguồn khác vẫn chạy bình thường. Bạn có thể tăng `min_interval_seconds` trong [`config/sources.yaml`](../config/sources.yaml) hoặc tắt tạm nguồn ở trang **Nguồn tin**.
- **Gemini API (`429 RESOURCE_EXHAUSTED`):** `GeminiEditorClient` giãn nhịp tối thiểu `5.5s/request` (tối đa ~10 RPM) và tự backoff nếu gặp 429; khi vẫn hết quota sẽ dừng gọi AI cho phần còn lại của lượt chạy (`quota_exhausted=true`), giữ nguyên các `events` đã thu thập để lượt sau xử lý tiếp mà **không bịa nội dung**. Cách giảm tải thêm: vào trang **Cài đặt** giảm `max_ai_calls_per_run` (mặc định `10`, có thể hạ xuống `6`) hoặc `max_ai_calls_per_day` (mặc định `100`, có thể hạ xuống `60`).
- **Telegram Bot API (`429`):** Outbox tôn trọng chính xác `parameters.retry_after` từ Telegram, hẹn `next_retry_at` sang lượt chạy sau. Bạn có thể giảm `max_notifications_per_run` / `max_notifications_per_day` trong trang **Cài đặt**.

### 3.2. Nguồn tin lỗi liên tiếp (`consecutive_failures > 0`)
- Mở trang **Nhật ký** hoặc **Nguồn tin** trên Dashboard để xem `last_error` (HTTP 403, 404, timeout, SSRF, XML lỗi).
- Nếu nguồn thay đổi URL feed hoặc bị chặn tạm thời:
  1. Gạt công tắc **tắt nguồn** ngay trên trang **Nguồn tin** (có hiệu lực ở lượt chạy sau).
  2. Khi kiểm tra lại trên máy, chạy:
     ```powershell
     .venv\Scripts\python.exe scripts/check_sources.py --only <source_id>
     ```
  3. Cập nhật `config/sources.yaml` + `docs/SOURCE_AUDIT.md` nếu URL chính thức thay đổi, rồi bật lại.

### 3.3. Lỗi `delivery_unknown` trên Telegram Outbox
- Xảy ra khi `sendMessage` / `sendPhoto` bị timeout hoặc rớt kết nối **sau khi đã gửi request đi** (tin có thể đã tới Telegram nhưng bot không nhận được HTTP 200).
- Để chống spam, hệ thống **tuyệt đối không tự gửi lại** các bản ghi `delivery_unknown`.
- **Cách xử lý:** Mở trang **Nhật ký -> Thông báo Telegram cần xử lý**, kiểm tra thực tế trên nhóm/kênh Telegram của bạn:
  - Nếu tin đã tới Telegram -> bấm đánh dấu `sent` (hoặc `cancelled`) để đóng cảnh báo.
  - Nếu tin chưa tới Telegram -> bấm đặt lại `pending` để lượt chạy kế tiếp gửi bổ sung (hoặc copy đăng thủ công).

### 3.4. Lỗi RLS / Quyền truy cập Dashboard / `version_lock (40001)`
- **Màn hình *"Tài khoản chưa được cấp quyền admin"* hoặc lỗi `42501 / permission denied`**: Tài khoản đã đăng nhập Supabase Auth nhưng chưa có dòng `is_active = true` trong `public.admin_users`. Làm theo [`scripts/setup_admin.md`](../scripts/setup_admin.md).
- **Lỗi xung đột `version_lock` (`40001`):** Khi hai tab Dashboard (hoặc runner + Dashboard) cùng sửa một draft, bản lưu sau sẽ bị từ chối để tránh ghi đè dữ liệu. Bấm **Tải lại** trên chi tiết bản tin rồi nhập lại thay đổi.
- **Không lưu được `verification_status = verified` từ Dashboard:** Trigger `enforce_draft_locks()` chủ động chặn việc tự nâng cấp trạng thái kiểm chứng từ JWT `authenticated`. Chỉ backend pipeline sau khi có `official_primary` hoặc `>= 2` nhóm nguồn độc lập mới được đặt `verified`.

### 3.5. Cảnh báo GitHub Actions tự tắt lịch trên Public Repository sau 60 ngày
- Với repository GitHub **công khai (public)**, nếu không có bất kỳ commit mới nào trong **60 ngày liên tiếp**, GitHub sẽ tự động tạm dừng mọi workflow `schedule` (bao gồm `cron: '7 * * * *'` trong `news_bot.yml`) và gửi email thông báo.
- **Cách xử lý khi thấy bot ngừng chạy mỗi giờ:**
  1. Mở repository trên GitHub Web / Mobile -> tab **Actions**.
  2. Chọn workflow **Hourly News Bot** bên trái.
  3. Nếu thấy banner vàng *"This scheduled workflow is disabled because there hasn't been activity in this repository for at least 60 days"*, bấm **Enable workflow**.
  4. Thực hiện định kỳ 1 commit nhỏ (ví dụ cập nhật audit nguồn hoặc docs mỗi 1–2 tháng) để bộ đếm 60 ngày được làm mới.

---

## 4. Quy trình xoay vòng khóa bảo mật (Key Rotation)

Nên xoay vòng định kỳ mỗi 90 ngày hoặc ngay lập tức khi nghi ngờ lộ khóa:

1. **Xoay vòng `GEMINI_API_KEY`:**
   - Tạo key mới tại Google AI Studio -> cập nhật **GitHub Secret `GEMINI_API_KEY`** -> chạy `news_bot.yml` (`dry_run: true`, `with_ai: true`) xác nhận xanh -> xóa key cũ trên Google AI Studio.
2. **Xoay vòng `TELEGRAM_BOT_TOKEN`:**
   - Nhắn `/revoke` cho `@BotFather` -> lấy token mới -> cập nhật **GitHub Secret `TELEGRAM_BOT_TOKEN`** -> kiểm tra bằng `python scripts/smoke_test.py --send-telegram-test` (local) hoặc chờ lượt `news_bot.yml`.
3. **Xoay vòng `SUPABASE_SERVICE_ROLE_KEY` & `VITE_SUPABASE_ANON_KEY`:**
   - Trong Supabase **Project Settings -> API**, xoay JWT Secret hoặc API Keys mới.
   - Cập nhật **GitHub Secret `SUPABASE_SERVICE_ROLE_KEY`** (cho `news_bot.yml`).
   - Cập nhật **GitHub Variable `VITE_SUPABASE_ANON_KEY`** -> **bắt buộc chạy lại workflow `Deploy Dashboard` (`deploy_dashboard.yml`)** để bundle static mới trên GitHub Pages nhận `VITE_SUPABASE_ANON_KEY` mới.

---

## 5. Bảo trì & Dọn dẹp dữ liệu (Retention Policy)

Cấu hình mặc định trong [`config/settings.yaml`](../config/settings.yaml):
- `drafts_evidence_days: 180`
- `logs_days: 30` (runs & expired AI cache)
- `raw_excerpts_days: 30` (xóa nội dung excerpt cũ nhưng giữ metadata bài viết)
- `images_days: 90` (xóa ảnh PNG cũ trong `news-cards`)
- **Quy tắc bảo vệ:** Mọi draft có trạng thái `approved` hoặc `published_manual` cùng `articles`, `evidence_items` và ảnh PNG liên kết với chúng **được bảo vệ vĩnh viễn**, không bị xóa bởi job retention.

Chạy kiểm tra thử trước khi xóa thật:
```powershell
# Xem trước số lượng bản ghi sẽ dọn (an toàn, không xóa)
.venv\Scripts\python.exe -m economic_wire.main retention --dry-run

# Dọn thật (khi đã set SUPABASE_URL và SUPABASE_SERVICE_ROLE_KEY)
.venv\Scripts\python.exe -m economic_wire.main retention
```
