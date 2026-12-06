# Economic Wire AI

Hệ thống thu thập, kiểm chứng chéo, biên tập bằng Gemini AI, render thẻ tin `1200x675` và đóng gói tin tức kinh tế Việt Nam & quốc tế sẵn sàng **đăng X (Twitter) 100% thủ công**.

- **Không cần VPS 24/7:** Batch runner chạy theo giờ trên GitHub Actions (`7 * * * *` UTC), lưu trữ trên Supabase PostgreSQL + Private Storage, giao diện quản trị mobile-first trên GitHub Pages.
- **Tuyệt đối không tự động đăng X:** Không dùng X API, không cookie, không Playwright/Selenium. Bạn tự review, sao chép bài (EN / VI / Song ngữ / Thread), tải ảnh PNG và bấm đánh dấu đã đăng thủ công.
- **Kiểm chứng nghiêm ngặt & chống bịa số:** Tin chỉ đạt `verified` khi đến từ nguồn chính thống (`official_primary` có timestamp đáng tin) hoặc được `>= 2` nhóm nguồn độc lập xác nhận (bản sao Reuters trên Google News/GDELT/báo khác được gộp chung 1 nhóm, không đếm trùng).

---

## Kiến trúc & Luồng hoạt động

```text
24 Nguồn tin (19 bật / 5 tắt)
  └─> SSRF Guard & Crawler (ETag/Last-Modified, robots.txt, cô lập lỗi)
        └─> Normalize & Dedup 3 lớp (tracking URL, GUID, hash, tách kỳ CPI/GDP)
              └─> Cross-lingual Clustering & Revisions (revision=2, what_changed)
                    └─> Evidence Bundle & Gemini AI (cache + quota guard)
                          └─> Scoring 0-100 & Quality Gates (anti-hallucination)
                                └─> X Post (<=280 weighted) + Pillow PNG (1200x675)
                                      ├─> Supabase PostgreSQL + Private Bucket (RLS)
                                      ├─> Telegram Outbox (atomic lease, 429, delivery_unknown)
                                      └─> Dashboard SPA (GitHub Pages, thao tác điện thoại)
```

Xem sơ đồ Mermaid và chi tiết kỹ thuật tại [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Trạng thái 24 Nguồn tin (Live Source Audit)

Theo kết quả chạy thực tế `scripts/check_sources.py` tại [`docs/SOURCE_AUDIT.md`](docs/SOURCE_AUDIT.md):
- **19 nguồn đạt (`enabled: true`, `audit_status: passed`):** `fed_press`, `fed_monetary`, `bea_news`, `us_treasury`, `ecb_press`, `boe_news`, `worldbank_news`, `eurostat_news`, `bis_press`, `boj_whatsnew`, `cnbc_economy`, `cnbc_markets`, `reuters_gnews` (discovery), `bloomberg_gnews` (discovery), `vnexpress_kinhdoanh`, `vneconomy_news`, `nso_vietnam`, `sbv_vietnam`, `gnews_vn_macro` (discovery).
- **5 nguồn tắt mặc định (`enabled: false`, `audit_status: failed`):**
  - `bls_news`: `HTTP 403 Access Denied` (WAF chặn bot, không giả mạo trình duyệt).
  - `imf_news`: `HTTP 404 Blob not found`.
  - `oecd_news`: `HTTP 403` Cloudflare Managed Challenge (không vượt anti-bot challenge).
  - `investing_news`: Phân giải DNS về `127.0.0.1` trên môi trường audit -> bị SSRF Guard chặn.
  - `gdelt_macro`: Thường xuyên `HTTP 429` / `RemoteProtocolError` / `ReadTimeout`.

---

## Triển khai nhanh trên Điện thoại / GitHub Web

Thực hiện đầy đủ theo [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md):

1. **Tạo Supabase & chạy SQL:** Tạo project miễn phí trên Supabase, chạy [`supabase/migrations/001_initial_schema.sql`](supabase/migrations/001_initial_schema.sql) rồi [`supabase/migrations/002_rls_and_storage.sql`](supabase/migrations/002_rls_and_storage.sql) trong SQL Editor.
2. **Tạo Admin Dashboard:** Làm theo [`scripts/setup_admin.md`](scripts/setup_admin.md) (tắt public signup, tạo user trong Supabase Auth, thêm vào `public.admin_users`).
3. **Điền GitHub Secrets & Variables** (*Settings -> Secrets and variables -> Actions*):
   - **Secrets (bắt buộc bảo mật):** `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
   - **Variables:** `GEMINI_MODEL` (vd `gemini-3.5-flash-lite`), `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, `VITE_BASE_PATH` (tùy chọn, mặc định `/<ten-repo>/`), `DASHBOARD_URL`, `TELEGRAM_ENABLED` (`false` khi mới dựng), `TIMEZONE` (`Asia/Ho_Chi_Minh`), `DEFAULT_POST_LANGUAGE` (`en`).
4. **Bật GitHub Pages:** *Settings -> Pages -> Source: GitHub Actions*, sau đó chạy workflow **Deploy Dashboard** (`deploy_dashboard.yml`).
5. **Chạy thử & Bootstrap:** Vào *Actions -> Hourly News Bot -> Run workflow*:
   - Chạy thử `dry_run: true`, `with_ai: false` để xem artifact preview `dry_run_output/`.
   - Giữ `TELEGRAM_ENABLED=false`, chạy `dry_run: false` 1 lần để hoàn tất bootstrap watermark 48h.
   - Bật `telegram_enabled` trong trang **Cài đặt** trên Dashboard khi sẵn sàng nhận tin Telegram.

> **Lưu ý GitHub Public Repo:** Nếu repo công khai không có commit mới trong **60 ngày**, GitHub sẽ tự tắt lịch `cron: '7 * * * *'`. Khi cần, vào tab *Actions -> Hourly News Bot -> Enable workflow* (xem thêm [`docs/OPERATIONS.md`](docs/OPERATIONS.md)).

---

## Lệnh CLI & Kiểm thử cục bộ

### Backend Python (`.venv\Scripts\python.exe` trên Windows)

| Lệnh | Tác dụng |
|---|---|
| `python -m economic_wire.main check-config --dry-run` | Kiểm tra file YAML & in cấu hình đã che secrets |
| `python -m economic_wire.main hourly --dry-run` | Chạy pipeline dry-run (không ghi DB, không gửi Telegram, không gọi AI) |
| `python -m economic_wire.main hourly --dry-run --with-ai` | Chạy dry-run có gọi Gemini AI (opt-in) |
| `python -m economic_wire.main daily-recap --dry-run --force` | Chạy thử tổng hợp cuối ngày bỏ qua cổng giờ 20:00 VN |
| `python -m economic_wire.main retention --dry-run` | Quét xem trước dữ liệu đủ điều kiện dọn dẹp |
| `python scripts/check_sources.py` | Kiểm tra sống HTTP / `robots.txt` / parser các nguồn trong `config/sources.yaml` |
| `python scripts/smoke_test.py` | Smoke test offline mặc định (thêm `--live-gemini`, `--live-supabase`, `--send-telegram-test` để test thật) |
| `python -m ruff check src scripts tests` | Kiểm tra lint Python |
| `python -m mypy src scripts` | Kiểm tra type strict bằng mypy |
| `python -m pytest -v` | Chạy toàn bộ unit tests + 23 kịch bản Acceptance Tests (`tests/integration/test_acceptance_suite.py`) |

### Dashboard SPA (`dashboard/`)

```powershell
cd dashboard
npm ci
npx tsc --noEmit
npm run test
npm run build
npm run check:secrets
```

---

## Tài liệu liên quan

- [`docs/SPEC.md`](docs/SPEC.md) — Đặc tả kỹ thuật & 23 kịch bản Acceptance Tests (Mục 16)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Sơ đồ Mermaid & kiến trúc chi tiết
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — Hướng dẫn triển khai từng bước
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — Sổ tay vận hành, xử lý 429/`delivery_unknown`/RLS & xoay vòng key
- [`docs/SOURCE_AUDIT.md`](docs/SOURCE_AUDIT.md) — Báo cáo kiểm tra thực tế 24 nguồn tin
- [`scripts/setup_admin.md`](scripts/setup_admin.md) — Tạo tài khoản admin trong Supabase Auth
