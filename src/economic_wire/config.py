"""Configuration loader, strict parsers, and secret validation for Economic Wire AI."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from economic_wire.models import (
    PostLanguage,
    RiskFlag,
    SourceConfig,
    Topic,
    validate_http_url,
)

_TRUE_LITERALS = frozenset({"true", "1", "yes", "on"})
_FALSE_LITERALS = frozenset({"false", "0", "no", "off"})
_PLACEHOLDER_MARKERS = (
    "your-",
    "placeholder",
    "changeme",
    "replace-me",
    "replace_me",
    "example",
)


class ConfigError(ValueError):
    """Raised when configuration files, environment values, or secrets are invalid."""


def parse_bool_strict(value: object) -> bool:
    """Strictly parse a boolean from bool or canonical string literal.

    Rejects ambiguous values such as "", "maybe", "2", None, or integers.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _TRUE_LITERALS:
            return True
        if normalized in _FALSE_LITERALS:
            return False
    raise ValueError(f"Invalid boolean value: {value!r}")


class RetentionConfig(BaseModel):
    drafts_evidence_days: int = Field(default=180, ge=1)
    logs_days: int = Field(default=30, ge=1)
    raw_excerpts_days: int = Field(default=30, ge=1)
    images_days: int = Field(default=90, ge=1)


class HttpConfig(BaseModel):
    timeout_seconds: int = Field(default=15, ge=1, le=120)
    max_redirects: int = Field(default=5, ge=0, le=10)
    max_response_bytes: int = Field(default=2_097_152, ge=1024)
    per_host_concurrency: int = Field(default=2, ge=1, le=16)
    global_concurrency: int = Field(default=8, ge=1, le=64)
    retry_max_attempts: int = Field(default=3, ge=1, le=10)
    retry_base_delay_seconds: float = Field(default=1.0, gt=0)
    retry_max_delay_seconds: float = Field(default=30.0, gt=0)
    robots_txt_enabled: bool = True
    user_agent: str = "EconomicWireAI/0.1 (+https://github.com/economic-wire-ai)"


class SettingsConfig(BaseModel):
    brand_name: str = Field(default="Economic Wire AI", min_length=1)
    timezone: str = "Asia/Ho_Chi_Minh"
    cron_schedule: str = "7 * * * *"
    lookback_hours: int = Field(default=48, ge=1, le=336)
    default_post_language: PostLanguage = PostLanguage.EN
    supported_post_languages: list[PostLanguage] = Field(
        default_factory=lambda: [PostLanguage.EN, PostLanguage.VI, PostLanguage.BILINGUAL]
    )
    telegram_enabled: bool = False
    max_notifications_per_run: int = Field(default=5, ge=0, le=100)
    max_notifications_per_day: int = Field(default=10, ge=0, le=500)
    max_ai_calls_per_run: int = Field(default=15, ge=0, le=500)
    max_ai_calls_per_day: int = Field(default=120, ge=0, le=5000)
    max_input_chars: int = Field(default=6000, ge=500, le=50000)
    max_articles_per_source: int = Field(default=25, ge=1, le=200)
    daily_recap_hour_local: int = Field(default=20, ge=0, le=23)
    daily_recap_enabled: bool = True
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    http: HttpConfig = Field(default_factory=HttpConfig)

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown IANA timezone: {value!r}") from exc
        return value


class ScoringWeightsConfig(BaseModel):
    economic_impact: int = Field(default=30, ge=0, le=100)
    reliability_evidence: int = Field(default=30, ge=0, le=100)
    timeliness: int = Field(default=20, ge=0, le=100)
    audience_relevance: int = Field(default=10, ge=0, le=100)
    novelty: int = Field(default=10, ge=0, le=100)

    @model_validator(mode="after")
    def _validate_total(self) -> ScoringWeightsConfig:
        total = (
            self.economic_impact
            + self.reliability_evidence
            + self.timeliness
            + self.audience_relevance
            + self.novelty
        )
        if total != 100:
            raise ValueError(f"Scoring weights must sum to 100, got {total}")
        return self


class ScoringThresholdsConfig(BaseModel):
    breaking_min: int = Field(default=90, ge=0, le=100)
    telegram_min: int = Field(default=70, ge=0, le=100)
    dashboard_min: int = Field(default=50, ge=0, le=100)

    @model_validator(mode="after")
    def _validate_order(self) -> ScoringThresholdsConfig:
        if not (self.dashboard_min <= self.telegram_min <= self.breaking_min):
            raise ValueError(
                "Thresholds must satisfy dashboard_min <= telegram_min <= breaking_min"
            )
        return self


class ScoringConfig(BaseModel):
    weights: ScoringWeightsConfig = Field(default_factory=ScoringWeightsConfig)
    thresholds: ScoringThresholdsConfig = Field(default_factory=ScoringThresholdsConfig)
    priority_topics: list[Topic] = Field(default_factory=list)
    priority_keywords: list[str] = Field(default_factory=list)
    blocking_risk_flags: list[RiskFlag] = Field(default_factory=list)


class AppConfig(BaseModel):
    config_dir: Path
    settings: SettingsConfig
    scoring: ScoringConfig
    sources: list[SourceConfig] = Field(default_factory=list)
    dry_run: bool = True
    telegram_enabled: bool = False
    timezone: str = "Asia/Ho_Chi_Minh"
    default_post_language: PostLanguage = PostLanguage.EN
    log_level: str = "INFO"
    dashboard_url: str = ""
    supabase_url: str | None = None
    supabase_service_role_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str = ""
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: SecretStr | None = None

    def redacted_dict(self) -> dict[str, Any]:
        """Return a JSON-safe configuration dictionary with all secrets masked."""
        return {
            "config_dir": str(self.config_dir),
            "dry_run": self.dry_run,
            "telegram_enabled": self.telegram_enabled,
            "timezone": self.timezone,
            "default_post_language": self.default_post_language.value,
            "log_level": self.log_level,
            "dashboard_url": self.dashboard_url,
            "supabase_url": self.supabase_url,
            "supabase_service_role_key": "***REDACTED***"
            if self.supabase_service_role_key
            else None,
            "gemini_api_key": "***REDACTED***" if self.gemini_api_key else None,
            "gemini_model": self.gemini_model,
            "telegram_bot_token": "***REDACTED***" if self.telegram_bot_token else None,
            "telegram_chat_id": "***REDACTED***" if self.telegram_chat_id else None,
            "settings": self.settings.model_dump(mode="json"),
            "scoring": self.scoring.model_dump(mode="json"),
            "sources_count": len(self.sources),
        }

    def __repr__(self) -> str:
        role_key = "***REDACTED***" if self.supabase_service_role_key else None
        gemini_key = "***REDACTED***" if self.gemini_api_key else None
        tg_token = "***REDACTED***" if self.telegram_bot_token else None
        tg_chat = "***REDACTED***" if self.telegram_chat_id else None
        return (
            "AppConfig("
            f"config_dir={str(self.config_dir)!r}, "
            f"dry_run={self.dry_run!r}, "
            f"telegram_enabled={self.telegram_enabled!r}, "
            f"timezone={self.timezone!r}, "
            f"gemini_model={self.gemini_model!r}, "
            f"supabase_url={self.supabase_url!r}, "
            f"supabase_service_role_key={role_key!r}, "
            f"gemini_api_key={gemini_key!r}, "
            f"telegram_bot_token={tg_token!r}, "
            f"telegram_chat_id={tg_chat!r}, "
            f"sources_count={len(self.sources)})"
        )

    def __str__(self) -> str:
        return self.__repr__()


def _load_yaml_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"Required configuration file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"Configuration file {path} must contain a YAML mapping")
    return data


def _opt_str(env_map: Mapping[str, str], key: str) -> str | None:
    raw = env_map.get(key)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _opt_secret(env_map: Mapping[str, str], key: str) -> SecretStr | None:
    val = _opt_str(env_map, key)
    return SecretStr(val) if val is not None else None


def _opt_int(env_map: Mapping[str, str], key: str) -> int | None:
    val = _opt_str(env_map, key)
    if val is None:
        return None
    try:
        return int(val)
    except ValueError as exc:
        raise ConfigError(f"Environment variable {key} must be an integer, got {val!r}") from exc


def load_config(
    config_dir: str | Path = "config",
    env: Mapping[str, str] | None = None,
) -> AppConfig:
    """Load YAML configs and overlay environment variables without mutating secrets."""
    cfg_path = Path(config_dir)
    env_map: Mapping[str, str] = os.environ if env is None else env

    settings_raw = _load_yaml_dict(cfg_path / "settings.yaml")
    scoring_raw = _load_yaml_dict(cfg_path / "scoring.yaml")
    sources_raw = _load_yaml_dict(cfg_path / "sources.yaml")

    # Apply explicit environment overrides onto settings before validation
    settings_merged = dict(settings_raw)
    int_overrides = {
        "MAX_NOTIFICATIONS_PER_RUN": "max_notifications_per_run",
        "MAX_NOTIFICATIONS_PER_DAY": "max_notifications_per_day",
        "MAX_AI_CALLS_PER_RUN": "max_ai_calls_per_run",
        "MAX_AI_CALLS_PER_DAY": "max_ai_calls_per_day",
        "MAX_INPUT_CHARS": "max_input_chars",
        "MAX_ARTICLES_PER_SOURCE": "max_articles_per_source",
    }
    for env_key, cfg_key in int_overrides.items():
        override_val = _opt_int(env_map, env_key)
        if override_val is not None:
            settings_merged[cfg_key] = override_val

    tz_override = _opt_str(env_map, "TIMEZONE")
    if tz_override is not None:
        settings_merged["timezone"] = tz_override

    lang_override = _opt_str(env_map, "DEFAULT_POST_LANGUAGE")
    if lang_override is not None:
        settings_merged["default_post_language"] = lang_override

    raw_tg_env = _opt_str(env_map, "TELEGRAM_ENABLED")
    if raw_tg_env is not None:
        settings_merged["telegram_enabled"] = parse_bool_strict(raw_tg_env)

    raw_dry_run = _opt_str(env_map, "DRY_RUN")
    dry_run = parse_bool_strict(raw_dry_run) if raw_dry_run is not None else True

    settings = SettingsConfig.model_validate(settings_merged)
    scoring = ScoringConfig.model_validate(scoring_raw)

    source_items = sources_raw.get("sources", [])
    if not isinstance(source_items, list):
        raise ConfigError("sources.yaml 'sources' key must be a list")
    sources = [SourceConfig.model_validate(item) for item in source_items]

    # Ensure source IDs are unique
    seen_ids: set[str] = set()
    for src in sources:
        if src.id in seen_ids:
            raise ConfigError(f"Duplicate source id in sources.yaml: {src.id!r}")
        seen_ids.add(src.id)

    supabase_url = _opt_str(env_map, "SUPABASE_URL")
    dashboard_url = _opt_str(env_map, "DASHBOARD_URL") or ""
    gemini_model = _opt_str(env_map, "GEMINI_MODEL") or ""
    log_level = (_opt_str(env_map, "LOG_LEVEL") or "INFO").upper()

    return AppConfig(
        config_dir=cfg_path,
        settings=settings,
        scoring=scoring,
        sources=sources,
        dry_run=dry_run,
        telegram_enabled=settings.telegram_enabled,
        timezone=settings.timezone,
        default_post_language=settings.default_post_language,
        log_level=log_level,
        dashboard_url=dashboard_url,
        supabase_url=supabase_url,
        supabase_service_role_key=_opt_secret(env_map, "SUPABASE_SERVICE_ROLE_KEY"),
        gemini_api_key=_opt_secret(env_map, "GEMINI_API_KEY"),
        gemini_model=gemini_model,
        telegram_bot_token=_opt_secret(env_map, "TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_opt_secret(env_map, "TELEGRAM_CHAT_ID"),
    )


def _is_missing_or_placeholder(value: str | None) -> bool:
    if value is None:
        return True
    stripped = value.strip()
    if not stripped:
        return True
    lowered = stripped.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def validate_production_secrets(config: AppConfig) -> None:
    """Validate that required production secrets are present and non-placeholder.

    Never includes secret values in error messages.
    """
    missing_or_invalid: list[str] = []

    if _is_missing_or_placeholder(config.supabase_url):
        missing_or_invalid.append("SUPABASE_URL")
    else:
        try:
            validate_http_url(config.supabase_url)
        except ValueError:
            missing_or_invalid.append("SUPABASE_URL")

    if config.supabase_service_role_key is None or _is_missing_or_placeholder(
        config.supabase_service_role_key.get_secret_value()
    ):
        missing_or_invalid.append("SUPABASE_SERVICE_ROLE_KEY")

    if config.gemini_api_key is None or _is_missing_or_placeholder(
        config.gemini_api_key.get_secret_value()
    ):
        missing_or_invalid.append("GEMINI_API_KEY")

    if _is_missing_or_placeholder(config.gemini_model):
        missing_or_invalid.append("GEMINI_MODEL")

    if config.telegram_enabled:
        if config.telegram_bot_token is None or _is_missing_or_placeholder(
            config.telegram_bot_token.get_secret_value()
        ):
            missing_or_invalid.append("TELEGRAM_BOT_TOKEN")
        if config.telegram_chat_id is None or _is_missing_or_placeholder(
            config.telegram_chat_id.get_secret_value()
        ):
            missing_or_invalid.append("TELEGRAM_CHAT_ID")

    if missing_or_invalid:
        raise ConfigError(
            "Missing or placeholder production configuration: "
            + ", ".join(missing_or_invalid)
        )
