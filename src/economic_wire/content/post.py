"""X post formatting, thread generation, and safety filtering."""

from __future__ import annotations

import re
from typing import Protocol

from pydantic import BaseModel, Field

from economic_wire.content.x_length import (
    MAX_X_WEIGHTED_LENGTH,
    extract_urls,
    is_within_x_limit,
    normalize_nfc,
    split_into_thread,
    truncate_to_x_limit,
    weighted_x_length,
)
from economic_wire.models import (
    AIEditorOutput,
    EventCluster,
    ScoreBreakdown,
    TrustTier,
    VerificationStatus,
    validate_http_url,
)

_BREAKING_PREFIX_RE = re.compile(
    r"^(?:🚨\s*)?(?:BREAKING(?:\s+NEWS)?|TIN\s+KHẨN|KHẨN(?:\s+CẤP)?)\s*[:\-\u2013\u2014]?\s*",
    re.IGNORECASE,
)
_FINANCIAL_ADVICE_RE = re.compile(
    r"\b(?:buy\s+now|sell\s+now|strong\s+buy|financial\s+advice|guaranteed\s+profit|mua\s+ngay|bán\s+ngay|lệnh\s+mua|lệnh\s+bán|kèo\s+chắc\s+thắng)\b[!.]*",
    re.IGNORECASE,
)
_HASHTAG_RE = re.compile(r"(?<!\w)#[^\s#.,;:!?]+")


class QualityGateResultLike(Protocol):
    """Structural interface compatible with `pipeline.quality_gate.QualityGateResult`."""

    @property
    def score(self) -> ScoreBreakdown: ...


class PostPackage(BaseModel):
    """Packaged X post content across EN, VI, thread, and bilingual modes."""

    post_en: str = Field(min_length=1)
    post_vi: str = Field(min_length=1)
    thread_en: list[str] = Field(default_factory=list)
    thread_vi: list[str] = Field(default_factory=list)
    bilingual_post: str = Field(min_length=1)
    reply_source_text: str = ""
    internal_note_vi: str = ""
    is_breaking: bool = False
    primary_source_url: str | None = None
    weighted_length_en: int = 0
    weighted_length_vi: int = 0
    weighted_length_bilingual: int = 0


def _select_primary_source_url(cluster: EventCluster) -> str | None:
    if not cluster.articles:
        return None
    ordered = sorted(
        cluster.articles,
        key=lambda a: (
            0 if a.trust_tier == TrustTier.OFFICIAL_PRIMARY else 1,
            0 if not a.is_discovery_only else 1,
        ),
    )
    for article in ordered:
        try:
            return validate_http_url(article.canonical_url)
        except ValueError:
            continue
    return None


def _allowed_cluster_urls(cluster: EventCluster) -> set[str]:
    urls: set[str] = set()
    for art in cluster.articles:
        for raw in (art.canonical_url, art.raw_url):
            if raw:
                urls.add(raw.strip())
    return urls


def _strip_disallowed_urls(text: str, allowed_urls: set[str]) -> str:
    cleaned = text
    for url in extract_urls(cleaned):
        if url not in allowed_urls:
            cleaned = cleaned.replace(url, "")
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def _strip_hashtag_spam(text: str, *, max_hashtags: int = 2) -> str:
    matches = list(_HASHTAG_RE.finditer(text))
    if len(matches) <= max_hashtags:
        return text
    # Keep at most `max_hashtags` and remove trailing spam tags
    result = text
    for m in reversed(matches[max_hashtags:]):
        result = result[: m.start()] + result[m.end() :]
    return re.sub(r"[ \t]{2,}", " ", result).strip()


def _sanitize_public_text(
    text: str,
    *,
    internal_note_vi: str,
    allowed_urls: set[str],
    allow_breaking: bool,
) -> str:
    cleaned = normalize_nfc(text).strip()
    if internal_note_vi and internal_note_vi in cleaned:
        cleaned = cleaned.replace(internal_note_vi, "").strip()
    cleaned = _strip_disallowed_urls(cleaned, allowed_urls)
    cleaned = _FINANCIAL_ADVICE_RE.sub("", cleaned)
    cleaned = _strip_hashtag_spam(cleaned, max_hashtags=2)
    cleaned = _BREAKING_PREFIX_RE.sub("", cleaned).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if allow_breaking and cleaned:
        cleaned = f"BREAKING: {cleaned}"
    return cleaned


def _append_source_url(text: str, source_url: str | None) -> str:
    if not source_url:
        return text
    if source_url in extract_urls(text):
        return text
    separator = "\n" if "\n" in text else " "
    return f"{text}{separator}{source_url}".strip()


def _compact_single_post(
    headline: str,
    key_metric: str,
    source_url: str | None,
    *,
    is_breaking: bool,
    limit: int = MAX_X_WEIGHTED_LENGTH,
) -> str:
    base = _BREAKING_PREFIX_RE.sub("", normalize_nfc(headline)).strip()
    if is_breaking and base:
        base = f"BREAKING: {base}"
    if key_metric:
        candidate = f"{base} ({key_metric})"
        if is_within_x_limit(_append_source_url(candidate, source_url), limit=limit):
            base = candidate
    with_url = _append_source_url(base, source_url)
    if is_within_x_limit(with_url, limit=limit):
        return with_url
    return truncate_to_x_limit(with_url, limit=limit)


def _build_language_post_and_thread(
    *,
    raw_post: str,
    raw_thread: list[str],
    headline: str,
    key_metric: str,
    source_url: str | None,
    internal_note_vi: str,
    allowed_urls: set[str],
    is_breaking: bool,
) -> tuple[str, list[str]]:
    base_text = raw_post.strip() or headline.strip()
    cleaned_body = _sanitize_public_text(
        base_text,
        internal_note_vi=internal_note_vi,
        allowed_urls=allowed_urls,
        allow_breaking=is_breaking,
    )
    if not cleaned_body:
        cleaned_body = f"BREAKING: {headline}" if is_breaking else headline

    full_with_url = _append_source_url(cleaned_body, source_url)

    # Process explicit AI thread if multi-part
    cleaned_thread_inputs: list[str] = []
    for idx, part in enumerate(raw_thread):
        sanitized = _sanitize_public_text(
            part,
            internal_note_vi=internal_note_vi,
            allowed_urls=allowed_urls,
            allow_breaking=(is_breaking and idx == 0),
        )
        if sanitized:
            cleaned_thread_inputs.append(sanitized)

    if len(cleaned_thread_inputs) >= 2:
        if source_url and source_url not in " ".join(cleaned_thread_inputs):
            cleaned_thread_inputs[-1] = _append_source_url(cleaned_thread_inputs[-1], source_url)
        thread = split_into_thread(cleaned_thread_inputs, max_parts=4, limit=MAX_X_WEIGHTED_LENGTH)
        single_post = (
            full_with_url
            if is_within_x_limit(full_with_url)
            else _compact_single_post(headline, key_metric, source_url, is_breaking=is_breaking)
        )
        return single_post, thread

    if is_within_x_limit(full_with_url):
        return full_with_url, []

    thread = split_into_thread(full_with_url, max_parts=4, limit=MAX_X_WEIGHTED_LENGTH)
    single_post = _compact_single_post(headline, key_metric, source_url, is_breaking=is_breaking)
    return single_post, thread


def _build_bilingual_post(
    *,
    post_en: str,
    post_vi: str,
    headline_en: str,
    headline_vi: str,
    source_url: str | None,
    is_breaking: bool,
) -> str:
    en_no_url = post_en.replace(source_url, "").strip() if source_url else post_en.strip()
    vi_no_url = post_vi.replace(source_url, "").strip() if source_url else post_vi.strip()
    vi_no_breaking = _BREAKING_PREFIX_RE.sub("", vi_no_url).strip()

    full_candidate = _append_source_url(f"{en_no_url}\n\n{vi_no_breaking}".strip(), source_url)
    if is_within_x_limit(full_candidate):
        return full_candidate

    en_head = _BREAKING_PREFIX_RE.sub("", normalize_nfc(headline_en)).strip()
    if is_breaking:
        en_head = f"BREAKING: {en_head}"
    vi_head = _BREAKING_PREFIX_RE.sub("", normalize_nfc(headline_vi)).strip()

    compact_candidate = _append_source_url(f"{en_head}\n{vi_head}".strip(), source_url)
    if is_within_x_limit(compact_candidate):
        return compact_candidate

    url_reserve = weighted_x_length(f"\n{source_url}") if source_url else 0
    body_budget = MAX_X_WEIGHTED_LENGTH - url_reserve
    half_budget = max(40, (body_budget - 2) // 2)
    en_fit = truncate_to_x_limit(en_head, limit=half_budget)
    vi_budget = body_budget - weighted_x_length(en_fit) - 1
    vi_fit = truncate_to_x_limit(vi_head, limit=max(20, vi_budget))
    assembled = _append_source_url(f"{en_fit}\n{vi_fit}".strip(), source_url)
    return truncate_to_x_limit(assembled, limit=MAX_X_WEIGHTED_LENGTH)


def format_reply_source_line(
    source_name: str,
    source_url: str | None,
    article_language: str = "en",
) -> str:
    """Format Reply #1 citation line keeping external links out of the main X post."""
    label = source_name.strip() or "Official Wire"
    lang = (article_language or "en").strip().lower()
    prefix = "Nguồn" if lang == "vi" else ("出典" if lang == "ja" else "Source")
    if source_url:
        return f"{prefix}: {label} — {source_url}"
    return f"{prefix}: {label}"


def build_post_package(
    cluster: EventCluster,
    ai_output: AIEditorOutput,
    gate_result: QualityGateResultLike,
    *,
    brand_name: str = "Economic Wire AI",
    embed_url_in_main_post: bool = True,
    source_name: str = "",
    article_language: str = "en",
) -> PostPackage:
    """Assemble verified EN/VI/thread/bilingual X posts while isolating internal notes.

    - Adds `BREAKING:` prefix ONLY when `gate_result.score.eligible_breaking` is True
      (verified, total_score >= 90, and zero blocking flags).
    - Separates `potential_impact_vi` into `internal_note_vi` and excludes it from X posts.
    - Attaches only verified URLs belonging to `cluster.articles`.
    """
    _ = brand_name  # Reserved for optional attribution consistency; wire body stays clean.
    score = gate_result.score
    is_breaking = bool(
        score.eligible_breaking
        and score.total_score >= 90
        and not score.blocking_reasons
        and ai_output.verification_status == VerificationStatus.VERIFIED
    )

    internal_note_vi = normalize_nfc(ai_output.potential_impact_vi).strip()
    primary_url = _select_primary_source_url(cluster)
    allowed_urls = _allowed_cluster_urls(cluster)
    if primary_url:
        allowed_urls.add(primary_url)

    metric_hint = normalize_nfc(ai_output.card_metric).strip()
    url_for_body = primary_url if embed_url_in_main_post else None
    resolved_src_name = source_name.strip() or (
        (cluster.articles[0].source_name or cluster.articles[0].source_id)
        if cluster.articles
        else ""
    )
    reply_line = format_reply_source_line(resolved_src_name, primary_url, article_language)

    post_en, thread_en = _build_language_post_and_thread(
        raw_post=ai_output.post_en,
        raw_thread=ai_output.thread_en,
        headline=ai_output.headline_en,
        key_metric=metric_hint,
        source_url=url_for_body,
        internal_note_vi=internal_note_vi,
        allowed_urls=allowed_urls,
        is_breaking=is_breaking,
    )

    post_vi, thread_vi = _build_language_post_and_thread(
        raw_post=ai_output.post_vi,
        raw_thread=ai_output.thread_vi,
        headline=ai_output.headline_vi,
        key_metric=metric_hint,
        source_url=url_for_body,
        internal_note_vi=internal_note_vi,
        allowed_urls=allowed_urls,
        is_breaking=is_breaking,
    )

    bilingual_post = _build_bilingual_post(
        post_en=post_en,
        post_vi=post_vi,
        headline_en=ai_output.headline_en,
        headline_vi=ai_output.headline_vi,
        source_url=url_for_body,
        is_breaking=is_breaking,
    )

    return PostPackage(
        post_en=post_en,
        post_vi=post_vi,
        thread_en=thread_en,
        thread_vi=thread_vi,
        bilingual_post=bilingual_post,
        reply_source_text=reply_line,
        internal_note_vi=internal_note_vi,
        is_breaking=is_breaking,
        primary_source_url=primary_url,
        weighted_length_en=weighted_x_length(post_en),
        weighted_length_vi=weighted_x_length(post_vi),
        weighted_length_bilingual=weighted_x_length(bilingual_post),
    )
