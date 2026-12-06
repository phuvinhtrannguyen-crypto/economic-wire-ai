"""Safe, opt-in smoke test CLI for Economic Wire AI.

By default (without `--live-*` / `--send-telegram-test` flags), this script runs
100% offline: validating YAML configs, bundled OFL fonts, secret redaction,
and an end-to-end local dry-run pipeline + Pillow 1200x675 card check.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from economic_wire.ai.gemini import GeminiEditorClient, MockAIAdapter  # noqa: E402
from economic_wire.config import (  # noqa: E402
    AppConfig,
    ConfigError,
    _is_missing_or_placeholder,
    load_config,
)
from economic_wire.content.post import build_post_package  # noqa: E402
from economic_wire.content.render import DEFAULT_FONTS_DIR, render_card  # noqa: E402
from economic_wire.models import (  # noqa: E402
    CardRenderRequest,
    CardTemplate,
    PostLanguage,
    RawArticle,
    SourceType,
    Topic,
    TrustTier,
    VerificationStatus,
)
from economic_wire.notifications.telegram import (  # noqa: E402
    DeliveryOutcome,
    TelegramClient,
    redact_telegram_secrets,
)
from economic_wire.pipeline import (  # noqa: E402
    build_evidence_bundle,
    cluster_events,
    deduplicate_articles,
    evaluate_quality_gates,
    normalize_articles,
)
from economic_wire.storage.repository import (  # noqa: E402
    NEWS_CARDS_BUCKET,
    LocalDryRunRepository,
    SupabaseRepository,
)


def _sample_cluster_and_bundle() -> tuple[Any, Any]:
    now = datetime.now(UTC)
    sample = RawArticle(
        source_id="fed_press",
        source_name="Federal Reserve",
        source_type=SourceType.RSS,
        trust_tier=TrustTier.OFFICIAL_PRIMARY,
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm",
        title="Federal Reserve holds target range steady at 4.25%-4.50%",
        summary_raw=(
            "The Federal Open Market Committee decided to maintain the target range "
            "for the federal funds rate at 4.25% to 4.50%."
        ),
        language="en",
        region="US",
        topics=[Topic.MONETARY_POLICY],
        published_at=now,
        fetched_at=now,
    )
    normalized = normalize_articles([sample])
    deduped = deduplicate_articles(normalized)
    clustered = cluster_events(deduped.unique_articles)
    cluster = clustered.clusters[0]
    bundle = build_evidence_bundle(cluster)
    return cluster, bundle


async def _run_offline_smoke(config: AppConfig, output_dir: Path) -> dict[str, Any]:
    """Validate config, fonts, redaction, and offline pipeline + 1200x675 PNG card."""
    required_fonts = ("OFL.txt", "BeVietnamPro-Regular.ttf", "BeVietnamPro-Bold.ttf")
    for fname in required_fonts:
        font_path = DEFAULT_FONTS_DIR / fname
        if not font_path.is_file():
            raise FileNotFoundError(f"Missing bundled font asset: {font_path}")

    enabled_sources = [s for s in config.sources if s.enabled]
    redacted = config.redacted_dict()
    for secret_field in (
        "supabase_service_role_key",
        "gemini_api_key",
        "telegram_bot_token",
        "telegram_chat_id",
    ):
        val = redacted.get(secret_field)
        if val is not None and val != "***REDACTED***":
            raise RuntimeError(f"Secret field {secret_field} was not properly redacted")

    cluster, bundle = _sample_cluster_and_bundle()
    mock_ai = MockAIAdapter()
    ai_res = await mock_ai.edit_cluster(cluster, bundle)
    if ai_res.output is None:
        raise RuntimeError("Offline MockAIAdapter returned empty output")

    gate = evaluate_quality_gates(cluster, bundle, ai_res.output, config.scoring)
    post_pkg = build_post_package(
        cluster, ai_res.output, gate, brand_name=config.settings.brand_name
    )

    repo = LocalDryRunRepository(output_dir=output_dir)
    card_req = CardRenderRequest(
        draft_id=cluster.id,
        revision=1,
        template=CardTemplate.MACRO_DATA,
        brand_name=config.settings.brand_name,
        topic=ai_res.output.topic,
        headline=ai_res.output.headline_vi,
        metric_label="FED FUNDS",
        metric_value="4.25%-4.50%",
        bullet_points=[c.text for c in ai_res.output.claims[:2]],
        source_attribution="Federal Reserve",
        timestamp_label=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        verification_badge=VerificationStatus.VERIFIED,
        language=PostLanguage.VI,
    )
    card_res = render_card(card_req, output_dir=output_dir / "cards")
    repo.upload_card_png(card_res.storage_path, card_res.png_bytes)

    with Image.open(io.BytesIO(card_res.png_bytes)) as img:
        width, height = img.size
        fmt = img.format
    if fmt != "PNG" or (width, height) != (1200, 675):
        raise RuntimeError(f"Unexpected smoke card PNG format/size: {fmt} {width}x{height}")

    return {
        "status": "ok",
        "sources_total": len(config.sources),
        "sources_enabled": len(enabled_sources),
        "gate_passed": gate.passed,
        "score": gate.score.total_score,
        "post_en_weighted_len": post_pkg.weighted_length_en,
        "card_size": f"{width}x{height}",
        "card_path": str(card_res.file_path or card_res.storage_path),
    }


async def _run_live_gemini(config: AppConfig) -> dict[str, Any]:
    """Opt-in live check against Gemini API using configured GEMINI_API_KEY & GEMINI_MODEL."""
    if config.gemini_api_key is None or _is_missing_or_placeholder(
        config.gemini_api_key.get_secret_value()
    ):
        raise ConfigError("GEMINI_API_KEY is required for --live-gemini")
    if _is_missing_or_placeholder(config.gemini_model):
        raise ConfigError("GEMINI_MODEL is required for --live-gemini")

    cluster, bundle = _sample_cluster_and_bundle()
    client = GeminiEditorClient(
        api_key=config.gemini_api_key,
        model=config.gemini_model,
        max_calls=1,
    )
    res = await client.edit_cluster(cluster, bundle)
    if res.output is None:
        raise RuntimeError(f"Live Gemini smoke call failed: {res.error}")

    gate = evaluate_quality_gates(cluster, bundle, res.output, config.scoring)
    return {
        "status": "ok",
        "model": config.gemini_model,
        "tokens_used": res.tokens_used,
        "verification_status": gate.final_verification_status.value,
        "gate_passed": gate.passed,
    }


def _run_live_supabase(config: AppConfig) -> dict[str, Any]:
    """Opt-in read-only connectivity check against Supabase PostgreSQL + Storage."""
    if not config.supabase_url or _is_missing_or_placeholder(config.supabase_url):
        raise ConfigError("SUPABASE_URL is required for --live-supabase")
    if config.supabase_service_role_key is None or _is_missing_or_placeholder(
        config.supabase_service_role_key.get_secret_value()
    ):
        raise ConfigError("SUPABASE_SERVICE_ROLE_KEY is required for --live-supabase")

    repo = SupabaseRepository(
        supabase_url=config.supabase_url,
        service_role_key=config.supabase_service_role_key,
    )
    app_settings = repo.load_app_settings()
    source_states = repo.load_source_states()
    # Read-only listing check on private news-cards bucket
    bucket_entries = repo._client.storage.from_(NEWS_CARDS_BUCKET).list()
    return {
        "status": "ok",
        "app_settings_keys": sorted(app_settings.keys()),
        "sources_in_db": len(source_states),
        "news_cards_bucket_accessible": isinstance(bucket_entries, list),
    }


async def _run_live_telegram_test(config: AppConfig) -> dict[str, Any]:
    """Opt-in Telegram smoke ping clearly marked as [TEST] (never simulated news)."""
    if config.telegram_bot_token is None or _is_missing_or_placeholder(
        config.telegram_bot_token.get_secret_value()
    ):
        raise ConfigError("TELEGRAM_BOT_TOKEN is required for --send-telegram-test")
    if config.telegram_chat_id is None or _is_missing_or_placeholder(
        config.telegram_chat_id.get_secret_value()
    ):
        raise ConfigError("TELEGRAM_CHAT_ID is required for --send-telegram-test")

    client = TelegramClient(
        bot_token=config.telegram_bot_token,
        chat_id=config.telegram_chat_id,
        timeout_seconds=float(config.settings.http.timeout_seconds),
    )
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    result = await client.send_notification(
        message_text=(
            "[TEST] Economic Wire AI — Smoke Test\n"
            f"Tin nhắn kiểm tra kết nối bot lúc {now_str}. Không phải bản tin thị trường."
        ),
        dashboard_url=config.dashboard_url or None,
    )
    if result.outcome != DeliveryOutcome.SENT:
        raise RuntimeError(f"Telegram smoke send failed ({result.outcome}): {result.error}")
    return {
        "status": "ok",
        "outcome": result.outcome.value,
        "message_ids": result.message_ids,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Opt-in smoke test utility for Economic Wire AI (safe offline by default)."
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=REPO_ROOT / "config",
        help="Path to YAML config directory.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "dry_run_output" / "smoke_test",
        help="Directory for offline smoke-test card output.",
    )
    parser.add_argument(
        "--live-gemini",
        action="store_true",
        default=False,
        help="Opt-in: execute 1 live Gemini API verification call.",
    )
    parser.add_argument(
        "--live-supabase",
        action="store_true",
        default=False,
        help="Opt-in: run read-only live check against Supabase DB & Storage.",
    )
    parser.add_argument(
        "--send-telegram-test",
        action="store_true",
        default=False,
        help="Opt-in: send 1 [TEST] verification message to configured Telegram chat.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config_dir)
    except (ConfigError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    results: dict[str, Any] = {
        "mode": "opt_in_live"
        if (args.live_gemini or args.live_supabase or args.send_telegram_test)
        else "offline_safe",
    }

    try:
        results["offline"] = asyncio.run(_run_offline_smoke(config, args.output_dir))
        if args.live_gemini:
            results["live_gemini"] = asyncio.run(_run_live_gemini(config))
        if args.live_supabase:
            results["live_supabase"] = _run_live_supabase(config)
        if args.send_telegram_test:
            results["telegram_test"] = asyncio.run(_run_live_telegram_test(config))
    except Exception as exc:
        raw_err = str(exc)
        for field in (
            config.supabase_service_role_key,
            config.gemini_api_key,
            config.telegram_bot_token,
            config.telegram_chat_id,
        ):
            if field is not None:
                val = field.get_secret_value()
                if val:
                    raw_err = raw_err.replace(val, "***REDACTED***")
        results["error"] = redact_telegram_secrets(raw_err)
        print(json.dumps(results, indent=2, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
