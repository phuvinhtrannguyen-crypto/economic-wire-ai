"""Outgoing-only Telegram Bot API client with HTML escaping, 429 retry_after, and timeout safety."""

from __future__ import annotations

import html
import json
import logging
import re
from enum import StrEnum
from typing import Any

import httpx
from pydantic import BaseModel, Field, SecretStr

from economic_wire.models import DailyRecapRecord, DraftRecord, validate_http_url

logger = logging.getLogger(__name__)

TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_MESSAGE_LIMIT = 4096
_TOKEN_URL_RE = re.compile(r"(https?://[^/\s]+/bot)([^/\s]+)(/.*)?")


class DeliveryOutcome(StrEnum):
    SENT = "sent"
    RETRYABLE = "retryable"
    PERMANENT = "permanent"
    DELIVERY_UNKNOWN = "delivery_unknown"


class TelegramSendResult(BaseModel):
    """Structured outcome of sending a notification to Telegram."""

    outcome: DeliveryOutcome
    message_ids: list[int] = Field(default_factory=list)
    retry_after_seconds: int | None = None
    error: str = ""


def redact_telegram_secrets(text: str, bot_token: str | None = None) -> str:
    """Redact bot token from any URL or error string before logging or persistence."""
    cleaned = _TOKEN_URL_RE.sub(r"\1***REDACTED***\3", text)
    if bot_token:
        cleaned = cleaned.replace(bot_token, "***REDACTED***")
    return cleaned


def build_inline_keyboard(
    dashboard_url: str | None, source_url: str | None
) -> dict[str, Any] | None:
    """Build inline URL keyboard with only validated HTTP(S) links and zero callback_data."""
    buttons: list[dict[str, str]] = []
    if dashboard_url:
        try:
            valid_dash = validate_http_url(dashboard_url)
            buttons.append({"text": "Mở bản tin trên Dashboard", "url": valid_dash})
        except ValueError:
            pass
    if source_url:
        try:
            valid_src = validate_http_url(source_url)
            buttons.append({"text": "Xem nguồn", "url": valid_src})
        except ValueError:
            pass
    if not buttons:
        return None
    return {"inline_keyboard": [buttons]}


def _render_html_from_plain(text: str) -> str:
    """Format plain text safely as Telegram HTML, bolding the first non-empty line."""
    lines = [line for line in text.strip().splitlines()]
    if not lines:
        return ""
    header = html.escape(lines[0].strip(), quote=False)
    if len(lines) == 1:
        return f"<b>{header}</b>"
    body = html.escape("\n".join(lines[1:]).strip(), quote=False)
    if not body:
        return f"<b>{header}</b>"
    return f"<b>{header}</b>\n\n{body}"


def _build_short_photo_caption_html(text: str, max_len: int = TELEGRAM_CAPTION_LIMIT) -> str:
    """Create a short HTML caption strictly <= `max_len` without splitting HTML tags/entities."""
    first_line = next(
        (line.strip() for line in text.splitlines() if line.strip()),
        "Economic Wire AI",
    )
    plain = first_line
    while True:
        candidate = f"<b>{html.escape(plain, quote=False)}</b>"
        if len(candidate) <= max_len:
            return candidate
        if len(plain) <= 10:
            return "<b>Economic Wire AI</b>"
        # Trim plain text progressively before escaping so HTML entities/tags stay intact
        cut = max(8, int(len(plain) * 0.8))
        plain = plain[:cut].rstrip() + "..."


def _split_plain_to_html_chunks(
    text: str, max_html_len: int = TELEGRAM_MESSAGE_LIMIT
) -> list[str]:
    """Split plain text into chunks whose HTML-escaped representation fits Telegram limits."""
    full_html = _render_html_from_plain(text)
    if len(full_html) <= max_html_len:
        return [full_html] if full_html else []

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current_parts: list[str] = []

    for idx, para in enumerate(paragraphs):
        candidate_plain = "\n\n".join([*current_parts, para])
        candidate_html = (
            _render_html_from_plain(candidate_plain)
            if not chunks
            else html.escape(candidate_plain, quote=False)
        )
        if len(candidate_html) <= max_html_len:
            current_parts.append(para)
            continue

        if current_parts:
            flush_plain = "\n\n".join(current_parts)
            chunks.append(
                _render_html_from_plain(flush_plain)
                if not chunks
                else html.escape(flush_plain, quote=False)
            )
            current_parts = []

        # Single paragraph exceeds max_html_len: slice plain words safely
        words = para.split()
        buf: list[str] = []
        for word in words:
            trial = " ".join([*buf, word])
            trial_html = (
                _render_html_from_plain(trial)
                if (not chunks and idx == 0)
                else html.escape(trial, quote=False)
            )
            if len(trial_html) <= max_html_len:
                buf.append(word)
            else:
                if buf:
                    text_part = " ".join(buf)
                    chunks.append(
                        _render_html_from_plain(text_part)
                        if not chunks
                        else html.escape(text_part, quote=False)
                    )
                    buf = [word]
                else:
                    # Extremely long single token
                    trimmed = word[: max(32, max_html_len // 2)]
                    chunks.append(html.escape(trimmed, quote=False))
                    buf = []
        if buf:
            current_parts.append(" ".join(buf))

    if current_parts:
        flush_plain = "\n\n".join(current_parts)
        chunks.append(
            _render_html_from_plain(flush_plain)
            if not chunks
            else html.escape(flush_plain, quote=False)
        )
    return chunks


def format_draft_telegram_text(draft: DraftRecord) -> str:
    """Format a verified draft into crisp 100% English editorial text for Telegram."""
    prefix = "[BREAKING] " if draft.is_breaking else ""
    lines: list[str] = [f"{prefix}{draft.headline_en}"]
    if draft.headline_vi and draft.headline_vi.strip().lower() != draft.headline_en.strip().lower():
        lines.append(draft.headline_vi.strip())
    lines.append(f"Executive Brief: {draft.summary_vi}")
    if draft.card_metric:
        lines.append(f"Key Metric: {draft.card_metric}")
    if draft.article_en.strip():
        words = len(draft.article_en.split())
        mins = max(1, round(words / 220))
        lines.append(f"Full Article Ready: {words} words (~{mins} min read)")
    elif draft.post_en:
        lines.append(f"X Wire:\n{draft.post_en}")
    source_label = draft.primary_source_name or draft.primary_source_url
    lines.append(f"Score: {draft.score.total_score}/100 | Source: {source_label}")
    return "\n".join(lines)


def format_recap_telegram_text(recap: DailyRecapRecord) -> str:
    """Format a daily recap into plain structured text ready for Telegram HTML escaping."""
    lines: list[str] = [
        recap.headline_vi,
        recap.summary_vi,
    ]
    if recap.post_en:
        lines.append(f"X (EN):\n{recap.post_en}")
    return "\n".join(lines)


class TelegramClient:
    """Async outgoing-only Telegram Bot API client."""

    def __init__(
        self,
        bot_token: str | SecretStr,
        chat_id: str | SecretStr,
        *,
        base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        raw_token = (
            bot_token.get_secret_value()
            if isinstance(bot_token, SecretStr)
            else bot_token
        ).strip()
        raw_chat_id = (
            chat_id.get_secret_value()
            if isinstance(chat_id, SecretStr)
            else chat_id
        ).strip()
        if not raw_token:
            raise ValueError("Telegram bot token must not be empty")
        if not raw_chat_id:
            raise ValueError("Telegram chat ID must not be empty")

        self._bot_token = raw_token
        self._chat_id = raw_chat_id
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._http_client = http_client

    def _endpoint(self, method: str) -> str:
        return f"{self._base_url}/bot{self._bot_token}/{method}"

    def _safe_error(self, exc_or_msg: object) -> str:
        return redact_telegram_secrets(str(exc_or_msg), self._bot_token)[:500]

    def _classify_http_response(self, resp: httpx.Response) -> TelegramSendResult:
        try:
            payload = resp.json()
        except ValueError:
            payload = {}

        if resp.status_code == 200 and isinstance(payload, dict) and payload.get("ok"):
            result_obj = payload.get("result") or {}
            msg_id = result_obj.get("message_id") if isinstance(result_obj, dict) else None
            ids = [int(msg_id)] if msg_id is not None else []
            return TelegramSendResult(outcome=DeliveryOutcome.SENT, message_ids=ids)

        if resp.status_code == 429:
            params = payload.get("parameters", {}) if isinstance(payload, dict) else {}
            raw_retry = params.get("retry_after", 5) if isinstance(params, dict) else 5
            try:
                retry_after = max(1, int(raw_retry))
            except (TypeError, ValueError):
                retry_after = 5
            desc = (
                payload.get("description", "Too Many Requests")
                if isinstance(payload, dict)
                else "Too Many Requests"
            )
            return TelegramSendResult(
                outcome=DeliveryOutcome.RETRYABLE,
                retry_after_seconds=retry_after,
                error=self._safe_error(f"HTTP 429: {desc}"),
            )

        if resp.status_code >= 500:
            desc = (
                payload.get("description", resp.text[:200])
                if isinstance(payload, dict)
                else resp.text[:200]
            )
            return TelegramSendResult(
                outcome=DeliveryOutcome.RETRYABLE,
                error=self._safe_error(f"HTTP {resp.status_code}: {desc}"),
            )

        desc = (
            payload.get("description", resp.text[:200])
            if isinstance(payload, dict)
            else resp.text[:200]
        )
        return TelegramSendResult(
            outcome=DeliveryOutcome.PERMANENT,
            error=self._safe_error(f"HTTP {resp.status_code}: {desc}"),
        )

    async def _post_with_client(
        self,
        client: httpx.AsyncClient,
        method: str,
        *,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> TelegramSendResult:
        url = self._endpoint(method)
        try:
            if files is not None:
                resp = await client.post(url, data=data, files=files)
            else:
                resp = await client.post(url, json=json_body)
            return self._classify_http_response(resp)
        except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
            msg = self._safe_error(exc)
            logger.warning("Telegram connection failure on %s: %s", method, msg)
            return TelegramSendResult(outcome=DeliveryOutcome.RETRYABLE, error=msg)
        except (httpx.TimeoutException, httpx.RemoteProtocolError) as exc:
            msg = self._safe_error(exc)
            logger.warning(
                "Telegram delivery unknown after request dispatch on %s: %s", method, msg
            )
            return TelegramSendResult(outcome=DeliveryOutcome.DELIVERY_UNKNOWN, error=msg)
        except httpx.HTTPError as exc:
            msg = self._safe_error(exc)
            logger.warning("Telegram HTTP transport error on %s: %s", method, msg)
            return TelegramSendResult(outcome=DeliveryOutcome.RETRYABLE, error=msg)

    async def send_notification(
        self,
        *,
        message_text: str,
        photo_bytes: bytes | None = None,
        dashboard_url: str | None = None,
        source_url: str | None = None,
        chat_id: str | None = None,
    ) -> TelegramSendResult:
        """Send photo+caption or text message to Telegram with inline URL buttons."""
        target_chat = (chat_id or self._chat_id).strip()
        keyboard = build_inline_keyboard(dashboard_url, source_url)
        html_body = _render_html_from_plain(message_text)

        async def _execute(client: httpx.AsyncClient) -> TelegramSendResult:
            sent_ids: list[int] = []

            if photo_bytes:
                if len(html_body) <= TELEGRAM_CAPTION_LIMIT:
                    form_data: dict[str, Any] = {
                        "chat_id": target_chat,
                        "caption": html_body,
                        "parse_mode": "HTML",
                    }
                    if keyboard is not None:
                        form_data["reply_markup"] = json.dumps(keyboard)
                    res = await self._post_with_client(
                        client,
                        "sendPhoto",
                        data=form_data,
                        files={"photo": ("card.png", photo_bytes, "image/png")},
                    )
                    return res

                # Caption > 1024 chars: send photo with short header, then full text via sendMessage
                short_caption = _build_short_photo_caption_html(
                    message_text, TELEGRAM_CAPTION_LIMIT
                )
                photo_res = await self._post_with_client(
                    client,
                    "sendPhoto",
                    data={
                        "chat_id": target_chat,
                        "caption": short_caption,
                        "parse_mode": "HTML",
                    },
                    files={"photo": ("card.png", photo_bytes, "image/png")},
                )
                if photo_res.outcome != DeliveryOutcome.SENT:
                    return photo_res
                sent_ids.extend(photo_res.message_ids)

            chunks = _split_plain_to_html_chunks(message_text, TELEGRAM_MESSAGE_LIMIT)
            for idx, chunk in enumerate(chunks):
                payload: dict[str, Any] = {
                    "chat_id": target_chat,
                    "text": chunk,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                }
                if keyboard is not None and idx == len(chunks) - 1:
                    payload["reply_markup"] = keyboard

                msg_res = await self._post_with_client(client, "sendMessage", json_body=payload)
                if msg_res.outcome != DeliveryOutcome.SENT:
                    if sent_ids and msg_res.outcome == DeliveryOutcome.RETRYABLE:
                        # Photo already sent; avoid duplicate photo resends
                        return TelegramSendResult(
                            outcome=DeliveryOutcome.DELIVERY_UNKNOWN,
                            message_ids=sent_ids,
                            error=f"Partial send after photo: {msg_res.error}",
                        )
                    msg_res.message_ids = sent_ids + msg_res.message_ids
                    return msg_res
                sent_ids.extend(msg_res.message_ids)

            return TelegramSendResult(outcome=DeliveryOutcome.SENT, message_ids=sent_ids)

        if self._http_client is not None:
            return await _execute(self._http_client)
        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            return await _execute(client)
