"""Hourly collection, verification, AI editing, card rendering, and dispatch orchestration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError

from economic_wire.ai import PROMPT_VERSION
from economic_wire.ai.gemini import EditorAIProtocol, GeminiEditorClient
from economic_wire.config import (
    AppConfig,
    ConfigError,
    ScoringConfig,
    ScoringThresholdsConfig,
    validate_production_secrets,
)
from economic_wire.content.photos import suggest_real_photos_for_cluster
from economic_wire.content.post import build_post_package
from economic_wire.content.render import render_card
from economic_wire.crawler.enrich import enrich_cluster_articles
from economic_wire.crawler.registry import (
    CrawlBatchResult,
    SourceCrawlHealth,
    crawl_all_sources,
    merge_source_overrides,
)
from economic_wire.desks import (
    compute_reading_stats,
    get_country_desk,
    order_by_country_round_robin,
)
from economic_wire.jobs.daily_recap import DailyRecapJobResult, run_daily_recap_job
from economic_wire.models import (
    AIEditorOutput,
    CardRenderRequest,
    CardTemplate,
    Claim,
    ClaimKind,
    DraftRecord,
    EventCluster,
    EvidenceItem,
    ImportanceComponents,
    NormalizedArticle,
    NotificationKind,
    OutboxNotification,
    PostLanguage,
    RiskFlag,
    RunStatus,
    RunSummary,
    ScoreBreakdown,
    Topic,
    TrustTier,
    VerificationStatus,
    utc_now,
)
from economic_wire.notifications.outbox import OutboxDispatcher, OutboxDispatchReport
from economic_wire.notifications.telegram import TelegramClient, format_draft_telegram_text
from economic_wire.pipeline.cluster import ClusterResult, cluster_events
from economic_wire.pipeline.deduplicate import DeduplicationResult, deduplicate_articles
from economic_wire.pipeline.evidence import EvidenceBundle, build_evidence_bundle
from economic_wire.pipeline.normalize import normalize_articles
from economic_wire.pipeline.quality_gate import QualityGateResult, evaluate_quality_gates
from economic_wire.pipeline.score import compute_score
from economic_wire.pipeline.x_filter import is_cluster_x_worthy
from economic_wire.storage.repository import LocalDryRunRepository, RepositoryProtocol

logger = logging.getLogger(__name__)


class HourlyJobResult(BaseModel):
    """Aggregate result returned by `run_hourly_job`."""

    run: RunSummary
    outbox_report: OutboxDispatchReport = Field(default_factory=OutboxDispatchReport)
    daily_recap_result: DailyRecapJobResult | None = None
    bootstrap_completed_now: bool = False


def _select_card_template(
    cluster: EventCluster,
    ai_output: AIEditorOutput,
    score: ScoreBreakdown,
) -> CardTemplate:
    if score.eligible_breaking:
        return CardTemplate.BREAKING
    if (ai_output.key_figures or ai_output.card_metric.strip()) and cluster.topic in {
        Topic.INFLATION,
        Topic.JOBS,
        Topic.GDP,
        Topic.MONETARY_POLICY,
        Topic.TRADE,
    }:
        return CardTemplate.MACRO_DATA
    if cluster.topic in {Topic.FX, Topic.GOLD, Topic.EQUITIES, Topic.CRYPTO}:
        return CardTemplate.MARKET_UPDATE
    return CardTemplate.STANDARD_HEADLINE


def _build_offline_dry_run_ai_output(
    cluster: EventCluster,
    evidence_items: list[EvidenceItem],
) -> AIEditorOutput:
    """Deterministic preview-only AI output used during `--dry-run` without `--with-ai`."""
    primary_ev = evidence_items[0] if evidence_items else None
    summary_src = (
        primary_ev.excerpt[:280]
        if primary_ev and primary_ev.excerpt
        else cluster.canonical_title
    )
    claims = (
        [
            Claim(
                text=cluster.canonical_title,
                evidence_ids=[primary_ev.evidence_id],
                kind=ClaimKind.FACT if cluster.has_official_primary else ClaimKind.REPORTED,
            )
        ]
        if primary_ev
        else []
    )
    risk_flags: list[RiskFlag] = []
    if cluster.verification_status != VerificationStatus.VERIFIED:
        risk_flags.append(RiskFlag.UNVERIFIED_CLAIM)

    return AIEditorOutput(
        headline_en=cluster.canonical_title,
        headline_vi=f"[Dry-Run Preview] {cluster.canonical_title}",
        summary_vi=f"Dry-run preview brief (Gemini AI disabled): {summary_src}",
        article_en=(
            f"{summary_src}\n\n"
            f"## Key Developments & Data Breakdown\n"
            f"{summary_src}\n\n"
            f"## Macroeconomic Context\n"
            f"Offline dry-run preview generated without invoking live Gemini AI.\n\n"
            f"## Market & Cross-Asset Implications\n"
            f"Enable live AI mode to generate the full 500-800 word analytical feature."
        ),
        topic=cluster.topic,
        event_at=cluster.event_at,
        verification_status=cluster.verification_status,
        claims=claims,
        key_figures=[],
        potential_impact_vi="Dry-run preview mode; live Gemini market impact analysis skipped.",
        risk_flags=risk_flags,
        importance_components=ImportanceComponents(
            economic_impact=22 if cluster.has_official_primary else 16,
            timeliness=16,
            audience_relevance=8,
            novelty=7,
        ),
        post_en=cluster.canonical_title,
        post_vi=cluster.canonical_title,
        card_headline=cluster.canonical_title,
        card_metric="",
        what_changed=cluster.what_changed,
    )


def _format_card_timestamp(dt: datetime | None, timezone_name: str) -> str:
    ref = dt or utc_now()
    tz = ZoneInfo(timezone_name)
    local_dt = ref.astimezone(tz)
    return f"{ref.strftime('%Y-%m-%d %H:%M UTC')} | {local_dt.strftime('%H:%M')} ICT"


def _extract_primary_source(cluster: EventCluster) -> tuple[str, str]:
    if not cluster.articles:
        return "https://example.invalid", ""
    ordered = sorted(
        cluster.articles,
        key=lambda a: (0 if a.trust_tier == TrustTier.OFFICIAL_PRIMARY else 1),
    )
    top = ordered[0]
    return top.canonical_url, top.source_name or top.source_id


def _resolve_scoring_config(
    base_scoring: ScoringConfig,
    app_settings: Mapping[str, Any],
) -> ScoringConfig:
    """Apply optional `scoring_thresholds` override from `app_settings` to ScoringConfig."""
    raw_thresholds = app_settings.get("scoring_thresholds")
    if not isinstance(raw_thresholds, Mapping):
        return base_scoring
    merged_thresholds = {
        **base_scoring.thresholds.model_dump(),
        **dict(raw_thresholds),
    }
    try:
        validated = ScoringThresholdsConfig.model_validate(merged_thresholds)
    except ValidationError as exc:
        logger.warning("Ignoring invalid scoring_thresholds override in app_settings: %s", exc)
        return base_scoring
    return base_scoring.model_copy(update={"thresholds": validated}, deep=True)


async def run_hourly_job(
    config: AppConfig,
    repo: RepositoryProtocol,
    *,
    dry_run: bool | None = None,
    with_ai: bool = False,
    ai_client: EditorAIProtocol | None = None,
    telegram_client: TelegramClient | None = None,
    output_dir: Path | None = None,
    now: datetime | None = None,
) -> HourlyJobResult:
    """Execute one full stateless hourly collection -> edit -> card -> outbox pipeline run."""
    effective_dry_run = config.dry_run if dry_run is None else dry_run
    ref_now = now or utc_now()

    if not effective_dry_run:
        validate_production_secrets(config)
        if isinstance(repo, LocalDryRunRepository):
            raise RuntimeError(
                "Production run requires a persistent SupabaseRepository; "
                "refusing LocalDryRunRepository."
            )
    # Load persisted settings & source states first (fails safely if DB unreachable in prod).
    app_settings = repo.load_app_settings()
    source_states = repo.load_source_states()

    repo.sync_sources(config.sources)
    effective_sources = merge_source_overrides(config.sources, source_states)

    tz_name = str(app_settings.get("timezone") or config.timezone)
    brand_name = str(app_settings.get("brand_name") or config.settings.brand_name)
    lookback_hours = int(app_settings.get("lookback_hours") or config.settings.lookback_hours)
    telegram_enabled = bool(app_settings.get("telegram_enabled", config.telegram_enabled))
    bootstrap_completed = bool(app_settings.get("bootstrap_completed", False))
    lang_raw = str(app_settings.get("default_post_language") or config.default_post_language.value)
    PostLanguage(lang_raw)
    effective_scoring = _resolve_scoring_config(config.scoring, app_settings)
    effective_config = (
        config
        if effective_scoring is config.scoring
        else config.model_copy(update={"scoring": effective_scoring})
    )

    run_summary = repo.start_run(
        RunSummary(
            job_name="hourly",
            dry_run=effective_dry_run,
            status=RunStatus.RUNNING,
            started_at=ref_now,
        )
    )

    try:
        # 1. Crawl enabled sources
        crawl_result: CrawlBatchResult = await crawl_all_sources(
            effective_sources,
            config.settings.http,
            source_state=source_states,
            lookback_hours=lookback_hours,
        )
        health_list: list[SourceCrawlHealth] = list(crawl_result.source_results.values())
        repo.upsert_source_health(health_list)

        source_errors: dict[str, str] = {
            h.source_id: str(h.error or "crawl_failed")
            for h in health_list
            if not h.success
        }
        run_summary.sources_checked = len(health_list)
        run_summary.sources_failed = len(source_errors)
        run_summary.source_errors = source_errors
        run_summary.articles_fetched = len(crawl_result.articles)

        # 2. Normalize & 3. Deduplicate
        normalized: list[NormalizedArticle] = normalize_articles(
            crawl_result.articles,
            max_input_chars=config.settings.max_input_chars,
        )
        known_keys = repo.get_known_article_keys(lookback_hours=lookback_hours, now=ref_now)
        dedup_result: DeduplicationResult = deduplicate_articles(
            normalized,
            existing_canonical_urls=known_keys.canonical_urls,
            existing_source_guids=known_keys.source_guid_pairs,
            existing_hashes=known_keys.content_hashes | known_keys.title_hashes,
            time_window_hours=lookback_hours,
        )
        persisted_articles = repo.upsert_articles(dedup_result.unique_articles)
        run_summary.articles_new = len(persisted_articles)

        # 4. Event clustering (persist new + updated clusters)
        existing_clusters = repo.load_recent_clusters(lookback_hours=lookback_hours, now=ref_now)
        cluster_result: ClusterResult = cluster_events(persisted_articles, existing_clusters)
        active_clusters = [*cluster_result.new_clusters, *cluster_result.updated_clusters]
        persisted_clusters = [repo.upsert_cluster(c) for c in active_clusters]
        run_summary.events_clustered = len(persisted_clusters)

        # 5. Prepare Gemini AI client if permitted and within budget
        should_call_ai = (not effective_dry_run) or with_ai
        max_ai_run = int(
            app_settings.get("max_ai_calls_per_run", config.settings.max_ai_calls_per_run)
        )
        max_ai_day = int(
            app_settings.get("max_ai_calls_per_day", config.settings.max_ai_calls_per_day)
        )
        ai_used_today = repo.count_ai_calls_today(tz_name)
        ai_budget = max(0, min(max_ai_run, max_ai_day - ai_used_today))
        model_id = config.gemini_model or "dry-run-offline"

        active_ai_client: EditorAIProtocol | None = ai_client
        if should_call_ai and active_ai_client is None and ai_budget > 0:
            if config.gemini_api_key is None or not config.gemini_model:
                raise ConfigError("GEMINI_API_KEY and GEMINI_MODEL are required when AI is enabled")
            active_ai_client = GeminiEditorClient(
                api_key=config.gemini_api_key,
                model=config.gemini_model,
                max_calls=ai_budget,
            )

        card_out_dir = output_dir
        if card_out_dir is None and isinstance(repo, LocalDryRunRepository):
            card_out_dir = repo.output_dir / "cards"

        # 6. Pre-AI heuristic gate & priority ordering -> Evidence -> AI -> Score & Gate -> Draft
        excerpt_limit = min(config.settings.max_input_chars, 3600)
        prepared_candidates: list[
            tuple[
                EventCluster,
                str,
                DraftRecord | None,
                EvidenceBundle,
                AIEditorOutput | None,
                ScoreBreakdown,
            ]
        ] = []
        for cluster in persisted_clusters:
            x_ok, _x_reason = is_cluster_x_worthy(cluster, now=ref_now)
            if not x_ok:
                continue

            idempotency_key = f"{cluster.cluster_key}:v{cluster.revision}"
            existing_draft = repo.get_draft_by_idempotency_key(idempotency_key)
            desk = get_country_desk(cluster.region)
            cache_ver = f"{PROMPT_VERSION}:x_v3:{desk.article_language}"
            bundle = build_evidence_bundle(cluster, max_excerpt_chars=excerpt_limit)
            cached_output = repo.get_ai_cache(bundle.evidence_hash, model_id, cache_ver)
            pre_score = compute_score(cluster, bundle, None, effective_scoring, now=ref_now)

            if cached_output is None and existing_draft is None and should_call_ai:
                is_stale_discovery = (
                    bundle.baseline_verification == VerificationStatus.UNVERIFIED
                    and RiskFlag.DISCOVERY_ONLY_SOURCE in bundle.risk_flags
                    and RiskFlag.STALE_NEWS in bundle.risk_flags
                )
                is_stale_non_official = (
                    RiskFlag.STALE_NEWS in bundle.risk_flags and not bundle.has_official_primary
                )
                is_low_signal_other = (
                    bundle.baseline_verification == VerificationStatus.UNVERIFIED
                    and pre_score.total_score < 32
                    and cluster.topic not in effective_scoring.priority_topics
                )
                if is_stale_discovery or is_stale_non_official or is_low_signal_other:
                    continue

            prepared_candidates.append(
                (cluster, idempotency_key, existing_draft, bundle, cached_output, pre_score)
            )

        prepared_candidates.sort(
            key=lambda item: (
                0 if item[4] is not None else 1,
                0 if item[3].baseline_verification == VerificationStatus.VERIFIED else 1,
                0 if item[3].has_official_primary else 1,
                -item[5].total_score,
                -(item[0].event_at or item[0].last_updated_at).timestamp(),
            )
        )
        cached_candidates = [c for c in prepared_candidates if c[4] is not None]
        uncached_candidates = order_by_country_round_robin(
            [c for c in prepared_candidates if c[4] is None],
            region_getter=lambda item: item[0].region,
        )
        prepared_candidates = [*cached_candidates, *uncached_candidates]

        for (
            cluster,
            idempotency_key,
            existing_draft,
            bundle,
            ai_output,
            _pre_score,
        ) in prepared_candidates:
            desk = get_country_desk(cluster.region)
            cache_ver = f"{PROMPT_VERSION}:x_v3:{desk.article_language}"
            ev_items = bundle.evidence_items
            ev_hash = bundle.evidence_hash

            if ai_output is not None:
                run_summary.ai_cache_hits += 1
            elif should_call_ai:
                if ai_budget <= 0 or active_ai_client is None:
                    logger.info(
                        "AI budget exhausted (%d remaining); deferring cluster %s",
                        ai_budget,
                        cluster.cluster_key,
                    )
                    continue
                if not effective_dry_run:
                    cluster, enriched_arts = await enrich_cluster_articles(
                        cluster, config.settings.http, max_chars=4500
                    )
                    if enriched_arts:
                        repo.upsert_articles(enriched_arts)
                        bundle = build_evidence_bundle(cluster, max_excerpt_chars=excerpt_limit)
                        ev_items = bundle.evidence_items
                        ev_hash = bundle.evidence_hash
                invocation = await active_ai_client.edit_cluster(cluster, bundle)
                if invocation.cache_hit:
                    run_summary.ai_cache_hits += 1
                elif not invocation.pending_ai and invocation.output is not None:
                    run_summary.ai_calls_used += 1
                    ai_budget -= 1
                    repo.save_ai_cache(
                        ev_hash,
                        model_id,
                        cache_ver,
                        invocation.output,
                        token_usage=invocation.token_usage,
                    )
                if invocation.output is None:
                    if invocation.quota_exhausted:
                        ai_budget = 0
                        logger.warning(
                            "Gemini quota exhausted; queuing remaining clusters for next run"
                        )
                    continue
                ai_output = invocation.output
            else:
                ai_output = _build_offline_dry_run_ai_output(cluster, ev_items)

            if ai_output.x_worthiness == "skip":
                continue

            gate_result: QualityGateResult = evaluate_quality_gates(
                cluster, bundle, ai_output, effective_scoring, now=ref_now
            )
            score: ScoreBreakdown = gate_result.score
            if not score.eligible_dashboard:
                continue

            primary_url, primary_name = _extract_primary_source(cluster)
            post_pkg = build_post_package(
                cluster,
                ai_output,
                gate_result,
                brand_name=brand_name,
                embed_url_in_main_post=False,
                source_name=primary_name,
                article_language=desk.article_language,
            )
            if post_pkg.primary_source_url:
                primary_url = post_pkg.primary_source_url

            final_verification = gate_result.final_verification_status
            draft_status = gate_result.suggested_draft_status
            final_risk_flags = list(gate_result.risk_flags)
            template = _select_card_template(cluster, ai_output, score)

            draft_id = (
                existing_draft.id
                if existing_draft
                else uuid5(NAMESPACE_URL, idempotency_key)
            )
            card_headline = ai_output.card_headline.strip() or ai_output.headline_en
            metric_value = ai_output.card_metric.strip()

            source_img_url, suggested_imgs, img_queries = await suggest_real_photos_for_cluster(
                cluster,
                ai_output.image_search_queries,
                fetch_remote=(not effective_dry_run),
            )

            storage_path: str | None = None
            alt_text = f"{brand_name} ({desk.region}): {ai_output.headline_en}"
            if effective_dry_run:
                card_subtitle = (
                    ai_output.headline_vi.strip()
                    if ai_output.headline_vi.strip().lower() != card_headline.lower()
                    else ai_output.summary_vi.strip()
                )
                _rcount, _rmins, read_time_label = compute_reading_stats(
                    ai_output.article_en, desk.article_language
                )
                metric_label = (
                    ai_output.key_figures[0].label
                    if ai_output.key_figures
                    else ("KEY METRIC" if metric_value else "")
                )
                bullets = [c.text for c in ai_output.claims[:3]]
                card_lang = (
                    PostLanguage.VI if desk.article_language == "vi" else PostLanguage.EN
                )
                card_req = CardRenderRequest(
                    draft_id=draft_id,
                    revision=cluster.revision,
                    template=template,
                    brand_name=brand_name,
                    topic=ai_output.topic,
                    region=desk.region,
                    article_language=desk.article_language,
                    headline=card_headline,
                    subtitle=card_subtitle,
                    read_time_label=read_time_label,
                    metric_label=metric_label,
                    metric_value=metric_value,
                    bullet_points=bullets,
                    source_attribution=primary_name or primary_url,
                    timestamp_label=_format_card_timestamp(
                        cluster.event_at or cluster.last_updated_at, tz_name
                    ),
                    verification_badge=final_verification,
                    language=card_lang,
                )
                card_res = render_card(card_req, output_dir=card_out_dir)
                storage_path = repo.upload_card_png(card_res.storage_path, card_res.png_bytes)
                alt_text = card_res.alt_text

            draft = DraftRecord(
                id=draft_id,
                event_id=cluster.id,
                idempotency_key=idempotency_key,
                revision=cluster.revision,
                status=draft_status,
                verification_status=final_verification,
                topic=ai_output.topic,
                region=desk.region,
                article_language=desk.article_language,
                headline_en=ai_output.headline_en,
                headline_vi=ai_output.headline_vi,
                summary_vi=ai_output.summary_vi,
                article_en=ai_output.article_en,
                potential_impact_vi=post_pkg.internal_note_vi,
                post_en=post_pkg.post_en,
                post_vi=post_pkg.post_vi,
                thread_en=post_pkg.thread_en,
                thread_vi=post_pkg.thread_vi,
                card_headline=card_headline,
                card_metric=metric_value,
                card_template=template,
                card_storage_path=storage_path,
                card_alt_text=alt_text,
                source_image_url=source_img_url,
                suggested_images=suggested_imgs,
                image_search_queries=img_queries,
                reply_source_text=post_pkg.reply_source_text,
                primary_source_url=primary_url,
                primary_source_name=primary_name,
                claims=ai_output.claims,
                key_figures=ai_output.key_figures,
                evidence_items=ev_items,
                risk_flags=final_risk_flags,
                score=score,
                is_breaking=post_pkg.is_breaking,
                what_changed=ai_output.what_changed or cluster.what_changed,
                event_at=ai_output.event_at or cluster.event_at,
            )
            saved_draft = repo.upsert_draft_idempotent(draft)
            if existing_draft is None:
                run_summary.drafts_created += 1
            else:
                run_summary.drafts_updated += 1

            # Enqueue Telegram only for verified, eligible, non-bootstrap runs
            if (
                bootstrap_completed
                and telegram_enabled
                and saved_draft.verification_status == VerificationStatus.VERIFIED
                and saved_draft.score.eligible_telegram
                and not saved_draft.score.blocking_reasons
            ):
                chat_id = (
                    config.telegram_chat_id.get_secret_value()
                    if config.telegram_chat_id
                    else "dry-run-chat"
                )
                dash_url = (
                    f"{config.dashboard_url.rstrip('/')}/#/drafts/{saved_draft.id}"
                    if config.dashboard_url
                    else None
                )
                notif = OutboxNotification(
                    draft_id=saved_draft.id,
                    kind=NotificationKind.DRAFT_ALERT,
                    dedup_key=f"draft:{saved_draft.idempotency_key}",
                    chat_id=chat_id,
                    message_text=format_draft_telegram_text(saved_draft),
                    photo_storage_path=saved_draft.card_storage_path,
                    dashboard_url=dash_url,
                    source_url=saved_draft.primary_source_url,
                )
                repo.enqueue_outbox(notif)
                run_summary.notifications_queued += 1

        # 7. Bootstrap watermark handling
        bootstrap_completed_now = False
        if not bootstrap_completed:
            repo.set_app_setting(
                "bootstrap_completed",
                True,
                "Initial 48h bootstrap watermark completed; historical alerts suppressed",
            )
            bootstrap_completed_now = True

        # 8. Outbox dispatch (strictly suppressed during dry-run or bootstrap)
        outbox_report = OutboxDispatchReport()
        if not effective_dry_run and telegram_enabled and bootstrap_completed:
            active_tg = telegram_client
            if active_tg is None:
                if config.telegram_bot_token is None or config.telegram_chat_id is None:
                    raise ConfigError(
                        "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required "
                        "when TELEGRAM_ENABLED=true"
                    )
                active_tg = TelegramClient(
                    bot_token=config.telegram_bot_token,
                    chat_id=config.telegram_chat_id,
                    timeout_seconds=float(config.settings.http.timeout_seconds),
                )
            max_notif_run = int(
                app_settings.get(
                    "max_notifications_per_run", config.settings.max_notifications_per_run
                )
            )
            max_notif_day = int(
                app_settings.get(
                    "max_notifications_per_day", config.settings.max_notifications_per_day
                )
            )
            dispatcher = OutboxDispatcher(repo, active_tg)
            outbox_report = await dispatcher.dispatch(
                telegram_enabled=telegram_enabled,
                max_per_run=max_notif_run,
                max_per_day=max_notif_day,
                timezone_name=tz_name,
                dry_run=False,
                now=ref_now,
            )
            run_summary.notifications_sent += outbox_report.sent

        # 9. Daily recap auto-trigger after daily_recap_hour_local (20:00 VN) if not created today
        daily_recap_result: DailyRecapJobResult | None = None
        local_now = ref_now.astimezone(ZoneInfo(tz_name))
        recap_hour = int(
            app_settings.get("daily_recap_hour_local", config.settings.daily_recap_hour_local)
        )
        recap_enabled = bool(
            app_settings.get("daily_recap_enabled", config.settings.daily_recap_enabled)
        )
        if (
            recap_enabled
            and local_now.hour >= recap_hour
            and repo.get_daily_recap(local_now.date(), tz_name) is None
        ):
            daily_recap_result = await run_daily_recap_job(
                effective_config,
                repo,
                dry_run=effective_dry_run,
                now=ref_now,
                enforce_hour=True,
                suppress_telegram=bootstrap_completed_now,
                telegram_client=telegram_client,
                output_dir=card_out_dir,
            )
            if daily_recap_result.enqueued:
                run_summary.notifications_queued += 1
            if daily_recap_result.dispatched:
                run_summary.notifications_sent += 1

        if (
            run_summary.sources_checked > 0
            and run_summary.sources_failed >= run_summary.sources_checked
        ):
            run_summary.status = RunStatus.FAILED
        elif run_summary.sources_failed > 0:
            run_summary.status = RunStatus.PARTIAL
        else:
            run_summary.status = RunStatus.SUCCEEDED

        finished_run = repo.finish_run(run_summary)
        return HourlyJobResult(
            run=finished_run,
            outbox_report=outbox_report,
            daily_recap_result=daily_recap_result,
            bootstrap_completed_now=bootstrap_completed_now,
        )

    except Exception as exc:
        run_summary.status = RunStatus.FAILED
        run_summary.notes = f"Hourly run failed: {type(exc).__name__}"
        repo.finish_run(run_summary)
        raise
