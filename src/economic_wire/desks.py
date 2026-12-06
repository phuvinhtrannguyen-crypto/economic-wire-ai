"""Country Economic Desks, native output language specifications, and round-robin scheduling."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from economic_wire.models import Topic, VerificationStatus

_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_MD_STRIP_RE = re.compile(r"(?:^#{1,6}\s+|\*\*)", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class CountryDeskSpec:
    """Configuration for a country macroeconomic desk and its native publication language."""

    region: str
    country_name_en: str
    country_name_vi: str
    article_language: str
    language_name_en: str
    card_desk_label: str
    is_cjk: bool
    x_post_char_limit: int
    section_headings: tuple[str, str, str, str]
    length_instruction: str


_EN_HEADINGS = (
    "Key Developments & Data Breakdown",
    "Macroeconomic Context",
    "Policy & Institutional Dynamics",
    "Market & Cross-Asset Implications",
)

_VI_HEADINGS = (
    "Diễn biến Trọng tâm & Bóc tách Số liệu",
    "Bối cảnh Kinh tế Vĩ mô",
    "Động thái Chính sách & Điều hành",
    "Tác động Liên thị trường",
)

_JA_HEADINGS = (
    "主要な動向とデータ分析",
    "マクロ経済の背景",
    "金融政策と制度的動向",
    "市場およびクロスアセットへの影響",
)

COUNTRY_DESKS: dict[str, CountryDeskSpec] = {
    "VN": CountryDeskSpec(
        region="VN",
        country_name_en="Vietnam",
        country_name_vi="Việt Nam",
        article_language="vi",
        language_name_en="Vietnamese (Tiếng Việt)",
        card_desk_label="VIỆT NAM · TIẾNG VIỆT",
        is_cjk=False,
        x_post_char_limit=210,
        section_headings=_VI_HEADINGS,
        length_instruction=(
            "550-750 words total across the 5 prose fields (120-150 Vietnamese words per field; "
            "2-3 minute read)"
        ),
    ),
    "JP": CountryDeskSpec(
        region="JP",
        country_name_en="Japan",
        country_name_vi="Nhật Bản",
        article_language="ja",
        language_name_en="Japanese (日本語)",
        card_desk_label="日本 · 日本語",
        is_cjk=True,
        x_post_char_limit=110,
        section_headings=_JA_HEADINGS,
        length_instruction=(
            "1,350-1,850 Japanese characters total across the 5 prose fields "
            "(280-370 Japanese characters per field; 2-3 minute read in natural Nikkei/Bloomberg "
            "financial Japanese)"
        ),
    ),
    "US": CountryDeskSpec(
        region="US",
        country_name_en="United States",
        country_name_vi="Mỹ",
        article_language="en",
        language_name_en="English",
        card_desk_label="UNITED STATES · EN",
        is_cjk=False,
        x_post_char_limit=240,
        section_headings=_EN_HEADINGS,
        length_instruction=(
            "550-750 words total across the 5 prose fields (120-150 English words per field; "
            "2-3 minute read)"
        ),
    ),
    "EU": CountryDeskSpec(
        region="EU",
        country_name_en="Eurozone",
        country_name_vi="Châu Âu (EU)",
        article_language="en",
        language_name_en="English",
        card_desk_label="EUROZONE · EN",
        is_cjk=False,
        x_post_char_limit=240,
        section_headings=_EN_HEADINGS,
        length_instruction=(
            "550-750 words total across the 5 prose fields (120-150 English words per field; "
            "2-3 minute read)"
        ),
    ),
    "UK": CountryDeskSpec(
        region="UK",
        country_name_en="United Kingdom",
        country_name_vi="Anh (UK)",
        article_language="en",
        language_name_en="English",
        card_desk_label="UNITED KINGDOM · EN",
        is_cjk=False,
        x_post_char_limit=240,
        section_headings=_EN_HEADINGS,
        length_instruction=(
            "550-750 words total across the 5 prose fields (120-150 English words per field; "
            "2-3 minute read)"
        ),
    ),
    "GLOBAL": CountryDeskSpec(
        region="GLOBAL",
        country_name_en="Global Macro",
        country_name_vi="Quốc tế",
        article_language="en",
        language_name_en="English",
        card_desk_label="GLOBAL · EN",
        is_cjk=False,
        x_post_char_limit=240,
        section_headings=_EN_HEADINGS,
        length_instruction=(
            "550-750 words total across the 5 prose fields (120-150 English words per field; "
            "2-3 minute read)"
        ),
    ),
}

# Priority order for country round-robin waves so core national desks never get starved
DESK_PRIORITY_ORDER: tuple[str, ...] = ("VN", "US", "JP", "EU", "UK", "GLOBAL")

TOPIC_LABELS_JA: dict[Topic, str] = {
    Topic.MONETARY_POLICY: "金融政策",
    Topic.INFLATION: "インフレ・物価",
    Topic.JOBS: "雇用・労働",
    Topic.GDP: "GDP・経済成長",
    Topic.FX: "為替・金利",
    Topic.GOLD: "金・貴金属",
    Topic.EQUITIES: "株式市場",
    Topic.CRYPTO: "暗号資産",
    Topic.TRADE: "貿易・通商",
    Topic.CORPORATE: "企業・産業",
    Topic.OTHER: "マクロ経済",
}

VERIFICATION_LABELS_JA: dict[VerificationStatus, str] = {
    VerificationStatus.VERIFIED: "検証済み",
    VerificationStatus.NEEDS_REVIEW: "要確認",
    VerificationStatus.CONFLICTING: "情報相違",
    VerificationStatus.UNVERIFIED: "未検証",
}


def get_country_desk(region: str | None) -> CountryDeskSpec:
    """Resolve CountryDeskSpec for a region code (defaults cleanly to GLOBAL)."""
    norm = (region or "GLOBAL").strip().upper()
    return COUNTRY_DESKS.get(norm, COUNTRY_DESKS["GLOBAL"])


def get_headings_for_language(lang_code: str | None) -> tuple[str, str, str, str]:
    """Return the 4 section headings localized to `lang_code`."""
    code = (lang_code or "en").strip().lower()
    if code == "vi":
        return _VI_HEADINGS
    if code == "ja":
        return _JA_HEADINGS
    return _EN_HEADINGS


def contains_cjk(text: str) -> bool:
    """Return True if `text` contains Japanese/Chinese/Korean glyphs."""
    return bool(_CJK_CHAR_RE.search(text))


def compute_reading_stats(text: str, article_language: str = "en") -> tuple[int, int, str]:
    """Compute `(count, read_minutes, card_pill_label)` in the article's native language."""
    cleaned = _MD_STRIP_RE.sub("", text or "").strip()
    if not cleaned:
        return 0, 1, "EDITORIAL BRIEF"

    lang = (article_language or "en").strip().lower()
    if lang in {"ja", "zh", "ko"} or contains_cjk(cleaned):
        char_count = sum(1 for ch in cleaned if not ch.isspace())
        mins = max(1, round(char_count / 550))
        if lang == "ja":
            return char_count, mins, f"読了 {mins}分 · {char_count}文字"
        return char_count, mins, f"{mins} MIN READ · {char_count} CHARS"

    words = len(cleaned.split())
    mins = max(1, round(words / 220))
    if lang == "vi":
        return words, mins, f"{mins} PHÚT ĐỌC · {words} TỪ"
    return words, mins, f"{mins} MIN READ · {words} WORDS"


def order_by_country_round_robin[T](
    items: Sequence[T],
    region_getter: Callable[[T], str],
) -> list[T]:
    """Interleave pre-sorted items in fair country-desk waves (`VN -> US -> JP -> EU -> UK`)."""
    buckets: dict[str, list[T]] = defaultdict(list)
    for item in items:
        reg = (region_getter(item) or "GLOBAL").strip().upper()
        buckets[reg].append(item)

    ordered_regions = [r for r in DESK_PRIORITY_ORDER if r in buckets] + [
        r for r in buckets if r not in DESK_PRIORITY_ORDER
    ]

    interleaved: list[T] = []
    wave = 0
    while True:
        added_in_wave = False
        for reg in ordered_regions:
            desk_items = buckets[reg]
            if wave < len(desk_items):
                interleaved.append(desk_items[wave])
                added_in_wave = True
        if not added_in_wave:
            break
        wave += 1
    return interleaved
