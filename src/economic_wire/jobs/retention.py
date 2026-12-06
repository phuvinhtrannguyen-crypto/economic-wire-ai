"""Retention cleanup job respecting protected approved/published evidence."""

from __future__ import annotations

from datetime import datetime

from economic_wire.config import AppConfig
from economic_wire.storage.repository import RepositoryProtocol, RetentionReport


def run_retention_job(
    config: AppConfig,
    repo: RepositoryProtocol,
    *,
    dry_run: bool | None = None,
    now: datetime | None = None,
) -> RetentionReport:
    """Run retention scan/cleanup while preserving evidence for approved/published drafts."""
    effective_dry_run = config.dry_run if dry_run is None else dry_run
    return repo.run_retention_cleanup(
        retention=config.settings.retention,
        dry_run=effective_dry_run,
        now=now,
    )
