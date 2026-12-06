# Economic Wire AI — Live Source Audit Report

**Thời điểm kiểm tra (UTC):** `2026-12-06T11:29Z`  
**Công cụ chạy thực tế:** `.venv\Scripts\python.exe scripts/check_sources.py`  
**User-Agent kiểm tra:** `EconomicWireAI/0.1 (+https://github.com/economic-wire-ai)`  
**Tổng kết:** **24 nguồn ứng viên** trong [`config/sources.yaml`](../config/sources.yaml) — **19 nguồn đạt (enabled: `true`, `audit_status: passed`)**, **5 nguồn lỗi (enabled: `false`, `audit_status: failed`)**.

---

## 1. Bảng kết quả kiểm tra thực tế (24 nguồn)

| ID | Tên nguồn | Loại | HTTP | MIME / Content-Type | `robots.txt` | Số item | Tin mới nhất (UTC) | Latency (ms) | Trạng thái (`enabled`) | Ghi chú ToS / Robots / Lý do |
|---|---|---|---|---|---|---:|---|---:|---|---|
| `fed_press` | Federal Reserve — All Press Releases | `rss` | 200 | `text/xml` | `404` HTML (error decode fail) | 20 | `2026-12-04T21:30:00Z` | 567.1 | `passed` (`true`) | Feed RSS chính thức liệt kê trên `federalreserve.gov/feeds/feeds.htm`; có `ETag` & `Last-Modified`. |
| `fed_monetary` | Federal Reserve — Monetary Policy Releases | `rss` | 200 | `text/xml` | `404` HTML (error decode fail) | 15 | `2026-11-24T19:00:00Z` | 185.4 | `passed` (`true`) | Feed FOMC chính thức trên `federalreserve.gov/feeds/feeds.htm`; có `ETag` & `Last-Modified`. |
| `bls_news` | U.S. Bureau of Labor Statistics (BLS) | `rss` | 403 | `text/html` | `403` (fail-closed) | 0 | `-` | 169.6 | `failed` (`false`) | Bị WAF trả `HTTP 403 Access Denied` ở cả `bls_latest.rss` và `bls/newsrels.htm`; tắt mặc định. |
| `bea_news` | U.S. Bureau of Economic Analysis (BEA) | `rss` | 200 | `text/xml` | Disallowed (`/`) | 25 | `2026-12-02T13:30:00Z` | 3430.1 | `passed` (`true`) | Feed RSS công khai chính thức của BEA; lưu ý `apps.bea.gov/robots.txt` chặn `/` và không liệt kê ngoại lệ `/rss/`. |
| `us_treasury` | U.S. Department of the Treasury | `permitted_web` | 200 | `text/html; charset=utf-8` | Allowed (`true`) | 10 | `2026-12-04T21:00:00Z` | 855.7 | `passed` (`true`) | `robots.txt` cho phép; chỉ lấy metadata link/tiêu đề/ngày (`metadata_only`), có `ETag` & `Last-Modified`. |
| `ecb_press` | European Central Bank (ECB) | `rss` | 200 | `application/rss+xml` | Allowed (`true`) | 15 | `2026-12-04T13:00:00Z` | 1241.1 | `passed` (`true`) | Feed chính thức từ `ecb.europa.eu/home/html/rss.en.html`, `robots.txt` cho phép, có `ETag`. |
| `boe_news` | Bank of England (BoE) | `rss` | 200 | `text/xml; charset=utf-8` | Allowed (`true`) | 25 | `2026-12-04T12:00:00Z` | 188.4 | `passed` (`true`) | Feed RSS chính thức ổn định, latency thấp, `robots.txt` cho phép. |
| `imf_news` | International Monetary Fund (IMF) | `rss` | 404 | `application/json` | Allowed (`true`) | 0 | `-` | 727.5 | `failed` (`false`) | `HTTP 404` (`{"error":"Blob not found"}`); kiểm tra `imf.org/en/News` không thấy link RSS công khai; giữ tắt. |
| `worldbank_news` | World Bank — News & Press Releases | `official_api` | 200 | `text/plain; charset=utf-8` | `robots.txt` decode err | 25 | `2027-04-08T23:00:00Z` | 1227.3 | `passed` (`true`) | JSON API v2 hợp lệ; lưu ý `lnchdt` của World Bank chứa lịch phát hành tương lai (vd `2027-04-08`). |
| `oecd_news` | OECD Newsroom | `rss` | 403 | `text/html; charset=UTF-8` | Allowed (`true`) | 0 | `-` | 265.2 | `failed` (`false`) | Trả `HTTP 403` Cloudflare Managed Challenge (`cf-mitigated: challenge`) và `DecodingError`; không vượt challenge, giữ tắt. |
| `eurostat_news` | Eurostat — News Releases | `rss` | 200 | `application/xml` | Allowed (`true`) | 25 | `2026-12-06T11:00:00Z` | 1107.9 | `passed` (`true`) | Feed cập nhật thống kê EU hoạt động tốt, `robots.txt` cho phép. |
| `bis_press` | Bank for International Settlements (BIS) | `rss` | 200 | `application/rss+xml; charset=utf-8` | Allowed (`true`) | 4 | `2026-12-03T00:00:00Z` | 709.0 | `passed` (`true`) | Feed chính thức hợp lệ, `robots.txt` cho phép, hỗ trợ `ETag` & `Last-Modified`. |
| `boj_whatsnew` | Bank of Japan (BoJ) — What's New | `rss` | 200 | `application/xml;charset=UTF-8` | Allowed (`true`) | 25 | `2026-12-04T07:00:00Z` | 2688.7 | `passed` (`true`) | Feed RSS chính thức hoạt động ổn định, `robots.txt` cho phép. |
| `cnbc_economy` | CNBC — Economy | `rss` | 200 | `application/xml` | Disallowed (`search.cnbc.com`) | 25 | `2026-12-05T13:00:01Z` | 1190.7 | `passed` (`true`) | RSS công khai hợp lệ; `metadata_only`, tuyệt đối không scrape trang bài viết CNBC. |
| `cnbc_markets` | CNBC — Finance & Markets | `rss` | 200 | `application/xml` | Disallowed (`search.cnbc.com`) | 25 | `2026-12-05T16:58:33Z` | 589.2 | `passed` (`true`) | RSS công khai hợp lệ; `metadata_only`, tuyệt đối không scrape trang bài viết CNBC. |
| `reuters_gnews` | Reuters Macro via Google News RSS | `rss` | 200 | `application/xml; charset=utf-8` | Disallowed (`/rss/search`) | 25 | `2026-12-04T23:14:26Z` | 1205.9 | `passed` (`true`) | `discovery_only` + `metadata_only`; đọc `origin_publisher` từ `<source>`, không decode URL Google News, không scrape Reuters. |
| `bloomberg_gnews` | Bloomberg Macro via Google News RSS | `rss` | 200 | `application/xml; charset=utf-8` | Disallowed (`/rss/search`) | 25 | `2026-12-05T21:00:00Z` | 730.3 | `passed` (`true`) | `discovery_only` + `metadata_only`; không decode URL Google News, không vượt paywall Bloomberg. |
| `investing_news` | Investing.com — Economic News | `rss` | `-` | `-` | Blocked (SSRF `127.0.0.1`) | 0 | `-` | 1.4 | `failed` (`false`) | `www.investing.com` phân giải ra `127.0.0.1` trên máy kiểm tra → bị bộ lọc SSRF chặn ngay; giữ tắt. |
| `vnexpress_kinhdoanh` | VnExpress — Kinh doanh | `rss` | 200 | `application/xml; charset=utf-8` | Allowed (`true`) | 25 | `2026-12-06T08:58:30Z` | 122.8 | `passed` (`true`) | Feed công khai liệt kê trên `vnexpress.net/rss`, latency rất thấp, `metadata_only`. |
| `vneconomy_news` | VnEconomy — Kinh tế Việt Nam | `rss` | 200 | `application/rss+xml; charset=utf-8` | Allowed (`true`) | 25 | `2026-12-06T04:16:53Z` | 304.5 | `passed` (`true`) | Feed RSS công khai UTF-8 hợp lệ, `robots.txt` cho phép, `metadata_only`. |
| `nso_vietnam` | Cục Thống kê Việt Nam (NSO/GSO) | `permitted_web` | 200 | `text/html; charset=UTF-8` | Allowed (`true`) | 15 | `2026-12-03T00:00:00Z` | 2195.0 | `passed` (`true`) | `robots.txt` cho phép; tách được link CPI/GDP chính thức theo chế độ `metadata_only`. |
| `sbv_vietnam` | Ngân hàng Nhà nước Việt Nam (SBV) | `permitted_web` | 200 | `text/html;charset=UTF-8` | Allowed (`true`) | 15 | `2026-12-02T00:00:00Z` | 41031.5 | `passed` (`true`) | Redirect tới `sbv.gov.vn/vi/trang-chu`, `robots.txt` cho phép, tách được thông cáo NHNN; lưu ý độ trễ cao (~41s). |
| `gdelt_macro` | GDELT DOC 2.0 API — Global Macro | `gdelt` | `-` | `-` | Allowed (`true`) | 0 | `-` | 7594.1 | `failed` (`false`) | Lỗi `RemoteProtocolError: Server disconnected` (các lần thử trước gặp `HTTP 429` giới hạn 1 req/5s và `ReadTimeout`); tắt mặc định. |
| `gnews_vn_macro` | Google News RSS — Kinh tế & Vĩ mô Việt Nam | `rss` | 200 | `application/xml; charset=utf-8` | Disallowed (`/rss/search`) | 25 | `2026-12-06T11:21:00Z` | 1117.0 | `passed` (`true`) | `discovery_only` + `metadata_only`; dùng để phát hiện tiêu đề vĩ mô VN, không tính là xác nhận độc lập nếu trùng URL gốc. |

---

## 2. Chi tiết lý do tắt 5 nguồn không đạt

1. **`bls_news` (`https://www.bls.gov/feed/bls_latest.rss`)**: Trả `HTTP 403 Access Denied` (`text/html`) cho cả feed RSS lẫn trang `bls/newsrels.htm` và `robots.txt`. Không sử dụng header giả mạo trình duyệt hay vượt WAF; tắt mặc định.
2. **`imf_news` (`https://www.imf.org/en/News/RSS`)**: Trả `HTTP 404` (`{"error":"Blob not found"}`). Kiểm tra trang chính thức `https://www.imf.org/en/News` không thấy công bố liên kết RSS mới; tắt mặc định.
3. **`oecd_news` (`https://www.oecd.org/newsroom/index.xml`)**: Trả `HTTP 403` với header `cf-mitigated: challenge` (Cloudflare Managed Challenge) và gây `DecodingError` khi giải nén; giữ tắt theo đúng nguyên tắc không vượt anti-bot challenge.
4. **`investing_news` (`https://www.investing.com/rss/news_25.rss`)**: Tên miền `www.investing.com` phân giải về `127.0.0.1` trong môi trường kiểm tra, bị chặn bởi cơ chế chống SSRF (`SSRFBlockedError`); giữ tắt.
5. **`gdelt_macro` (`https://api.gdeltproject.org/api/v2/doc/doc?...`)**: Gặp `RemoteProtocolError: Server disconnected without sending a response` (và `HTTP 429` / `ReadTimeout` ở các lượt kiểm tra trước đó từ IP hiện tại). Tắt mặc định để đảm bảo ổn định batch chạy theo giờ; có thể bật lại qua Supabase/YAML sau khi xác minh hạn mức IP của runner GitHub Actions.

---

## 3. Lưu ý vận hành & tuân thủ ToS / bản quyền

- **Bảo vệ bản quyền & `content_access`:** Toàn bộ nguồn báo chí (`cnbc_*`, `vnexpress_kinhdoanh`, `vneconomy_news`) và nguồn phát hiện (`*_gnews`) được khóa ở chế độ `metadata_only` (`content_raw = None`, không tải ảnh báo chí, không giải mã URL Google News). Các nguồn `permitted_web` (`us_treasury`, `nso_vietnam`, `sbv_vietnam`) kiểm tra `robots.txt` theo đúng `User-Agent` trước mọi lượt tải HTML.
- **Giám sát hiệu năng nguồn chậm:** `sbv_vietnam` có độ trễ thực tế ~41 giây khi redirect/tải trang; crawler đã cô lập lỗi từng nguồn nên timeout của `sbv_vietnam` (nếu xảy ra ở các lần chạy sau) sẽ chỉ ghi nhận lỗi tại `source_results["sbv_vietnam"]` mà không ảnh hưởng 18 nguồn còn lại.
- **Lưu ý dữ liệu World Bank:** Trường `lnchdt` trong API World Bank v2 đôi khi mang ngày phát hành dự kiến ở tương lai (ví dụ `2027-04-08`); tầng chuẩn hóa/chấm điểm cần xử lý mốc thời gian tương lai hợp lý.
