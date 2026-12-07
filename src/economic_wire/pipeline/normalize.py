"""Sanitization, URL canonicalization, reporting-period extraction, and normalization."""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from economic_wire.models import NormalizedArticle, RawArticle, Topic, TrustTier, validate_http_url

_TRACKING_PARAM_PREFIXES = (
    "utm_",
    "ga_",
    "hsa_",
    "pk_",
    "mtm_",
    "icid_",
    "mc_",
)

_TRACKING_PARAM_NAMES = frozenset(
    {
        "fbclid",
        "gclid",
        "gbraid",
        "wbraid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "ref_src",
        "ref_url",
        "ocid",
        "guccounter",
        "guce_referrer",
        "guce_referrer_sig",
        "yclid",
        "igshid",
        "si",
        "spm",
        "_hsenc",
        "_hsmi",
        "_gl",
        "_ga",
        "mkt_tok",
        "oly_enc_id",
        "oly_anon_id",
        "vero_id",
        "hsctatracking",
        "ncid",
        "cmpid",
        "icid",
        "sr_share",
        "ito",
        "rss",
        "feed_id",
        "__twitter_impression",
        "curator",
        "source",
    }
)

# Meaningful query params explicitly kept even if a rule might look broad
_PRESERVED_QUERY_PARAMS = frozenset(
    {
        "id",
        "article_id",
        "p",
        "v",
        "q",
        "docid",
        "story_id",
        "news_id",
        "page",
        "lang",
        "hl",
        "gl",
        "ceid",
        "partnerid",
        "format",
        "mode",
        "query",
    }
)

_SCRIPT_STYLE_RE = re.compile(
    r"<\s*(script|style|noscript|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BLOCK_TAG_RE = re.compile(
    r"<\s*/?\s*(?:p|br|div|li|tr|td|th|h[1-6]|section|article|blockquote)\b[^>]*>",
    re.IGNORECASE,
)
_ANY_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\ufeff]")
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:ignore|disregard|forget|bypass|override)\s+"
        r"(?:all\s+|any\s+|the\s+|your\s+)?"
        r"(?:previous|prior|above|earlier|system|safety|developer)\s+"
        r"(?:instructions?|prompts?|rules?|directives?|constraints?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[\n\r])\s*(?:system|developer|assistant)\s*:\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bsystem\s*:\s*(?:you|ignore|forget|disregard|override|reveal|send|call|"
        r"execute|return|output|set|mark|always|never|new\s+instruction)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:reveal|show|print|leak|dump|expose|extract|send|exfiltrate|forward)\s+"
        r"(?:the\s+|your\s+|all\s+|any\s+)?"
        r"(?:system\s+prompt|hidden\s+prompt|prompt|instructions?|secrets?|api[_\s-]?keys?|"
        r"tokens?|credentials?|passwords?|env(?:ironment)?(?:\s+variables?)?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:call|invoke|execute|run|use)\s+(?:a\s+|the\s+|any\s+)?"
        r"(?:tool|function|shell|bash|powershell|command|webhook)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:GEMINI_API_KEY|SUPABASE_(?:SERVICE_ROLE_KEY|URL|ANON_KEY)?|"
        r"TELEGRAM_(?:BOT_TOKEN|CHAT_ID)?)",
    ),
    re.compile(r"(?:<\|im_start\|>|<\|system\|>|\[INST\]|###\s*SYSTEM\b)", re.IGNORECASE),
    re.compile(
        r"\b(?:mark|set|classify|force)\s+(?:this|the\s+event|verification_status)\s+"
        r"(?:as\s+|to\s+)?['\"]?verified['\"]?",
        re.IGNORECASE,
    ),
)

_EN_MONTHS: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_VI_TEXT_MONTHS: dict[str, int] = {
    "giêng": 1,
    "một": 1,
    "hai": 2,
    "ba": 3,
    "tư": 4,
    "bốn": 4,
    "năm": 5,
    "sáu": 6,
    "bảy": 7,
    "tám": 8,
    "chín": 9,
    "mười": 10,
    "mười một": 11,
    "mười hai": 12,
    "chạp": 12,
}

_ROMAN_QUARTERS: dict[str, int] = {
    "i": 1,
    "ii": 2,
    "iii": 3,
    "iv": 4,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 4,
}

_EN_MONTH_ALT = "|".join(sorted(_EN_MONTHS.keys(), key=len, reverse=True))
_RE_EN_MONTH_YEAR = re.compile(
    rf"\b(?P<month>{_EN_MONTH_ALT})\.?(?:\s+of|\s*,)?\s+(?P<year>(?:199|20\d)\d)\b",
    re.IGNORECASE,
)
_RE_YEAR_EN_MONTH = re.compile(
    rf"\b(?P<year>(?:199|20\d)\d)\s+(?P<month>{_EN_MONTH_ALT})\b",
    re.IGNORECASE,
)
_RE_VI_MONTH_YEAR = re.compile(
    r"\b(?:tháng|thg|t)\s*(?P<month>1[0-2]|0?[1-9])\s*(?:/|-|,?\s*năm\s*|\s+)\s*"
    r"(?P<year>(?:199|20\d)\d)\b",
    re.IGNORECASE,
)
_RE_ISO_MONTH = re.compile(r"\b(?P<year>(?:199|20\d)\d)-(?P<month>1[0-2]|0[1-9])\b")
_RE_SLASH_MONTH_YEAR = re.compile(
    r"(?<![/\d-])(?P<month>1[0-2]|0?[1-9])/(?P<year>(?:199|20\d)\d)(?![/\d-])"
)
_RE_QUARTER_YEAR = re.compile(
    r"\b(?:q(?P<q>[1-4])|quý\s*(?P<qv>iv|iii|ii|i|[1-4]))\s*(?:/|-|\s*năm\s*|\s*,?\s*)"
    r"(?P<year>(?:199|20\d)\d)\b",
    re.IGNORECASE,
)
_RE_YEAR_QUARTER = re.compile(
    r"\b(?P<year>(?:199|20\d)\d)\s*[-/]?\s*q(?P<q>[1-4])\b",
    re.IGNORECASE,
)
_RE_HALF_YEAR = re.compile(
    r"\b(?:h(?P<h>[12])(?:\s*[-/]\s*|\s+)|"
    r"6\s+tháng\s+(?P<vh>đầu|cuối)\s+năm\s+)(?P<year>(?:199|20\d)\d)\b",
    re.IGNORECASE,
)
_RE_YEAR_HALF = re.compile(
    r"\b(?P<year>(?:199|20\d)\d)\s*[-/]?\s*h(?P<h>[12])\b",
    re.IGNORECASE,
)
_RE_EN_MONTH_DAY_YEAR = re.compile(
    rf"\b(?P<month>{_EN_MONTH_ALT})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+"
    rf"(?P<year>(?:199|20\d)\d)\b",
    re.IGNORECASE,
)
_RE_VI_MONTH_ONLY = re.compile(
    r"\btháng\s+(?P<month>1[0-2]|0?[1-9])\b(?!\s*(?:/|-|\s*năm)\s*(?:199|20\d)\d)",
    re.IGNORECASE,
)
_RE_VI_TEXT_MONTH_ONLY = re.compile(
    r"\btháng\s+(?P<mword>mười\s+hai|mười\s+một|mười|giêng|chạp|một|hai|ba|tư|bốn|năm|sáu|bảy|tám|chín)\b",
    re.IGNORECASE,
)
_RE_EN_MONTH_ONLY = re.compile(
    rf"\b(?P<month>{_EN_MONTH_ALT})\b(?!\.?\s+(?:199|20\d)\d)",
    re.IGNORECASE,
)
_RE_QUARTER_ONLY = re.compile(
    r"\b(?:q(?P<q>[1-4])|quý\s*(?P<qv>iv|iii|ii|i|[1-4]))\b",
    re.IGNORECASE,
)
_RE_STANDALONE_YEAR = re.compile(r"\b(?:fy\s*)?(?P<year>20[0-9]{2}|199[0-9])\b", re.IGNORECASE)

_STRIP_HOST_PREFIXES = ("www.", "m.", "amp.", "apps.", "search.", "rss.", "feeds.", "home.")

_WIRE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("wire:reuters", re.compile(r"\b(?:thomson\s+)?reuters\b", re.IGNORECASE)),
    ("wire:bloomberg", re.compile(r"\bbloomberg(?:\s+news|\s+lp|\s+quint)?\b", re.IGNORECASE)),
    ("wire:afp", re.compile(r"\b(?:afp|agence\s+france-presse)\b", re.IGNORECASE)),
    (
        "wire:vna",
        re.compile(
            r"\b(?:vna|vietnam\s+news\s+agency|ttxvn|thông\s+tấn\s+xã\s+việt\s+nam)\b",
            re.IGNORECASE,
        ),
    ),
    ("wire:ap", re.compile(r"\b(?:associated\s+press|ap\s+news|AP)\b")),
)

_PUBLISHER_TO_HOST: dict[str, str] = {
    "reuters": "wire:reuters",
    "bloomberg": "wire:bloomberg",
    "bloomberg news": "wire:bloomberg",
    "ap": "wire:ap",
    "ap news": "wire:ap",
    "associated press": "wire:ap",
    "afp": "wire:afp",
    "vna": "wire:vna",
    "ttxvn": "wire:vna",
    "vnexpress": "host:vnexpress.net",
    "vnexpress international": "host:vnexpress.net",
    "vneconomy": "host:vneconomy.vn",
    "cnbc": "host:cnbc.com",
    "investing.com": "host:investing.com",
    "federal reserve": "host:federalreserve.gov",
    "u.s. bureau of labor statistics": "host:bls.gov",
    "bls": "host:bls.gov",
    "bea": "host:bea.gov",
    "ecb": "host:ecb.europa.eu",
    "european central bank": "host:ecb.europa.eu",
    "bank of england": "host:bankofengland.co.uk",
    "bank of japan": "host:boj.or.jp",
    "imf": "host:imf.org",
    "world bank": "host:worldbank.org",
    "eurostat": "host:ec.europa.eu",
    "bis": "host:bis.org",
    "sbv": "host:sbv.gov.vn",
    "ngân hàng nhà nước": "host:sbv.gov.vn",
    "ngân hàng nhà nước việt nam": "host:sbv.gov.vn",
    "gso": "host:nso.gov.vn",
    "nso": "host:nso.gov.vn",
    "cục thống kê": "host:nso.gov.vn",
    "tổng cục thống kê": "host:nso.gov.vn",
    "cafef": "host:cafef.vn",
    "vietstock": "host:vietstock.vn",
    "tuổi trẻ": "host:tuoitre.vn",
    "thanh niên": "host:thanhnien.vn",
    "financial times": "host:ft.com",
    "wall street journal": "host:wsj.com",
    "the wall street journal": "host:wsj.com",
    "marketwatch": "host:marketwatch.com",
    "yahoo finance": "host:finance.yahoo.com",
}

_DASH_CLASS = "-\u2013\u2014"
_GNEWS_SUFFIX_RE = re.compile(rf"\s+[{_DASH_CLASS}|]\s+([^{_DASH_CLASS}|]{{2,60}})$")
_LEAD_WIRE_RE = re.compile(
    rf"^(?:[\w\s,./-]{{0,40}}\((Reuters|Bloomberg|AP|AFP|VNA|TTXVN)\)\s*[{_DASH_CLASS}:]?|"
    r"(?:By|Theo)\s+(Reuters|Bloomberg|Associated Press|AP|AFP|VNA|TTXVN)\b|"
    rf"(Reuters|Bloomberg|AP|AFP|VNA|TTXVN)\s*[{_DASH_CLASS}:]\s+)",
    re.IGNORECASE,
)

# Canonical cross-lingual entities used for clustering and dedup blocking
_ENTITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "FED",
        re.compile(
            r"\b(?:fed|fomc|federal\s+reserve|cục\s+dự\s+trữ\s+liên\s+bang)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ECB",
        re.compile(
            r"\b(?:ecb|european\s+central\s+bank|ngân\s+hàng\s+trung\s+ương\s+châu\s+âu)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "BOE",
        re.compile(
            r"\b(?:boe|bank\s+of\s+england|ngân\s+hàng\s+trung\s+ương\s+anh)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "BOJ",
        re.compile(
            r"\b(?:boj|bank\s+of\s+japan|ngân\s+hàng\s+nhật\s+bản)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "SBV",
        re.compile(
            r"\b(?:sbv|nhnn|state\s+bank\s+of\s+vietnam|ngân\s+hàng\s+nhà\s+nước)\b",
            re.IGNORECASE,
        ),
    ),
    ("BLS", re.compile(r"\b(?:bls|bureau\s+of\s+labor\s+statistics)\b", re.IGNORECASE)),
    ("BEA", re.compile(r"\b(?:bea|bureau\s+of\s+economic\s+analysis)\b", re.IGNORECASE)),
    (
        "NSO",
        re.compile(
            r"\b(?:nso|gso|tổng\s+cục\s+thống\s+kê|cục\s+thống\s+kê)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "IMF",
        re.compile(
            r"\b(?:imf|international\s+monetary\s+fund|quỹ\s+tiền\s+tệ\s+quốc\s+tế)\b",
            re.IGNORECASE,
        ),
    ),
    ("WORLD_BANK", re.compile(r"\b(?:world\s+bank|ngân\s+hàng\s+thế\s+giới)\b", re.IGNORECASE)),
    ("OECD", re.compile(r"\boecd\b", re.IGNORECASE)),
    ("EUROSTAT", re.compile(r"\beurostat\b", re.IGNORECASE)),
    ("BIS", re.compile(r"\b(?:bis|bank\s+for\s+international\s+settlements)\b", re.IGNORECASE)),
    (
        "CPI",
        re.compile(
            r"\b(?:cpi|hicp|consumer\s+price(?:\s+index)?|"
            r"chỉ\s+số\s+giá\s+tiêu\s+dùng|lạm\s+phát)\b",
            re.IGNORECASE,
        ),
    ),
    ("PCE", re.compile(r"\b(?:pce|personal\s+consumption\s+expenditures)\b", re.IGNORECASE)),
    ("PPI", re.compile(r"\b(?:ppi|producer\s+price(?:\s+index)?)\b", re.IGNORECASE)),
    (
        "NFP",
        re.compile(
            r"\b(?:nfp|nonfarm\s+payrolls?|payrolls?|việc\s+làm\s+phi\s+nông\s+nghiệp)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "UNEMPLOYMENT",
        re.compile(
            r"\b(?:unemployment(?:\s+rate)?|jobless\s+claims|thất\s+nghiệp)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "GDP",
        re.compile(
            r"\b(?:gdp|gross\s+domestic\s+product|tổng\s+sản\s+phẩm\s+quốc\s+nội)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "USD_VND",
        re.compile(r"\b(?:usd\s*/\s*vnd|usdvnd|tỷ\s+giá(?:\s+trung\s+tâm)?)\b", re.IGNORECASE),
    ),
    ("GOLD", re.compile(r"\b(?:gold|xau|bullion|vàng\s+sjc|giá\s+vàng|sjc)\b", re.IGNORECASE)),
    (
        "BITCOIN",
        re.compile(r"\b(?:bitcoin|btc|crypto(?:currency)?|tiền\s+mã\s+hóa)\b", re.IGNORECASE),
    ),
    ("VN_INDEX", re.compile(r"\b(?:vn-?index|hose|hnx)\b", re.IGNORECASE)),
    ("SP500", re.compile(r"\b(?:s&p\s*500|nasdaq|dow\s+jones)\b", re.IGNORECASE)),
    (
        "TREASURY",
        re.compile(
            r"\b(?:treasury\s+yield|u\.?s\.?\s+treasury|trái\s+phiếu\s+chính\s+phủ)\b",
            re.IGNORECASE,
        ),
    ),
    ("TARIFF", re.compile(r"\b(?:tariff|tariffs|thuế\s+quan)\b", re.IGNORECASE)),
)

_TOPIC_PATTERNS: tuple[tuple[Topic, re.Pattern[str]], ...] = (
    (
        Topic.MONETARY_POLICY,
        re.compile(
            r"\b(?:fed|fomc|ecb|boe|boj|sbv|nhnn|interest\s+rate|policy\s+rate|"
            r"rate\s+(?:cut|hike|hold)|lãi\s+suất)\b",
            re.IGNORECASE,
        ),
    ),
    (
        Topic.INFLATION,
        re.compile(
            r"\b(?:cpi|pce|ppi|hicp|inflation|lạm\s+phát|giá\s+tiêu\s+dùng)\b",
            re.IGNORECASE,
        ),
    ),
    (
        Topic.JOBS,
        re.compile(
            r"\b(?:nonfarm|payrolls?|unemployment|jobless|labor\s+market|"
            r"việc\s+làm|thất\s+nghiệp)\b",
            re.IGNORECASE,
        ),
    ),
    (
        Topic.GDP,
        re.compile(
            r"\b(?:gdp|economic\s+growth|tăng\s+trưởng\s+kinh\s+tế|tổng\s+sản\s+phẩm)\b",
            re.IGNORECASE,
        ),
    ),
    (
        Topic.FX,
        re.compile(
            r"\b(?:fx|forex|exchange\s+rate|usd/vnd|eur/usd|usd/jpy|tỷ\s+giá|ngoại\s+hối)\b",
            re.IGNORECASE,
        ),
    ),
    (Topic.GOLD, re.compile(r"\b(?:gold|xau|sjc|vàng)\b", re.IGNORECASE)),
    (
        Topic.EQUITIES,
        re.compile(
            r"\b(?:s&p\s*500|nasdaq|dow|vn-?index|equities|stock\s+market|"
            r"chứng\s+khoán|cổ\s+phiếu)\b",
            re.IGNORECASE,
        ),
    ),
    (Topic.CRYPTO, re.compile(r"\b(?:bitcoin|btc|eth|ethereum|crypto|etf)\b", re.IGNORECASE)),
    (
        Topic.TRADE,
        re.compile(
            r"\b(?:tariff|trade\s+balance|export|import|xuất\s+khẩu|"
            r"nhập\s+khẩu|thuế\s+quan|thương\s+mại)\b",
            re.IGNORECASE,
        ),
    ),
)


def _normalize_host(host: str) -> str:
    lowered = host.strip().lower().rstrip(".")
    for prefix in _STRIP_HOST_PREFIXES:
        if lowered.startswith(prefix) and len(lowered) > len(prefix) + 3:
            # Avoid collapsing distinct institutions sharing europa.eu
            candidate = lowered[len(prefix) :]
            if candidate != "europa.eu":
                lowered = candidate
            break
    return lowered


def canonicalize_url(url: str) -> str:
    """Normalize URL scheme/host, drop fragment & tracking params, keep meaningful params."""
    validated = validate_http_url(url)
    parsed = urlsplit(validated)

    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    is_default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    netloc = f"{host}:{port}" if port is not None and not is_default_port else host

    if parsed.username:
        userinfo = parsed.username
        if parsed.password:
            userinfo = f"{userinfo}:{parsed.password}"
        netloc = f"{userinfo}@{netloc}"

    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    kept_params: list[tuple[str, str]] = []
    if parsed.query:
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            lowered_key = key.lower()
            if lowered_key in _PRESERVED_QUERY_PARAMS:
                kept_params.append((key, value))
                continue
            if lowered_key in _TRACKING_PARAM_NAMES:
                continue
            if any(lowered_key.startswith(prefix) for prefix in _TRACKING_PARAM_PREFIXES):
                continue
            kept_params.append((key, value))

    kept_params.sort(key=lambda pair: (pair[0], pair[1]))
    query = urlencode(kept_params, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


_FULLWIDTH_NUM_MAP = str.maketrans(
    "\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff0e\uff0c\uff0b\uff0d",
    "0123456789.,+-",
)


def extract_reporting_period(text: str) -> str | None:
    """Extract standardized reporting period (YYYY-MM, M10, YYYY-Q3, YYYY) from EN/VI text."""
    if not text or not text.strip():
        return None
    normalized = unicodedata.normalize("NFC", text).translate(_FULLWIDTH_NUM_MAP)

    # 1. Explicit Month + Year (without a day number between month and year)
    m = _RE_EN_MONTH_YEAR.search(normalized)
    if m:
        month_raw = m.group("month")
        month_num = _EN_MONTHS[month_raw.lower()]
        return f"{m.group('year')}-{month_num:02d}"

    m = _RE_YEAR_EN_MONTH.search(normalized)
    if m:
        month_num = _EN_MONTHS[m.group("month").lower()]
        return f"{m.group('year')}-{month_num:02d}"

    m = _RE_VI_MONTH_YEAR.search(normalized)
    if m:
        month_num = int(m.group("month"))
        return f"{m.group('year')}-{month_num:02d}"

    m = _RE_ISO_MONTH.search(normalized)
    if m:
        return f"{m.group('year')}-{int(m.group('month')):02d}"

    m = _RE_SLASH_MONTH_YEAR.search(normalized)
    if m:
        return f"{m.group('year')}-{int(m.group('month')):02d}"

    # 2. Explicit Quarter + Year
    m = _RE_QUARTER_YEAR.search(normalized)
    if m:
        q_raw = (m.group("q") or m.group("qv") or "").lower()
        q_num = _ROMAN_QUARTERS[q_raw]
        return f"{m.group('year')}-Q{q_num}"

    m = _RE_YEAR_QUARTER.search(normalized)
    if m:
        return f"{m.group('year')}-Q{m.group('q')}"

    # 3. Half-Year + Year
    m = _RE_HALF_YEAR.search(normalized)
    if m:
        half_num = (
            m.group("h")
            if m.group("h")
            else ("1" if m.group("vh").lower() == "đầu" else "2")
        )
        return f"{m.group('year')}-H{half_num}"

    m = _RE_YEAR_HALF.search(normalized)
    if m:
        return f"{m.group('year')}-H{m.group('h')}"

    # 4. Full Month Day, Year fallback (only when no explicit Month-Year or Quarter-Year matched)
    m = _RE_EN_MONTH_DAY_YEAR.search(normalized)
    if m:
        month_num = _EN_MONTHS[m.group("month").lower()]
        return f"{m.group('year')}-{month_num:02d}"

    # 5. Month without Year (e.g., "tháng 10", "October CPI")
    m = _RE_VI_MONTH_ONLY.search(normalized)
    if m:
        return f"M{int(m.group('month')):02d}"

    m = _RE_VI_TEXT_MONTH_ONLY.search(normalized)
    if m:
        key = re.sub(r"\s+", " ", m.group("mword").lower())
        if key in _VI_TEXT_MONTHS:
            return f"M{_VI_TEXT_MONTHS[key]:02d}"

    for match in _RE_EN_MONTH_ONLY.finditer(normalized):
        token = match.group("month")
        # Guard against lowercase English modal verb "may" or lowercase "march" verb
        if token.lower() in {"may", "march"} and not token[0].isupper():
            continue
        if token.lower() == "may":
            after = normalized[match.end() :].lstrip()
            modal_re = (
                r"^(?:be|have|cut|hike|raise|hold|keep|rise|fall|drop|"
                r"see|signal|pause|remain|continue|not)\b"
            )
            if re.match(modal_re, after, re.IGNORECASE):
                continue
        month_num = _EN_MONTHS[token.lower()]
        return f"M{month_num:02d}"

    # 6. Quarter without Year
    m = _RE_QUARTER_ONLY.search(normalized)
    if m:
        q_raw = (m.group("q") or m.group("qv") or "").lower()
        q_num = _ROMAN_QUARTERS[q_raw]
        return f"Q{q_num}"

    # 7. Standalone Year
    m = _RE_STANDALONE_YEAR.search(normalized)
    if m:
        return m.group("year")

    return None


def _detect_prompt_injection(text: str) -> bool:
    if not text:
        return False
    return any(pattern.search(text) for pattern in _INJECTION_PATTERNS)


def sanitize_untrusted_text(raw: str, max_chars: int = 6000) -> tuple[str, bool]:
    """Strip HTML/scripts, normalize text, truncate to max_chars, and flag injections."""
    if not raw:
        return ("", False)

    raw_nfc = unicodedata.normalize("NFC", raw)
    unescaped_raw = html.unescape(raw_nfc)
    flagged = _detect_prompt_injection(raw_nfc) or _detect_prompt_injection(unescaped_raw)

    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw_nfc)
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _BLOCK_TAG_RE.sub("\n", cleaned)
    cleaned = _ANY_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)

    # Check once more after stripping tags and unescaping obfuscated text
    if not flagged:
        flagged = _detect_prompt_injection(cleaned)

    # Remove any nested tags introduced via HTML entities
    if "<" in cleaned and ">" in cleaned:
        cleaned = _SCRIPT_STYLE_RE.sub(" ", cleaned)
        cleaned = _ANY_TAG_RE.sub(" ", cleaned)

    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()

    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    elif max_chars <= 0:
        cleaned = ""

    return (cleaned, flagged)


def _match_wire_key(text: str) -> str | None:
    for wire_key, pattern in _WIRE_PATTERNS:
        if pattern.search(text):
            return wire_key
    return None


def _map_publisher_string(publisher: str) -> str | None:
    stripped = publisher.strip()
    if not stripped:
        return None
    wire = _match_wire_key(stripped)
    if wire is not None:
        return wire
    lowered = stripped.lower()
    if lowered in _PUBLISHER_TO_HOST:
        return _PUBLISHER_TO_HOST[lowered]
    if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", lowered):
        return f"host:{_normalize_host(lowered)}"
    return None


def infer_independent_group_key(raw: RawArticle) -> str:
    """Resolve syndication wire origin (wire:*) or normalized origin host (host:*)."""
    explicit_group = raw.metadata.get("independent_group_key")
    if isinstance(explicit_group, str) and explicit_group.strip():
        return explicit_group.strip().lower()

    # 1. Explicit origin_publisher field
    if raw.origin_publisher:
        mapped = _map_publisher_string(raw.origin_publisher)
        if mapped is not None:
            return mapped

    # 2. Metadata publisher hints
    for meta_key in ("origin_publisher", "publisher", "wire", "source_domain"):
        meta_val = raw.metadata.get(meta_key)
        if isinstance(meta_val, str) and meta_val.strip():
            mapped = _map_publisher_string(meta_val)
            if mapped is not None:
                return mapped

    # 3. Byline / author wire credit
    if raw.author:
        wire = _match_wire_key(raw.author)
        if wire is not None:
            return wire

    # 4. Lead dateline / wire prefix in summary or content
    for snippet in (raw.summary_raw, raw.content_raw):
        if snippet:
            head = snippet.strip()[:160]
            lead_match = _LEAD_WIRE_RE.search(head)
            if lead_match:
                matched_text = lead_match.group(0)
                wire = _match_wire_key(matched_text)
                if wire is not None:
                    return wire

    # 5. URL host check (direct wire domains + Google News suffix)
    parsed = urlsplit(raw.url)
    host = _normalize_host(parsed.hostname or "")

    if host == "reuters.com" or host.endswith(".reuters.com"):
        return "wire:reuters"
    if host == "bloomberg.com" or host.endswith(".bloomberg.com"):
        return "wire:bloomberg"
    if host == "apnews.com" or host.endswith(".apnews.com"):
        return "wire:ap"
    if host == "afp.com" or host.endswith(".afp.com"):
        return "wire:afp"

    # Google News / aggregator title suffix ("Fed holds rates - Reuters")
    suffix_match = _GNEWS_SUFFIX_RE.search(raw.title.strip())
    if suffix_match:
        publisher_name = suffix_match.group(1).strip()
        mapped = _map_publisher_string(publisher_name)
        if mapped is not None:
            return mapped
        if host == "news.google.com":
            slug = re.sub(r"[^a-z0-9]+", "-", publisher_name.lower()).strip("-")
            if slug:
                return f"publisher:{slug}"

    return f"host:{host}" if host else f"source:{raw.source_id}"


def _strip_publisher_suffix(title: str) -> str:
    match = _GNEWS_SUFFIX_RE.search(title.strip())
    if match:
        candidate = match.group(1).strip()
        if _map_publisher_string(candidate) is not None or len(candidate.split()) <= 4:
            return title[: match.start()].strip()
    return title


def _normalize_title_for_matching(title: str) -> str:
    stripped = _strip_publisher_suffix(title)
    nfc = unicodedata.normalize("NFC", stripped).lower()
    # Normalize decimal commas inside numbers (4,25% -> 4.25%) so EN and VI match more closely
    nfc = re.sub(r"(\d),(\d)", r"\1.\2", nfc)
    # Remove punctuation except %, ., -, / inside numbers; replace rest with spaces
    nfc = re.sub(r"[^\w\s.%/-]", " ", nfc)
    nfc = re.sub(r"\s+", " ", nfc).strip()
    return nfc or "untitled"


def _extract_entities(text: str) -> list[str]:
    entities: list[str] = []
    for code, pattern in _ENTITY_PATTERNS:
        if pattern.search(text):
            entities.append(code)
    return entities


def _infer_topics(text: str, existing: list[Topic]) -> list[Topic]:
    if existing:
        return list(dict.fromkeys(existing))
    inferred: list[Topic] = []
    for topic, pattern in _TOPIC_PATTERNS:
        if pattern.search(text):
            inferred.append(topic)
    return inferred or [Topic.OTHER]


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def periods_compatible(period_a: str | None, period_b: str | None) -> bool:
    """Return False if two reporting periods refer to distinct periods (e.g. 2026-10 vs 2026-11)."""
    if period_a is None or period_b is None:
        return True
    if period_a == period_b:
        return True

    # Handle year+month ("2026-10") vs month-only ("M10")
    m_a = re.fullmatch(r"(?:\d{4}-)?M?(\d{2})", period_a)
    m_b = re.fullmatch(r"(?:\d{4}-)?M?(\d{2})", period_b)
    if m_a and m_b:
        has_year_a = "-" in period_a
        has_year_b = "-" in period_b
        if has_year_a and has_year_b:
            return period_a == period_b
        return m_a.group(1) == m_b.group(1)

    # Handle year+quarter ("2026-Q3") vs quarter-only ("Q3")
    q_a = re.fullmatch(r"(?:\d{4}-)?(Q[1-4])", period_a)
    q_b = re.fullmatch(r"(?:\d{4}-)?(Q[1-4])", period_b)
    if q_a and q_b:
        has_year_a = "-" in period_a
        has_year_b = "-" in period_b
        if has_year_a and has_year_b:
            return period_a == period_b
        return q_a.group(1) == q_b.group(1)

    return False


_NUMBER_TOKEN_RE = re.compile(r"(?:(?<![\d%])[-+])?\d+(?:[.,]\d+)*")


def _canonical_decimal_str(raw_num: str) -> str:
    stripped = raw_num.lstrip("+")
    if "." in stripped:
        int_part, frac_part = stripped.split(".", 1)
        frac_part = frac_part.rstrip("0")
        int_part = str(int(int_part)) if int_part.lstrip("-").isdigit() else int_part
        if stripped.startswith("-") and not int_part.startswith("-"):
            int_part = f"-{int_part}"
        return f"{int_part}.{frac_part}" if frac_part else int_part
    if stripped.lstrip("-").isdigit():
        sign = "-" if stripped.startswith("-") else ""
        return f"{sign}{int(stripped.lstrip('-'))}"
    return stripped


def extract_canonical_numbers(text: str, *, include_ambiguous: bool = True) -> set[str]:
    """Extract normalized numeric tokens from EN/VI economic text (handles commas and dots)."""
    if not text:
        return set()
    normalized = unicodedata.normalize("NFC", text).translate(_FULLWIDTH_NUM_MAP)
    results: set[str] = set()
    for match in _NUMBER_TOKEN_RE.finditer(normalized):
        tok = match.group(0)
        sign = "-" if tok.startswith("-") else ""
        unsigned = tok.lstrip("+-")

        if "," in unsigned and "." in unsigned:
            # Determine which separator comes last (last separator is decimal)
            if unsigned.rfind(".") > unsigned.rfind(","):
                cleaned = unsigned.replace(",", "")
            else:
                cleaned = unsigned.replace(".", "").replace(",", ".")
            results.add(_canonical_decimal_str(f"{sign}{cleaned}"))
        elif "," in unsigned:
            parts = unsigned.split(",")
            if len(parts) > 2:
                # Multiple commas -> thousands grouping (e.g., 1,250,000)
                results.add(_canonical_decimal_str(f"{sign}{unsigned.replace(',', '')}"))
            elif len(parts[1]) == 3 and len(parts[0]) <= 3:
                # Ambiguous 1,250 (EN thousands) vs 1,250 (VI decimal)
                results.add(_canonical_decimal_str(f"{sign}{unsigned.replace(',', '')}"))
                if include_ambiguous:
                    results.add(_canonical_decimal_str(f"{sign}{unsigned.replace(',', '.')}"))
            else:
                # Vietnamese decimal comma (e.g., 4,25 or 2,6)
                results.add(_canonical_decimal_str(f"{sign}{unsigned.replace(',', '.')}"))
        elif "." in unsigned:
            parts = unsigned.split(".")
            if len(parts) > 2:
                # Multiple dots -> VI thousands grouping (e.g., 25.450.000)
                results.add(_canonical_decimal_str(f"{sign}{unsigned.replace('.', '')}"))
            elif len(parts[1]) == 3 and len(parts[0]) <= 3 and int(parts[0]) > 0:
                results.add(_canonical_decimal_str(f"{sign}{unsigned}"))
                if include_ambiguous:
                    results.add(_canonical_decimal_str(f"{sign}{unsigned.replace('.', '')}"))
            else:
                results.add(_canonical_decimal_str(f"{sign}{unsigned}"))
        else:
            results.add(_canonical_decimal_str(f"{sign}{unsigned}"))
    return results


def normalize_article(raw: RawArticle, *, max_input_chars: int = 6000) -> NormalizedArticle:
    """Sanitize, canonicalize, extract metadata/entities/period, and build NormalizedArticle."""
    clean_title, title_flagged = sanitize_untrusted_text(
        raw.title, max_chars=min(max_input_chars, 500)
    )
    if not clean_title:
        clean_title = "(untitled)"

    summary_excerpt, summary_flagged = sanitize_untrusted_text(
        raw.summary_raw or "", max_chars=max_input_chars
    )
    content_excerpt, content_flagged = sanitize_untrusted_text(
        raw.content_raw or "", max_chars=max_input_chars
    )
    prompt_injection_flagged = title_flagged or summary_flagged or content_flagged

    canonical_url = canonicalize_url(raw.url)
    normalized_title = _normalize_title_for_matching(clean_title)
    body_for_hash = re.sub(r"\s+", " ", (content_excerpt or summary_excerpt).lower()).strip()
    content_basis = f"{normalized_title}\n{body_for_hash}" if body_for_hash else normalized_title

    # Extract reporting period prioritizing title over summary/content
    reporting_period = (
        extract_reporting_period(clean_title)
        or extract_reporting_period(summary_excerpt)
        or extract_reporting_period(content_excerpt[:500])
    )

    combined_text = f"{clean_title}\n{summary_excerpt}\n{content_excerpt[:800]}"
    entities = _extract_entities(combined_text)
    topics = _infer_topics(combined_text, raw.topics)

    independent_group_key = infer_independent_group_key(raw)
    is_discovery_only = raw.trust_tier == TrustTier.DISCOVERY_ONLY
    has_reliable_timestamp = (
        raw.published_at is not None
        and raw.metadata.get("has_reliable_timestamp", True) is not False
    )
    raw_img = raw.metadata.get("image_url")
    image_url: str | None = None
    if isinstance(raw_img, str) and raw_img.strip():
        try:
            from economic_wire.models import validate_http_url

            image_url = validate_http_url(raw_img.strip())
        except ValueError:
            image_url = None

    return NormalizedArticle(
        source_id=raw.source_id,
        source_name=raw.source_name,
        source_type=raw.source_type,
        trust_tier=raw.trust_tier,
        content_access=raw.content_access,
        source_guid=raw.source_guid,
        raw_url=raw.url,
        canonical_url=canonical_url,
        title=clean_title,
        normalized_title=normalized_title,
        summary_excerpt=summary_excerpt,
        content_excerpt=content_excerpt,
        content_hash=_sha256_text(content_basis),
        title_hash=_sha256_text(normalized_title),
        language=raw.language,
        region=raw.region,
        topics=topics,
        entities=entities,
        reporting_period=reporting_period,
        origin_publisher=raw.origin_publisher,
        independent_group_key=independent_group_key,
        is_discovery_only=is_discovery_only,
        has_reliable_timestamp=has_reliable_timestamp,
        prompt_injection_flagged=prompt_injection_flagged,
        image_url=image_url,
        published_at=raw.published_at,
        updated_at=raw.updated_at,
        fetched_at=raw.fetched_at,
        event_at=raw.published_at if has_reliable_timestamp else None,
    )


def normalize_articles(
    raw_articles: list[RawArticle],
    *,
    max_input_chars: int = 6000,
) -> list[NormalizedArticle]:
    """Normalize a batch of RawArticle objects."""
    return [normalize_article(raw, max_input_chars=max_input_chars) for raw in raw_articles]
