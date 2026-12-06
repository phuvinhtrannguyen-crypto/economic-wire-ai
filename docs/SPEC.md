# MASTER PROMPT — ECONOMIC WIRE AI (Full Binding Specification)

## 1. Vai trò và mục tiêu
Hệ thống thu thập, kiểm chứng, biên tập và đóng gói tin kinh tế thành nội dung sẵn sàng đăng X thủ công, mang tên **Economic Wire AI** (tên thương hiệu cấu hình được).
Chạy không cần PC bật liên tục, ưu tiên dịch vụ miễn phí trong hạn mức, dùng GitHub Actions thu thập tin **mỗi 1 giờ**, lưu lịch sử bền vững trên Supabase, gửi thành phẩm qua Telegram và cung cấp dashboard web tối ưu cho điện thoại trên GitHub Pages.

**Ràng buộc bắt buộc:**
- Không xây dựng bất kỳ luồng tự động đăng X nào. Không dùng X API, cookie, Selenium, Playwright hay browser automation để đăng X. Không yêu cầu tài khoản hoặc token X. Người dùng tự sao chép nội dung, tải ảnh và đăng trên X.
- Không tự bịa số liệu, trích dẫn, thời gian, nguồn hoặc giá thị trường. Không biến suy đoán thành sự kiện đã xác nhận.
- Không vượt paywall, CAPTCHA hoặc hạn chế truy cập; chỉ dùng nguồn công khai hoặc nguồn có quyền sử dụng phù hợp. Tuân thủ điều khoản nguồn, `robots.txt` đối với crawler web, giới hạn tần suất và bản quyền. Không sao chép nguyên bài báo, không lấy ảnh báo chí chưa được cấp phép.
- Không yêu cầu VPS hoặc dịch vụ trả phí để chạy MVP. Ghi rõ mọi giới hạn và không tự mua dịch vụ.
- Không giả lập thành công, không dùng dữ liệu demo như tin thật, không tuyên bố đã triển khai production nếu chưa có credentials hoặc chưa test.
- Mặc định chỉ gửi bản tin thực tế khi đã bật notification (`TELEGRAM_ENABLED`) và cấu hình người nhận hợp lệ. Chạy thử phải dùng dry-run.

## 2. Cấu hình mặc định (cho phép sửa qua config / app_settings)
- Tên: `Economic Wire AI`
- Lịch thu thập: Mỗi giờ, phút 07, UTC (`7 * * * *`)
- Múi giờ hiển thị: `Asia/Ho_Chi_Minh`
- Phạm vi: Kinh tế quốc tế và Việt Nam, ưu tiên vĩ mô, FED, CPI, việc làm, GDP, tỷ giá, vàng, chứng khoán, crypto có tác động kinh tế
- Ngôn ngữ bài X: Tiếng Anh mặc định; hỗ trợ tiếng Việt và song ngữ dưới dạng lựa chọn riêng
- Ngôn ngữ dashboard và ghi chú nội bộ: Tiếng Việt
- Số nguồn mục tiêu: 20–30 nguồn được kiểm tra; chấp nhận ít hơn khi MVP nếu không có đủ nguồn hợp lệ
- Số tin gửi Telegram: Tối đa 5 tin/lượt, 10 tin/ngày (cấu hình được); vẫn lưu các tin hợp lệ còn lại vào dashboard
- Cửa sổ tin mới: 48 giờ, có overlap để bù lịch chạy trễ; lần đầu không gửi hàng loạt tin lịch sử (bootstrap watermark)
- AI: Gemini API qua Google Gen AI SDK (`google-genai`); model ID cấu hình bằng biến môi trường `GEMINI_MODEL`, không hardcode model chưa xác minh
- CSDL: Supabase PostgreSQL + private Storage
- Ảnh: PNG tự render bằng Pillow, `1200 x 675`, template nhận diện thương hiệu
- Hosting web: GitHub Pages, frontend tĩnh React + TypeScript + Vite (`HashRouter`), Supabase Auth + RLS
- Đăng X: 100% thủ công

## 3. Kiến trúc
GitHub Actions (`hourly`, `daily_recap` bên trong hourly hoặc lệnh riêng) là batch runner stateless; mọi state nằm ở Supabase PostgreSQL + private Storage. GitHub Pages chỉ phục vụ static SPA; không chạy backend Python/FastAPI; không lưu secret; không dùng webhook Telegram cần server 24/7 trong MVP (các nút Telegram chỉ mở dashboard hoặc URL nguồn).

## 4. Công nghệ và cấu trúc repository
Python 3.12, `httpx`, `feedparser`, `pydantic`, `rapidfuzz`, `trafilatura` (chỉ cho web được phép), `google-genai`, `supabase`, `Pillow`, `PyYAML`, `pytest`; frontend React + TypeScript + Vite, `@supabase/supabase-js`.

Cấu trúc chuẩn:
```text
economic-wire-ai/
├── .github/workflows/
│   ├── news_bot.yml
│   ├── ci.yml
│   └── deploy_dashboard.yml
├── config/
│   ├── sources.yaml
│   ├── settings.yaml
│   └── scoring.yaml
├── src/economic_wire/
│   ├── main.py
│   ├── config.py
│   ├── models.py
│   ├── crawler/{rss,official_api,gdelt,permitted_web,registry,ssrf}.py
│   ├── pipeline/{normalize,deduplicate,cluster,evidence,score,quality_gate}.py
│   ├── ai/{gemini,schemas}.py + prompts/
│   ├── content/{x_length,post,render}.py + templates/
│   ├── storage/repository.py
│   ├── notifications/{telegram,outbox}.py
│   └── jobs/{hourly,daily_recap,retention}.py
├── dashboard/
├── supabase/migrations/
├── assets/fonts/
├── tests/{fixtures,unit,integration}/
├── scripts/{check_sources.py,smoke_test.py,setup_admin.md}
├── docs/{SPEC.md,IMPLEMENTATION_PLAN.md,ARCHITECTURE.md,DEPLOYMENT.md,SOURCE_AUDIT.md,OPERATIONS.md}
├── pyproject.toml
├── requirements.lock
├── .env.example
├── .gitignore
└── README.md
```

## 5. News Crawler
- **Nguồn ứng viên (cần chạy `scripts/check_sources.py` kiểm tra thật, ghi vào `docs/SOURCE_AUDIT.md`, tắt mặc định nguồn lỗi):**
  Federal Reserve (`https://www.federalreserve.gov/feeds/feeds.htm`), BLS (`https://www.bls.gov/`), BEA (`https://www.bea.gov/`), US Treasury (`https://home.treasury.gov/`), ECB (`https://www.ecb.europa.eu/home/html/rss.en.html`), Bank of England (`https://www.bankofengland.co.uk/`), IMF (`https://www.imf.org/`), World Bank (`https://www.worldbank.org/`), OECD (`https://www.oecd.org/`), Eurostat (`https://ec.europa.eu/eurostat/`), BIS (`https://www.bis.org/`), CNBC (`https://www.cnbc.com/`), Reuters / Bloomberg qua Google News RSS (discovery only), Investing.com (`https://www.investing.com/`), VnExpress (`https://vnexpress.net/rss`), VnEconomy (`https://vneconomy.vn/`), Cục Thống kê Việt Nam (`https://www.nso.gov.vn/`), Ngân hàng Nhà nước Việt Nam (`https://www.sbv.gov.vn/`), GDELT (`https://www.gdeltproject.org/`), Google News RSS (discovery only), có thể bổ sung BOJ/NSO/báo hợp lệ nếu pass audit. Không dùng Google News và GDELT như 2 nguồn độc lập nếu cùng trỏ về 1 bài.
- **Registry (`sources.yaml`):** `id`, `name`, `type`, `url`, `language`, `region`, `topics`, `trust_tier`, `enabled`, `max_items_per_run`, `rate_limit`, `content_access` (`metadata_only` | `permitted_excerpt` | `permitted_fulltext`), `attribution`, `notes`. Hỗ trợ DB override `enabled` từ Supabase.
- **Fetching:** song song có semaphore, rate limit theo host, timeout, retry exponential backoff + jitter, tôn trọng `Retry-After` và HTTP 429, không retry vô hạn. Dùng `ETag` / `Last-Modified` lưu DB. Quét overlap 48h. Chuẩn hóa canonical URL (chỉ bỏ tracking params đã biết, giữ query có nghĩa; không decode Google News bằng trick). Phân biệt `published_at`, `updated_at`, `fetched_at`, `event_at` (UTC); không có ngày đáng tin cậy -> `needs_review`.
- **SSRF & Security:** chỉ HTTP(S), kiểm tra hostname, chặn localhost/private/link-local/metadata IP ở mọi DNS resolution & mỗi redirect hop, giới hạn kích thước response & số redirect, không thực thi JS/HTML, làm sạch HTML, giới hạn độ dài input, chống prompt injection.

## 6. Deduplication và Event Clustering
3 lớp:
1. Exact: canonical URL, `source_guid`, hash nội dung/tiêu đề chuẩn hóa; unique constraints + idempotent upsert.
2. Near-duplicate: RapidFuzz trên title đã chuẩn hóa + time window + topic + entity; **không gộp khi khác ngày/kỳ số liệu** (e.g. CPI tháng 10 vs CPI tháng 11).
3. Cross-lingual Event Clustering: entity, event type, region, reporting period; candidate blocking trước khi gọi AI. Gom tất cả bài hỗ trợ vào 1 event; phân biệt `origin_publisher` và bài syndication (`independent_group_key`); không tính bản sao Reuters ở nhiều site là xác nhận độc lập. Nếu có diễn biến mới/số liệu điều chỉnh -> tạo revision + `what_changed`, không tự sửa bài X đã đăng.

## 7. Evidence, xác minh và AI Editor
- Nguồn chính thức (`official_primary`) tự xác nhận nội dung chính cơ quan đó công bố. Tin khác cần >= 2 nhóm nguồn độc lập đáng tin hỗ trợ cùng claim quan trọng mới đạt `verified`.
- RSS title/snippet thiếu số liệu, tin đồn, mâu thuẫn hoặc thiếu thời gian -> `needs_review` / `conflicting`.
- Lưu evidence chi tiết cho từng claim (`article_id`, `url`, `excerpt`, `published_at`, `source_type`). Phân biệt actual / forecast / previous, unit, period, seasonal adjustment, % vs percentage points/bps.
- Prompt versioned trong `src/economic_wire/ai/prompts/`. Structured output Pydantic exact schema:
  `headline_en`, `headline_vi`, `summary_vi`, `topic` (`monetary_policy | inflation | jobs | gdp | fx | gold | equities | crypto | trade | corporate | other`), `event_at`, `verification_status` (`verified | needs_review | conflicting | unverified`), `claims` (`[{text, evidence_ids, kind: fact|reported|forecast}]`), `key_figures` (`[{label, value, unit, period, evidence_ids}]`), `potential_impact_vi`, `risk_flags`, `importance_components` (`{economic_impact, timeliness, audience_relevance, novelty}`), `post_en`, `post_vi`, `thread_en`, `thread_vi`, `card_headline`, `card_metric`, `what_changed`.
- Validate server-side: reject unknown `evidence_id`, URL bịa, số liệu không có trong evidence, enum sai, JSON lỗi (retry có giới hạn -> `needs_review`). Không truyền secrets/DB/Telegram token cho model.
- Gemini budget: cache theo `evidence_hash + model + prompt_version`, giới hạn `MAX_AI_CALLS_PER_RUN` & `MAX_AI_CALLS_PER_DAY`, xử lý 429 backoff -> queue pending cho lượt sau. `MockAIAdapter` chỉ dành cho unit test.

## 8. Scoring & Quality Gates (Thang 100)
Backend tính và clamp từ config:
- Economic/market impact: max 30
- Reliability & evidence: max 30
- Timeliness: max 20
- Audience relevance: max 10
- Novelty: max 10
Ngưỡng: 90–100 breaking/priority (chỉ khi `verified` và không có blocking flags); 70–89 standard (đủ điều kiện Telegram nếu `verified` & còn quota); 50–69 lưu dashboard + cân nhắc daily recap; <50 filtered/metadata-only.
`needs_review`, `conflicting`, `unverified` tuyệt đối không tự gửi như tin `verified`. Sửa draft trên dashboard phải chạy lại quality gates & không tự nâng `verification_status`.

## 9. Content Generator (X Post + Pillow PNG)
- **X Post:** EN mặc định, hỗ trợ VI và song ngữ; weighted length <= 280 theo chuẩn X (`twitter-text` v3: URL=23, Unicode `U+1E00..U+1EFF` tiếng Việt & emoji/CJK weight=2, NFC normalized); vượt 280 -> tạo thread 2–4 phần, không cắt ngang URL/số liệu; tách ghi chú phân tích nội bộ; nhãn `BREAKING` chỉ khi mới + `verified` + điểm >= 90; không clickbait/hashtag spam/lệnh mua-bán.
- **Pillow PNG (`1200 x 675`):** dark navy `#0B1220`, trắng, cyan, đỏ/cam khẩn, xanh/đỏ số liệu. 5 templates: `BREAKING`, `MACRO_DATA`, `MARKET_UPDATE`, `STANDARD_HEADLINE`, `DAILY_RECAP`. Không mượn logo báo chí, không vẽ chart giá giả khi thiếu series dữ liệu thật đã xác minh. Bundled font tiếng Việt OFL trong `assets/fonts/`, wrap/measure không overflow, sinh `alt_text`, lưu private Supabase Storage theo `draft_id/revision`.

## 10. Supabase Schema & Bảo mật
- Tables: `admin_users`, `sources`, `articles`, `events`, `event_articles`, `drafts` (kèm `version_lock`), `ai_cache`, `notifications`, `runs`, `app_settings`, `daily_recaps`, `audit_logs`.
- Draft workflow: `new -> needs_review / ready -> approved / rejected -> published_manual`, hỗ trợ `archived`. `published_manual` chỉ set bởi admin trên dashboard, kèm URL X tùy chọn.
- RLS: default deny dựa trên `auth.uid()` và `admin_users` (không cho user tự nâng quyền). Private bucket `news-cards`, signed URL thời hạn ngắn + refresh. Frontend chỉ nhận `VITE_SUPABASE_URL` và `VITE_SUPABASE_ANON_KEY`. Runner dùng `SUPABASE_SERVICE_ROLE_KEY` server-only. Retention mặc định: drafts/evidence 180d, logs/excerpts 30d, images 90d (bảo vệ bằng chứng của draft đã duyệt), có dry-run.

## 11. Telegram Bot
Outgoing only. Env: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ENABLED` (default false). Gửi ảnh PNG + caption hoặc tách text nếu vượt giới hạn caption (1024 chars). Inline URL buttons: `Mở bản tin trên Dashboard` và `Xem nguồn` (URL thật). Outbox persistent với `dedup_key` + atomic claim/lease, xử lý 429 `retry_after`, timeout sau khi gửi có thể đã thành công -> `delivery_unknown`. Không gửi báo cáo "không có tin" mỗi giờ. Daily recap tối đa 1 lần/ngày sau 20:00 VN.

## 12. Dashboard — Mobile-First (React + TS + Vite + GitHub Pages)
Dark navy, Tiếng Việt, thao tác một tay Android, `HashRouter`, Supabase Auth. 6 màn hình: **Tổng quan**, **Hộp tin**, **Chi tiết** (preview PNG + signed URL refresh, EN/VI/thread, edit + optimistic concurrency `version_lock`, live X weighted counter, claims/evidence/revisions, copy/download PNG/copy alt text/approve/reject/published_manual), **Nguồn tin**, **Cài đặt** (hiệu lực lần chạy sau), **Nhật ký** (runs, lỗi nguồn, quota, `delivery_unknown`). Không chứa secrets trong `dist/`, escape XSS, contrast/a11y tốt.

## 13. GitHub Actions & CI/CD
- `news_bot.yml`: cron `7 * * * *`, `workflow_dispatch` (`dry_run` default `true`), `concurrency: economic-wire-hourly` (`cancel-in-progress: false`), timeout 20m.
- `ci.yml`: ruff, mypy, pytest offline, frontend vitest + vite build + secret scan trên `dist/`.
- `deploy_dashboard.yml`: GitHub Pages official actions (`pages: write`, `id-token: write`).

## 14–16. Chi phí, Docs & 23 Acceptance Tests Bắt buộc
- README Tiếng Việt từng bước thân thiện mobile/GitHub web, `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md`, `docs/SOURCE_AUDIT.md`, `docs/OPERATIONS.md`, `scripts/setup_admin.md`, `scripts/smoke_test.py`.
- Toàn bộ 23 kịch bản Acceptance Tests trong Mục 16 phải được hiện thực hóa và chạy pass trong suite kiểm thử tự động.
