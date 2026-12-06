# Economic Wire AI — Implementation Plan

Xem bản đầy đủ kèm sơ đồ luồng thực thi tại `docs/SPEC.md` và cấu trúc phân chia 6 gói công việc không xung đột file:

1. **Stage 0 (`Agent 0 — Core`):** `pyproject.toml`, `requirements.lock` (Python 3.12 qua `uv`), `config/*.yaml`, `src/economic_wire/{config,models}.py`, `supabase/migrations/{001_initial_schema,002_rls_and_storage}.sql`.
2. **Stage 1A (`Agent 1A — Crawler & Source Audit`):** `src/economic_wire/crawler/{ssrf,rss,official_api,gdelt,permitted_web,registry}.py`, `scripts/check_sources.py`, `docs/SOURCE_AUDIT.md`, `tests/unit/test_crawler_and_ssrf.py`.
3. **Stage 1B (`Agent 1B — Dedup, Clustering, Evidence & AI`):** `src/economic_wire/pipeline/{normalize,deduplicate,cluster,evidence,score,quality_gate}.py`, `src/economic_wire/ai/{schemas,gemini}.py`, `src/economic_wire/ai/prompts/editor_v1.txt`, `tests/unit/test_pipeline_and_ai.py`.
4. **Stage 1C (`Agent 1C — Content, Pillow PNG, Storage, Outbox & Jobs`):** `src/economic_wire/content/{x_length,post,render}.py`, `assets/fonts/`, `src/economic_wire/storage/repository.py`, `src/economic_wire/notifications/{telegram,outbox}.py`, `src/economic_wire/jobs/{hourly,daily_recap}.py`, `src/economic_wire/main.py`, `tests/unit/test_content_outbox_jobs.py`.
5. **Stage 1D (`Agent 1D — Dashboard SPA`):** `dashboard/` (React + TypeScript + Vite + HashRouter + Supabase Auth, 6 màn hình Tiếng Việt mobile-first, optimistic concurrency, Vitest + secret leakage check).
6. **Stage 2 (`Agent 2 — Integrator & Verifier`):** `.github/workflows/{news_bot,ci,deploy_dashboard}.yml`, `tests/integration/test_acceptance_suite.py` (23 kịch bản Acceptance Tests), `scripts/{smoke_test.py,setup_admin.md}`, `docs/{ARCHITECTURE,DEPLOYMENT,OPERATIONS}.md`, `README.md`.
