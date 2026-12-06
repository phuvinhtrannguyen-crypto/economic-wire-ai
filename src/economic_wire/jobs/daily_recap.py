"""Daily recap aggregation, PNG rendering, and idempotent outbox queueing."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from economic_wire.config import AppConfig
from economic_wire.content.render import render_card
from economic_wire.content.x_length import truncate_to_x_limit
from economic_wire.models import (
    CardRenderRequest,
    CardTemplate,
    DailyRecapRecord,
    DraftRecord,
    NotificationKind,
    OutboxNotification,
    PostLanguage,
    VerificationStatus,
    utc_now,
)
from economic_wire.notifications.outbox import OutboxDispatcher
from economic_wire.notifications.telegram import TelegramClient, format_recap_telegram_text
from economic_wire.storage.repository import RepositoryProtocol


class DailyRecapJobResult(BaseModel):
    """Outcome of a daily recap job invocation."""

    created: bool = False
    enqueued: bool = False
    dispatched: bool = False
    skipped_reason: str | None = None
    recap: DailyRecapRecord | None = None


def _build_recap_post(
    header: str, items: list[str], *, source_url: str | None = None
) -> str:
    lines = [header, *[f"• {item}" for item in items[:3]]]
    if source_url:
        lines.append(source_url)
    candidate = "\n".join(lines)
    return truncate_to_x_limit(candidate, limit=280)


async def run_daily_recap_job(
    config: AppConfig,
    repo: RepositoryProtocol,
    *,
    dry_run: bool | None = None,
    now: datetime | None = None,
    enforce_hour: bool = True,
    suppress_telegram: bool = False,
    telegram_client: TelegramClient | None = None,
    output_dir: Path | None = None,
) -> DailyRecapJobResult:
    """Create at most one daily recap per local date/timezone from verified drafts."""
    effective_dry_run = config.dry_run if dry_run is None else dry_run
    app_settings = repo.load_app_settings()

    tz_name = str(app_settings.get("timezone") or config.timezone)
    tz = ZoneInfo(tz_name)
    ref_utc = now or utc_now()
    local_now = ref_utc.astimezone(tz)
    local_date = local_now.date()

    recap_enabled = bool(
        app_settings.get("daily_recap_enabled", config.settings.daily_recap_enabled)
    )
    if not recap_enabled:
        return DailyRecapJobResult(skipped_reason="daily_recap_disabled")

    recap_hour = int(
        app_settings.get("daily_recap_hour_local", config.settings.daily_recap_hour_local)
    )
    if enforce_hour and local_now.hour < recap_hour:
        return DailyRecapJobResult(skipped_reason="before_recap_hour")

    existing = repo.get_daily_recap(local_date, tz_name)
    if existing is not None:
        return DailyRecapJobResult(
            created=False,
            recap=existing,
            skipped_reason="already_exists",
        )

    dashboard_min = config.scoring.thresholds.dashboard_min
    verified_drafts = [
        d
        for d in repo.list_verified_drafts_for_local_date(local_date, tz_name)
        if d.verification_status == VerificationStatus.VERIFIED
        and d.score.total_score >= dashboard_min
    ]
    if not verified_drafts:
        return DailyRecapJobResult(skipped_reason="no_verified_drafts")

    verified_drafts.sort(key=lambda d: (d.score.total_score, d.created_at), reverse=True)
    top_drafts: list[DraftRecord] = verified_drafts[:5]

    brand_name = str(app_settings.get("brand_name") or config.settings.brand_name)
    lang_raw = str(app_settings.get("default_post_language") or config.default_post_language.value)
    post_lang = PostLanguage(lang_raw)

    headline_en = f"Daily Economic & Market Recap — {local_date.isoformat()}"
    headline_vi = f"Tổng hợp Kinh tế & Thị trường — {local_date.strftime('%d/%m/%Y')}"

    summary_lines = [
        f"{idx}. {d.headline_vi} ({d.primary_source_name or 'Verified source'})"
        for idx, d in enumerate(top_drafts, start=1)
    ]
    summary_vi = "\n".join(summary_lines)

    top_url = top_drafts[0].primary_source_url
    post_en = _build_recap_post(
        headline_en, [d.headline_en for d in top_drafts], source_url=top_url
    )
    post_vi = _build_recap_post(
        headline_vi, [d.headline_vi for d in top_drafts], source_url=top_url
    )

    recap_id = uuid4()
    bullets_for_card = [
        d.headline_vi if post_lang == PostLanguage.VI else d.headline_en
        for d in top_drafts
    ]
    unique_sources: list[str] = []
    for d in top_drafts:
        src = d.primary_source_name.strip()
        if src and src not in unique_sources:
            unique_sources.append(src)

    card_req = CardRenderRequest(
        draft_id=recap_id,
        revision=1,
        template=CardTemplate.DAILY_RECAP,
        brand_name=brand_name,
        topic=top_drafts[0].topic,
        headline=headline_vi if post_lang == PostLanguage.VI else headline_en,
        bullet_points=bullets_for_card,
        source_attribution=" · ".join(unique_sources[:3]) or brand_name,
        timestamp_label=f"{local_date.strftime('%d/%m/%Y')} ({tz_name})",
        verification_badge=VerificationStatus.VERIFIED,
        language=post_lang,
    )
    card_res = render_card(card_req, output_dir=output_dir)
    storage_path = repo.upload_card_png(card_res.storage_path, card_res.png_bytes)

    recap = DailyRecapRecord(
        id=recap_id,
        recap_date=local_date,
        timezone=tz_name,
        headline_en=headline_en,
        headline_vi=headline_vi,
        summary_vi=summary_vi,
        post_en=post_en,
        post_vi=post_vi,
        top_draft_ids=[d.id for d in top_drafts],
        card_storage_path=storage_path,
        card_alt_text=card_res.alt_text,
        sent_to_telegram=False,
    )
    saved_recap = repo.save_daily_recap(recap)

    telegram_enabled = bool(
        app_settings.get("telegram_enabled", config.telegram_enabled)
    )
    bootstrap_completed = bool(app_settings.get("bootstrap_completed", False))
    enqueued = False
    dispatched = False

    if telegram_enabled and bootstrap_completed and not suppress_telegram:
        chat_id = (
            config.telegram_chat_id.get_secret_value()
            if config.telegram_chat_id
            else "dry-run-chat"
        )
        dedup_key = f"daily_recap:{local_date.isoformat()}:{tz_name}"
        dashboard_url = (
            f"{config.dashboard_url.rstrip('/')}/#/recap" if config.dashboard_url else None
        )
        notif = OutboxNotification(
            recap_id=saved_recap.id,
            kind=NotificationKind.DAILY_RECAP,
            dedup_key=dedup_key,
            chat_id=chat_id,
            message_text=format_recap_telegram_text(saved_recap),
            photo_storage_path=saved_recap.card_storage_path,
            dashboard_url=dashboard_url,
            source_url=top_url,
        )
        repo.enqueue_outbox(notif)
        enqueued = True

        if not effective_dry_run and telegram_client is not None:
            max_run = int(
                app_settings.get(
                    "max_notifications_per_run", config.settings.max_notifications_per_run
                )
            )
            max_day = int(
                app_settings.get(
                    "max_notifications_per_day", config.settings.max_notifications_per_day
                )
            )
            dispatcher = OutboxDispatcher(repo, telegram_client)
            dispatch_report = await dispatcher.dispatch(
                telegram_enabled=telegram_enabled,
                max_per_run=max_run,
                max_per_day=max_day,
                timezone_name=tz_name,
                dry_run=False,
                now=ref_utc,
            )
            dispatched = dispatch_report.sent > 0

    return DailyRecapJobResult(
        created=True,
        enqueued=enqueued,
        dispatched=dispatched,
        recap=saved_recap,
    )
