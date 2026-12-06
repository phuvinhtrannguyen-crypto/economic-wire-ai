"""Persistent outbox dispatcher with atomic lease, daily/run quota caps, and bootstrap guard."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from pydantic import BaseModel

from economic_wire.models import utc_now
from economic_wire.notifications.telegram import DeliveryOutcome, TelegramClient
from economic_wire.storage.repository import RepositoryProtocol


class OutboxDispatchReport(BaseModel):
    """Telemetry summary produced by a single outbox dispatch pass."""

    claimed: int = 0
    sent: int = 0
    retried: int = 0
    delivery_unknown: int = 0
    failed_permanent: int = 0
    bootstrap_skipped: bool = False
    skipped_reason: str | None = None


class OutboxDispatcher:
    """Claims queued outbox entries under an atomic lease and sends via Telegram."""

    def __init__(
        self,
        repo: RepositoryProtocol,
        telegram_client: TelegramClient,
        *,
        lease_seconds: int = 120,
        max_attempts: int = 5,
    ) -> None:
        self._repo = repo
        self._telegram = telegram_client
        self._lease_seconds = max(10, lease_seconds)
        self._max_attempts = max(1, max_attempts)

    async def dispatch(
        self,
        *,
        telegram_enabled: bool,
        max_per_run: int,
        max_per_day: int,
        timezone_name: str = "Asia/Ho_Chi_Minh",
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> OutboxDispatchReport:
        """Process claimable outbox rows respecting enablement, bootstrap, and quotas."""
        if not telegram_enabled:
            return OutboxDispatchReport(skipped_reason="telegram_disabled")
        if dry_run:
            return OutboxDispatchReport(skipped_reason="dry_run")

        app_settings = self._repo.load_app_settings()
        if not bool(app_settings.get("bootstrap_completed", False)):
            self._repo.set_app_setting(
                "bootstrap_completed",
                True,
                "Initial bootstrap watermark completed; historical backlog skipped",
            )
            return OutboxDispatchReport(
                bootstrap_skipped=True,
                skipped_reason="bootstrap_skipped",
            )

        sent_today = self._repo.count_notifications_sent_today(timezone_name)
        remaining_today = max(0, max_per_day - sent_today)
        allowance = min(max(0, max_per_run), remaining_today)
        if allowance <= 0:
            return OutboxDispatchReport(skipped_reason="quota_exhausted")

        lease_token = str(uuid4())
        claimed = self._repo.claim_outbox(
            limit=allowance,
            lease_token=lease_token,
            lease_seconds=self._lease_seconds,
        )
        if not claimed:
            return OutboxDispatchReport()

        report = OutboxDispatchReport(claimed=len(claimed))
        ref_now = now or utc_now()

        for item in claimed:
            photo_bytes: bytes | None = None
            if item.photo_storage_path:
                photo_bytes = self._repo.download_card_png(item.photo_storage_path)

            result = await self._telegram.send_notification(
                message_text=item.message_text,
                photo_bytes=photo_bytes,
                dashboard_url=item.dashboard_url,
                source_url=item.source_url,
                chat_id=item.chat_id,
            )

            if result.outcome == DeliveryOutcome.SENT:
                self._repo.mark_outbox_sent(
                    item.id,
                    lease_token=lease_token,
                    telegram_message_ids=result.message_ids,
                )
                report.sent += 1
            elif result.outcome == DeliveryOutcome.DELIVERY_UNKNOWN:
                self._repo.mark_outbox_delivery_unknown(
                    item.id,
                    lease_token=lease_token,
                    error=result.error or "Delivery status unknown after timeout/protocol error",
                )
                report.delivery_unknown += 1
            elif result.outcome == DeliveryOutcome.PERMANENT or item.attempts >= self._max_attempts:
                self._repo.mark_outbox_retry(
                    item.id,
                    lease_token=lease_token,
                    next_retry_at=ref_now,
                    error=result.error or "Permanent delivery failure",
                    permanent=True,
                )
                report.failed_permanent += 1
            else:
                delay_secs = (
                    result.retry_after_seconds
                    if result.retry_after_seconds is not None
                    else min(3600, 30 * (2 ** max(0, item.attempts - 1)))
                )
                self._repo.mark_outbox_retry(
                    item.id,
                    lease_token=lease_token,
                    next_retry_at=ref_now + timedelta(seconds=delay_secs),
                    error=result.error or "Transient delivery error",
                    permanent=False,
                )
                report.retried += 1

        return report
