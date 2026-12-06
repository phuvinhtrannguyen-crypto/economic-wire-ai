"""X (Twitter) v3 weighted character counting and thread splitting utilities."""

from __future__ import annotations

import re
import unicodedata

MAX_X_WEIGHTED_LENGTH = 280
TRANSFORMED_URL_WEIGHT = 23

# Official twitter-text v3 weight=100 (weight 1) Unicode code-point ranges.
# Code points outside these ranges (including U+1E00..U+1EFF Vietnamese
# precomposed Latin Extended Additional, CJK, and emoji) have weight 2.
_WEIGHT_1_RANGES: tuple[tuple[int, int], ...] = (
    (0x0000, 0x10FF),
    (0x2000, 0x200D),
    (0x2010, 0x201F),
    (0x2032, 0x2037),
)

_URL_PATTERN = re.compile(r'https?://[^\s<>"\'\)]+')
_TRAILING_URL_PUNCT = ".,;:!?)]}\"'"
_EXISTING_THREAD_PREFIX_RE = re.compile(r"^\s*\d+/\d+\s+")
_NON_SPLIT_ABBREV_RE = re.compile(
    r"(?:U\.S|U\.K|E\.U|J\.P|Dr|Mr|Ms|Mrs|St|Inc|Corp|Ltd|Co|vs|approx|e\.g|i\.e|No|Jan|Feb|Mar|Apr|Aug|Sept|Oct|Nov|Dec|[A-Z])\.$"
)


def normalize_nfc(text: str) -> str:
    """Return NFC-normalized Unicode text."""
    return unicodedata.normalize("NFC", text)


def code_point_weight(ch: str) -> int:
    """Return the twitter-text v3 weighted length for a single code point."""
    cp = ord(ch)
    for start, end in _WEIGHT_1_RANGES:
        if start <= cp <= end:
            return 1
    return 2


def extract_url_spans(text: str) -> list[tuple[int, int, str]]:
    """Find HTTP(S) URL spans `(start, end, url)` with trailing sentence punctuation stripped."""
    normalized = normalize_nfc(text)
    spans: list[tuple[int, int, str]] = []
    for match in _URL_PATTERN.finditer(normalized):
        start, _end = match.span()
        raw = match.group(0)
        trimmed = raw.rstrip(_TRAILING_URL_PUNCT)
        if not trimmed or "://" not in trimmed:
            continue
        after_scheme = trimmed.split("://", 1)[1]
        if not after_scheme or after_scheme[0] in {".", "/"}:
            continue
        actual_end = start + len(trimmed)
        spans.append((start, actual_end, trimmed))
    return spans


def extract_urls(text: str) -> list[str]:
    """Return all HTTP(S) URLs found in `text`."""
    return [url for _, _, url in extract_url_spans(text)]


def weighted_x_length(text: str) -> int:
    """Compute X (`twitter-text` v3) weighted length of `text`."""
    if not text:
        return 0
    normalized = normalize_nfc(text)
    spans = extract_url_spans(normalized)

    total = 0
    cursor = 0
    for start, end, _ in spans:
        for ch in normalized[cursor:start]:
            total += code_point_weight(ch)
        total += TRANSFORMED_URL_WEIGHT
        cursor = end

    for ch in normalized[cursor:]:
        total += code_point_weight(ch)
    return total


def is_within_x_limit(text: str, limit: int = MAX_X_WEIGHTED_LENGTH) -> bool:
    """Return True if `weighted_x_length(text) <= limit`."""
    return weighted_x_length(text) <= limit


def _tokenize_preserving_urls_and_numbers(text: str) -> list[str]:
    """Split text into atomic whitespace-delimited tokens, keeping number+unit pairs glued."""
    raw_tokens = text.split()
    if not raw_tokens:
        return []

    unit_suffixes = frozenset(
        {"%", "bps", "pp", "USD", "VND", "EUR", "JPY", "bn", "mn", "tn", "tỷ", "triệu"}
    )
    merged: list[str] = []
    for token in raw_tokens:
        if (
            merged
            and token in unit_suffixes
            and any(c.isdigit() for c in merged[-1])
            and not _URL_PATTERN.match(merged[-1])
        ):
            merged[-1] = f"{merged[-1]} {token}"
        else:
            merged.append(token)
    return merged


def _split_paragraph_into_sentences(paragraph: str) -> list[str]:
    """Split a paragraph into sentences without breaking URLs, numbers, or common abbreviations."""
    url_spans = extract_url_spans(paragraph)
    masked_chars = list(paragraph)
    for start, end, _ in url_spans:
        for idx in range(start, end):
            masked_chars[idx] = "X"
    masked = "".join(masked_chars)

    sentences: list[str] = []
    start_idx = 0
    i = 0
    length = len(paragraph)
    while i < length:
        ch = masked[i]
        if ch in ".!?" and i + 1 < length and masked[i + 1].isspace():
            is_decimal = (
                ch == "."
                and i > 0
                and masked[i - 1].isdigit()
                and (i + 1 < length and masked[i + 1].isdigit())
            )
            if is_decimal:
                i += 1
                continue
            segment_before = paragraph[start_idx : i + 1]
            if ch == "." and _NON_SPLIT_ABBREV_RE.search(segment_before):
                i += 1
                continue
            # Ensure next non-space token starts a likely new sentence or URL
            j = i + 1
            while j < length and masked[j].isspace():
                j += 1
            if j < length:
                sentences.append(paragraph[start_idx : i + 1].strip())
                start_idx = j
                i = j
                continue
        i += 1

    tail = paragraph[start_idx:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _hard_truncate_preserving_tokens(text: str, limit: int) -> str:
    """Truncate text cleanly at token boundaries to fit `limit` without cutting URLs or numbers."""
    normalized = normalize_nfc(text).strip()
    if weighted_x_length(normalized) <= limit:
        return normalized
    if limit <= 0:
        return ""

    tokens = _tokenize_preserving_urls_and_numbers(normalized)
    if not tokens:
        return ""

    # Preserve a trailing URL if present so source attribution stays intact when possible.
    trailing_url: str | None = None
    if len(tokens) > 1 and _URL_PATTERN.fullmatch(tokens[-1].rstrip(_TRAILING_URL_PUNCT)):
        candidate_url = tokens[-1]
        if weighted_x_length(f"… {candidate_url}") <= limit:
            trailing_url = candidate_url
            tokens = tokens[:-1]

    ellipsis = "…"
    reserve = weighted_x_length(f" {trailing_url}") if trailing_url else 0
    body_limit = limit - reserve

    kept: list[str] = []
    for tok in tokens:
        candidate = " ".join([*kept, tok])
        if weighted_x_length(f"{candidate}{ellipsis}") <= body_limit:
            kept.append(tok)
        else:
            break

    if not kept:
        # Single long non-URL token fallback: keep prefix by char weight if not a URL or number
        first = tokens[0]
        if _URL_PATTERN.match(first) or any(ch.isdigit() for ch in first):
            return trailing_url or ""
        acc: list[str] = []
        for ch in first:
            cand = "".join([*acc, ch]) + ellipsis
            if weighted_x_length(cand) <= body_limit:
                acc.append(ch)
            else:
                break
        body = "".join(acc) + ellipsis if acc else ""
    else:
        body = " ".join(kept).rstrip(",;:-") + ellipsis

    if trailing_url:
        combined = f"{body} {trailing_url}".strip()
        if weighted_x_length(combined) <= limit:
            return combined
    return body if weighted_x_length(body) <= limit else ""


def truncate_to_x_limit(text: str, limit: int = MAX_X_WEIGHTED_LENGTH) -> str:
    """Truncate `text` safely within `limit` weighted chars without splitting URLs or numbers."""
    return _hard_truncate_preserving_tokens(text, limit)


def _split_text_into_chunks(text: str, effective_limit: int) -> list[str]:
    """Split text into chunks each <= `effective_limit` weighted chars."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}|\n", text) if p.strip()]
    units: list[str] = []
    for para in paragraphs:
        units.extend(_split_paragraph_into_sentences(para))

    chunks: list[str] = []
    current = ""
    for unit in units:
        if weighted_x_length(unit) <= effective_limit:
            candidate = f"{current} {unit}".strip() if current else unit
            if weighted_x_length(candidate) <= effective_limit:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = unit
            continue

        # Unit itself exceeds effective_limit: split by whole tokens (preserves URLs & numbers)
        if current:
            chunks.append(current)
            current = ""
        tokens = _tokenize_preserving_urls_and_numbers(unit)
        buf: list[str] = []
        for tok in tokens:
            if weighted_x_length(tok) > effective_limit:
                # Never cut inside a URL; drop/skip impossible over-long non-URL chunks via truncate
                if buf:
                    chunks.append(" ".join(buf))
                    buf = []
                if _URL_PATTERN.match(tok):
                    chunks.append(tok)
                else:
                    chunks.append(_hard_truncate_preserving_tokens(tok, effective_limit))
                continue
            cand = " ".join([*buf, tok])
            if weighted_x_length(cand) <= effective_limit:
                buf.append(tok)
            else:
                if buf:
                    chunks.append(" ".join(buf))
                buf = [tok]
        if buf:
            current = " ".join(buf)

    if current:
        chunks.append(current)
    return chunks


def split_into_thread(
    parts: list[str] | str,
    *,
    max_parts: int = 4,
    limit: int = MAX_X_WEIGHTED_LENGTH,
) -> list[str]:
    """Split a post or pre-split sequence into a 1..`max_parts` X thread within `limit`.

    - Preserves URLs and numeric figures (never splits inside a URL or number).
    - Adds `1/N ` prefix ONLY when the resulting thread has > 1 part.
    - Guarantees every returned part has `weighted_x_length(part) <= limit`.
    """
    if max_parts < 1:
        raise ValueError("max_parts must be >= 1")
    if limit < 20:
        raise ValueError("limit must be >= 20")

    if isinstance(parts, str):
        cleaned = normalize_nfc(parts).strip()
        if not cleaned:
            return []
        if is_within_x_limit(cleaned, limit=limit) or max_parts == 1:
            return [truncate_to_x_limit(cleaned, limit)]
        raw_inputs = [cleaned]
    else:
        raw_inputs = [
            _EXISTING_THREAD_PREFIX_RE.sub("", normalize_nfc(item)).strip()
            for item in parts
            if item and normalize_nfc(item).strip()
        ]
        if not raw_inputs:
            return []
        if len(raw_inputs) == 1:
            single = raw_inputs[0]
            if is_within_x_limit(single, limit=limit) or max_parts == 1:
                return [truncate_to_x_limit(single, limit)]

    prefix_reserve = weighted_x_length(f"{max_parts}/{max_parts} ")
    effective_limit = limit - prefix_reserve

    expanded: list[str] = []
    for item in raw_inputs:
        expanded.extend(_split_text_into_chunks(item, effective_limit))

    # Greedily merge adjacent short chunks when beneficial
    merged: list[str] = []
    for chunk in expanded:
        if not merged:
            merged.append(chunk)
            continue
        combined = f"{merged[-1]} {chunk}".strip()
        if weighted_x_length(combined) <= effective_limit:
            merged[-1] = combined
        else:
            merged.append(chunk)

    if len(merged) == 1:
        single_post = merged[0]
        if is_within_x_limit(single_post, limit=limit):
            return [single_post]
        return [truncate_to_x_limit(single_post, limit)]

    if len(merged) > max_parts:
        head = merged[: max_parts - 1]
        tail_combined = " ".join(merged[max_parts - 1 :])
        head.append(_hard_truncate_preserving_tokens(tail_combined, effective_limit))
        merged = [item for item in head if item]

    total = len(merged)
    if total <= 1:
        return merged[:1]

    result: list[str] = []
    for idx, body in enumerate(merged, start=1):
        prefix = f"{idx}/{total} "
        max_body = limit - weighted_x_length(prefix)
        fitted = (
            body
            if weighted_x_length(body) <= max_body
            else _hard_truncate_preserving_tokens(body, max_body)
        )
        result.append(f"{prefix}{fitted}".strip())
    return result
