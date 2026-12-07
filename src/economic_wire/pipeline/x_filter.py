"""Pre-AI X-Worthiness gate filtering out non-market fluff, crime/lifestyle, and catalog dumps."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from economic_wire.models import EventCluster, Topic, TrustTier, utc_now

# Off-topic lifestyle / local crime / ceremonial / technical-table noise that kills X engagement
_NON_MARKET_NOISE_RE = re.compile(
    r"(?:"
    r"thịt\s+bò\s+giả|thịt\s+heo\s+nái|thực\s+phẩm\s+bẩn|ngộ\s+độc|bắt\s+giữ\s+hàng\s+giả|"
    r"buôn\s+lậu\s+nhỏ|tai\s+nạn\s+giao\s+thông|cháy\s+nhà|hoa\s+hậu|trúng\s+số|xổ\s+số|"
    r"đoàn\s+lữ\s+hành|khách\s+du\s+lịch\s+đến\s+tham\s+quan|lễ\s+hội\s+ẩm\s+thực|"
    r"educational\s+opportunities|congratulates\s+alaska|commemorative\s+coin|"
    r"nace\s+rev\.?\s*2|datasets?\s+covering\s+construction|construction\s+data\s+indices|"
    r"疑惑の女性|パソコン放置"
    r")",
    re.IGNORECASE,
)

# Concrete macro / financial / market / strategic-tech signals people follow on Financial X
_MARKET_SIGNAL_RE = re.compile(
    r"(?:"
    r"\b(?:fed|fomc|powell|ecb|lagarde|boe|boj|ueda|sbv|nhnn|imf|bis|oecd|treasury|"
    r"rate|rates|interest|inflation|cpi|pce|ppi|gdp|jobs|payrolls|unemployment|labor|labour|"
    r"yield|yields|bond|bonds|dxy|dollar|yen|euro|yuan|fx|gold|bullion|oil|brent|wti|"
    r"tariff|tariffs|trade|exports?|imports?|deficit|surplus|debt|fiscal|stimulus|budget|"
    r"stocks?|equities|s&p|nasdaq|dow|nikkei|vn-?index|etf|bitcoin|btc|crypto|"
    r"ai|semiconductor|chip|chips|nvidia|tsmc|apple|microsoft|capex|earnings|m&a|ipo|bank|banks)\b|"
    r"lãi\s+suất|lạm\s+phát|tỷ\s+giá|ngoại\s+hối|ngân\s+hàng|vàng|sjc|chứng\s+khoán|"
    r"cổ\s+phiếu|trái\s+phiếu|tín\s+dụng|xuất\s+khẩu|nhập\s+khẩu|thuế\s+quan|fdi|"
    r"giải\s+ngân|đầu\s+tư\s+công|bán\s+dẫn|doanh\s+thu|lợi\s+nhuận|vốn\s+hóa|"
    r"日銀|日本銀行|金利|利上げ|利下げ|インフレ|物価|賃金|円安|円高|円相場|為替|国債|利回り|"
    r"株価|日経平均|東証|半導体|決算|買収|関税|輸出|輸入|GDP|景気|財務省"
    r")",
    re.IGNORECASE,
)

_GENERAL_MEDIA_SOURCES = frozenset(
    {
        "vnexpress_kinhdoanh",
        "tuoitre_kinhdoanh",
        "thanhnien_kinhte",
        "nhk_business_ja",
        "bbc_business_uk",
    }
)


def is_cluster_x_worthy(
    cluster: EventCluster,
    *,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Return `(allowed, reason)` deciding if an EventCluster belongs on Financial X."""
    ref_now = now or utc_now()

    # 1. Reject future-dated scheduled launch placeholders (> 18 hours in the future)
    if cluster.event_at is not None and cluster.event_at > ref_now + timedelta(hours=18):
        return False, "future_placeholder_event"

    corpus = " ".join(
        [
            cluster.canonical_title,
            *(f"{a.title} {a.summary_excerpt[:260]}" for a in cluster.articles[:3]),
        ]
    )

    # 2. Reject explicit non-market lifestyle/crime/catalog noise
    if _NON_MARKET_NOISE_RE.search(corpus):
        return False, "non_market_noise"

    # 3. General newspaper feeds must carry a clear macro, market, corporate-finance, or tech signal
    only_general_media = bool(cluster.articles) and all(
        a.source_id in _GENERAL_MEDIA_SOURCES or a.trust_tier == TrustTier.DISCOVERY_ONLY
        for a in cluster.articles
    )
    if only_general_media and not _MARKET_SIGNAL_RE.search(corpus):
        return False, "general_media_missing_market_signal"

    if (
        cluster.topic == Topic.OTHER
        and not cluster.has_official_primary
        and not _MARKET_SIGNAL_RE.search(corpus)
    ):
        return False, "unclassified_non_market_story"

    return True, "ok"
