# Kiến trúc hệ thống — Economic Wire AI

Economic Wire AI được thiết kế theo mô hình **stateless batch runner + persistent PostgreSQL/Storage + static SPA**, chạy hoàn toàn không cần máy chủ riêng (VPS) bật 24/7 và **không có bất kỳ luồng tự động đăng lên X nào**.

---

## 1. Sơ đồ kiến trúc tổng thể

```mermaid
flowchart TD
    S["24 Nguồn tin trong config/sources.yaml<br/>(19 bật / 5 tắt theo SOURCE_AUDIT)"] --> C["GitHub Actions Runner<br/>news_bot.yml (cron 7 * * * *)"]
    C --> G1["SSRF & Policy Guard<br/>(chặn private IP, metadata IP, robots.txt, max bytes)"]
    G1 --> N["Normalize & Dedup 3 lớp<br/>(canonical URL, GUID, hash, RapidFuzz + tách kỳ)"]
    N --> CL["Cross-lingual Event Clustering<br/>(EN/VI + wire syndication + revision v2)"]
    CL --> EV["Evidence Bundle & Baseline Verification<br/>(official_primary / >=2 nhóm độc lập)"]
    EV --> AI["Gemini AI Editor (google-genai)<br/>(prompt editor_v1, ai_cache, quota cap)"]
    AI --> QG["Backend Scoring & Quality Gates<br/>(0-100 điểm, chống bịa số/URL/evidence_id)"]
    QG --> R["Content Generator<br/>(X weighted length <= 280 + Pillow PNG 1200x675)"]
    R --> DB[("Supabase PostgreSQL + Private Storage<br/>(12 bảng RLS + bucket news-cards)")]
    DB --> OB["Telegram Outbox Dispatcher<br/>(atomic lease, 429 retry_after, delivery_unknown)"]
    OB --> TG["Telegram Channel/Chat<br/>(ảnh PNG + nút Mở Dashboard / Xem nguồn)"]
    DB <-->|"Supabase Auth + RLS (is_admin)"| SPA["GitHub Pages Dashboard SPA<br/>(React + TS + Vite, HashRouter, mobile-first)"]
    SPA -->|"Copy bài + Tải PNG + Ghi nhận URL X"| X["Người dùng tự đăng X thủ công 100%"]
```

---

## 2. Các thành phần cốt lõi

### 2.1. Batch Runner (`src/economic_wire/`)
- **`main.py`**: CLI entrypoint hỗ trợ 4 lệnh: `check-config`, `hourly`, `daily-recap`, `retention`. Mọi secret được lọc qua `_SecretRedactingFilter` trước khi ghi log.
- **`config.py`**: Đọc YAML (`config/settings.yaml`, `config/scoring.yaml`, `config/sources.yaml`), ghi đè biến môi trường an toàn bằng `SecretStr`, kiểm tra nghiêm ngặt giá trị boolean và chặn placeholder trước khi chạy production (`validate_production_secrets`).
- **`crawler/` (`ssrf.py`, `rss.py`, `official_api.py`, `gdelt.py`, `permitted_web.py`, `registry.py`)**:
  - Kiểm tra IP công khai ở mọi lần phân giải DNS và từng hop redirect (chặn `127.0.0.1`, `10.0.0.0/8`, `169.254.169.254`, IPv6 link-local/ULA).
  - Tôn trọng `robots.txt`, khóa `content_access` ở mức `metadata_only` cho báo chí/discovery, gửi `If-None-Match` (`ETag`) và `If-Modified-Since` (`Last-Modified`) giữa các lượt chạy nhờ `source_state=source_states`.
  - Cô lập lỗi theo từng nguồn (`SourceCrawlHealth`): một nguồn 429, timeout hoặc XML hỏng không làm sập cả lượt chạy.
- **`pipeline/` (`normalize.py`, `deduplicate.py`, `cluster.py`, `evidence.py`, `score.py`, `quality_gate.py`)**:
  - **Dedup 3 lớp**: Exact canonical URL (chỉ xóa tracking params đã biết như `utm_*`, `fbclid`), `(source_id, source_guid)`, `content_hash`/`title_hash`, và RapidFuzz near-duplicate kèm khóa tách kỳ báo cáo (không gộp CPI tháng 10 với tháng 11).
  - **Clustering & Revision**: Gom bài đa ngôn ngữ EN/VI theo thực thể và khái niệm; gộp tin syndication (`wire:reuters`, `wire:bloomberg`) vào cùng `independent_group_key` để không đếm lặp bản sao; khi số liệu điều chỉnh tạo revision mới (`revision = 2`, `what_changed`) với `draft_id = uuid5(NAMESPACE_URL, idempotency_key)` để không đè `revision = 1`.
  - **Evidence & Quality Gates**: Chỉ `official_primary` (kèm timestamp đáng tin cậy) hoặc `>= 2` nhóm nguồn độc lập đáng tin mới đạt `verified`. Backend tự tính điểm 0–100 (clamp trọng số), kiểm tra mọi `evidence_id`, URL và số liệu trong `key_figures`, chặn `PROMPT_INJECTION_DETECTED`, đồng thời nạp `scoring_thresholds` override từ `app_settings`.
- **`ai/` (`gemini.py`, `schemas.py`, `prompts/editor_v1.txt`)**:
  - Dùng SDK `google-genai` với structured JSON schema (`AIEditorResponseSchema`).
  - Cache phản hồi theo `(evidence_hash, model, prompt_version)` trong bảng `ai_cache`; kiểm soát ngân sách `max_ai_calls_per_run` & `max_ai_calls_per_day`; khi gặp 429 quota sẽ dừng gọi AI và giữ cluster ở trạng thái chờ lượt sau, không bịa tin.
- **`content/` (`x_length.py`, `post.py`, `render.py`, `templates/`)**:
  - Đếm độ dài theo chuẩn weighted X v3 (NFC normalize, mọi URL tính 23 ký tự, khối tiếng Việt `U+1E00..U+1EFF` và emoji/CJK tính 2); tự tách thread 2–4 phần không cắt ngang URL hay số liệu; tách biệt `potential_impact_vi` khỏi bài X công khai.
  - Render ảnh PNG `1200 x 675` bằng Pillow với font OFL tiếng Việt (`assets/fonts/BeVietnamPro-*.ttf`), 5 template (`BREAKING`, `MACRO_DATA`, `MARKET_UPDATE`, `STANDARD_HEADLINE`, `DAILY_RECAP`), không mượn logo báo chí và không vẽ biểu đồ giá giả.
- **`jobs/` (`hourly.py`, `daily_recap.py`, `retention.py`) & `notifications/` (`outbox.py`, `telegram.py`)**:
  - Lần chạy production đầu tiên kích hoạt **bootstrap watermark** (`bootstrap_completed = true`), thu thập cửa sổ 48h mà không spam hàng loạt tin cũ ra Telegram.
  - Outbox sử dụng `dedup_key` duy nhất và RPC `claim_outbox_notifications` (PostgreSQL `FOR UPDATE SKIP LOCKED`), xử lý 429 `retry_after`, đánh dấu `delivery_unknown` nếu timeout sau khi gửi đi để người dùng kiểm tra thủ công thay vì gửi trùng.
  - `daily_recap` tạo tối đa 1 bản tổng hợp mỗi ngày theo giờ `Asia/Ho_Chi_Minh` (mặc định sau 20:00).

---

## 3. Lược đồ CSDL Supabase (`supabase/migrations/`)

| Bảng / Bucket | Mục đích | Cơ chế bảo vệ |
|---|---|---|
| `admin_users` | Danh sách `auth.uid()` được phép vào Dashboard | RLS `public.is_admin()`, user thường không thể tự thêm hoặc tự xóa |
| `sources` | Cấu hình runtime nguồn tin, `etag`, `last_modified`, health | URL/type/tier đọc từ YAML, DB chỉ override `enabled` & state |
| `articles` | Bài viết đã chuẩn hóa & lớp chống trùng lặp | Unique `canonical_url` & `(source_id, source_guid)` |
| `events` & `event_articles` | Cụm sự kiện & liên kết bài chứng cứ | Unique `cluster_key`, theo dõi `latest_revision` & `what_changed` |
| `drafts` | Bản tin biên tập EN/VI, thread, score, evidence, card path | `idempotency_key` unique, `version_lock` (HTTP/SQL `40001`), chặn JWT tự nâng `verified` |
| `ai_cache` | Cache JSON từ Gemini theo `(evidence_hash, model, prompt_version)` | Có `expires_at` (mặc định 30 ngày) |
| `daily_recaps` | Bản tổng kết cuối ngày | Unique `(recap_date, timezone)` |
| `notifications` | Hàng đợi Telegram bền vững (Outbox) | Unique `dedup_key`, atomic lease RPC, trạng thái `delivery_unknown` |
| `runs` | Nhật ký thực thi, lỗi từng nguồn, AI calls | Retention mặc định 30 ngày |
| `app_settings` | Cấu hình động chỉnh từ Dashboard | Check constraint 14 khóa hợp lệ (`scoring_thresholds`, `telegram_enabled`, ...) |
| `audit_logs` | Nhật ký thao tác của admin trên Dashboard | Lưu `actor_id`, hành động duyệt/từ chối/`published_manual` |
| Bucket `news-cards` | Ảnh PNG `1200x675` | `public = false`, tối đa 5 MB, chỉ `image/png`, xem qua signed URL |

---

## 4. Ranh giới bảo mật & Vận hành thủ công

1. **Tách biệt khóa truy cập**: `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN` chỉ tồn tại trong GitHub Actions runner (`secrets.*`). Frontend SPA trên GitHub Pages chỉ dùng `VITE_SUPABASE_URL` và `VITE_SUPABASE_ANON_KEY`, kiểm chứng tự động qua `npm run check:secrets` trước mọi lần deploy.
2. **Default-deny RLS**: Không có dữ liệu nào đọc/ghi được từ `anon` hoặc user không nằm trong `public.admin_users`.
3. **Không tự nâng `verification_status`**: Trigger `public.enforce_draft_locks()` trên PostgreSQL và `revalidate_edited_draft()` ở backend chặn tài khoản Dashboard tự nâng trạng thái bản tin chưa kiểm chứng lên `verified`.
4. **Đăng X thủ công 100%**: Hệ thống tuyệt đối không dùng X API, cookie, `tweepy`, `playwright` hay `selenium`.
