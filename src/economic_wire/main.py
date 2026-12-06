"""CLI entrypoint for Economic Wire AI (`hourly`, `daily-recap`, `retention`, `check-config`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from economic_wire.config import (
    AppConfig,
    ConfigError,
    load_config,
    validate_production_secrets,
)
from economic_wire.jobs.daily_recap import run_daily_recap_job
from economic_wire.jobs.retention import run_retention_job
from economic_wire.notifications.telegram import TelegramClient, redact_telegram_secrets
from economic_wire.storage.repository import (
    LocalDryRunRepository,
    RepositoryProtocol,
    SupabaseRepository,
)


class _SecretRedactingFilter(logging.Filter):
    """Ensure configured secret strings never leak into log records."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self._secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        sanitized = redact_telegram_secrets(msg)
        for secret in self._secrets:
            sanitized = sanitized.replace(secret, "***REDACTED***")
        record.msg = sanitized
        record.args = ()
        return True


def _configure_logging(config: AppConfig) -> None:
    level = getattr(logging, config.log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    secrets: list[str] = []
    for field in (
        config.supabase_service_role_key,
        config.gemini_api_key,
        config.telegram_bot_token,
        config.telegram_chat_id,
    ):
        if field is not None:
            secrets.append(field.get_secret_value())
    secret_filter = _SecretRedactingFilter(secrets)
    for handler in logging.getLogger().handlers:
        handler.addFilter(secret_filter)


def _add_common_flags(target: argparse.ArgumentParser, *, suppress_defaults: bool) -> None:
    if suppress_defaults:
        target.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS)
        target.add_argument("--with-ai", action="store_true", default=argparse.SUPPRESS)
        target.add_argument("--config-dir", type=Path, default=argparse.SUPPRESS)
        target.add_argument("--output-dir", type=Path, default=argparse.SUPPRESS)
        return
    target.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Run in dry-run mode using LocalDryRunRepository (no real DB/Telegram writes).",
    )
    target.add_argument(
        "--with-ai",
        action="store_true",
        default=False,
        help="Opt-in to live Gemini AI calls during dry-run.",
    )
    target.add_argument(
        "--config-dir",
        type=Path,
        default=Path("config"),
        help="Path to configuration YAML directory.",
    )
    target.add_argument(
        "--output-dir",
        type=Path,
        default=Path("dry_run_output"),
        help="Local output directory for dry-run artifacts and preview cards.",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="economic-wire",
        description="Economic Wire AI — Stateless news collection, verification, and X packaging.",
    )
    _add_common_flags(parser, suppress_defaults=False)
    subparsers = parser.add_subparsers(dest="command", required=True)

    for cmd_name, help_text in (
        ("hourly", "Run full hourly pipeline."),
        ("retention", "Run retention scan or cleanup."),
        ("check-config", "Validate configuration files and print redacted summary."),
    ):
        sub = subparsers.add_parser(cmd_name, help=help_text)
        _add_common_flags(sub, suppress_defaults=True)

    recap_parser = subparsers.add_parser("daily-recap", help="Run daily recap job.")
    _add_common_flags(recap_parser, suppress_defaults=True)
    recap_parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Bypass the daily_recap_hour_local time gate.",
    )
    return parser


def _build_repository(
    config: AppConfig, *, effective_dry_run: bool, output_dir: Path
) -> RepositoryProtocol:
    if effective_dry_run:
        return LocalDryRunRepository(output_dir=output_dir)
    if not config.supabase_url or config.supabase_service_role_key is None:
        raise ConfigError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required when dry_run is false"
        )
    return SupabaseRepository(
        supabase_url=config.supabase_url,
        service_role_key=config.supabase_service_role_key,
    )


def _build_telegram_client(
    config: AppConfig, *, effective_dry_run: bool
) -> TelegramClient | None:
    if effective_dry_run or not config.telegram_enabled:
        return None
    if config.telegram_bot_token is None or config.telegram_chat_id is None:
        raise ConfigError(
            "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required when TELEGRAM_ENABLED=true"
        )
    return TelegramClient(
        bot_token=config.telegram_bot_token,
        chat_id=config.telegram_chat_id,
        timeout_seconds=float(config.settings.http.timeout_seconds),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        config = load_config(config_dir=args.config_dir)
    except (ConfigError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    _configure_logging(config)
    effective_dry_run = True if args.dry_run else config.dry_run

    try:
        if args.command == "check-config":
            if not effective_dry_run:
                validate_production_secrets(config)
            summary = config.redacted_dict()
            summary["effective_dry_run"] = effective_dry_run
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            return 0

        repo = _build_repository(
            config, effective_dry_run=effective_dry_run, output_dir=args.output_dir
        )

        if args.command == "hourly":
            if not effective_dry_run:
                validate_production_secrets(config)
            from economic_wire.jobs.hourly import run_hourly_job

            tg_client = _build_telegram_client(config, effective_dry_run=effective_dry_run)
            hourly_res = asyncio.run(
                run_hourly_job(
                    config,
                    repo,
                    dry_run=effective_dry_run,
                    with_ai=bool(args.with_ai),
                    telegram_client=tg_client,
                    output_dir=args.output_dir / "cards" if effective_dry_run else None,
                )
            )
            print(hourly_res.model_dump_json(indent=2))
            return 0

        if args.command == "daily-recap":
            tg_client = _build_telegram_client(config, effective_dry_run=effective_dry_run)
            recap_res = asyncio.run(
                run_daily_recap_job(
                    config,
                    repo,
                    dry_run=effective_dry_run,
                    enforce_hour=not bool(getattr(args, "force", False)),
                    telegram_client=tg_client,
                    output_dir=args.output_dir / "cards" if effective_dry_run else None,
                )
            )
            print(recap_res.model_dump_json(indent=2))
            return 0

        if args.command == "retention":
            ret_res = run_retention_job(
                config, repo, dry_run=effective_dry_run
            )
            print(ret_res.model_dump_json(indent=2))
            return 0

    except (ConfigError, ValueError, RuntimeError) as exc:
        print(
            json.dumps({"error": redact_telegram_secrets(str(exc))}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
