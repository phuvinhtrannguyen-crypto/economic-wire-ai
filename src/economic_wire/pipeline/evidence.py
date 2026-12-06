"""Evidence bundle assembly, baseline verification, and conflict detection."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from economic_wire.models import (
    EventCluster,
    EvidenceItem,
    NormalizedArticle,
    RiskFlag,
    TrustTier,
    VerificationStatus,
)
from economic_wire.pipeline.normalize import extract_canonical_numbers

_TRUST_RANK: dict[TrustTier, int] = {
    TrustTier.OFFICIAL_PRIMARY: 0,
    TrustTier.REPUTABLE_MEDIA: 1,
    TrustTier.DISCOVERY_ONLY: 2,
}

_POLICY_HIKE_RE = re.compile(
    r"\b(?:hike|hikes|hiked|raise|raises|raised)\s+(?:interest\s+|policy\s+|benchmark\s+)?rates?\b|"
    r"\b(?:tăng|nâng)\s+lãi\s+suất\b",
    re.IGNORECASE,
)
_POLICY_CUT_RE = re.compile(
    r"\b(?:cut|cuts|lower|lowers|lowered|slash|slashed|trim|trimmed)\s+"
    r"(?:interest\s+|policy\s+|benchmark\s+)?rates?\b|"
    r"\b(?:giảm|hạ|cắt\s+giảm)\s+lãi\s+suất\b",
    re.IGNORECASE,
)
_POLICY_HOLD_RE = re.compile(
    r"\b(?:hold|holds|held|keep|keeps|kept|leave|leaves|maintain|pause)\s+"
    r"(?:interest\s+|policy\s+|benchmark\s+)?rates?\s*(?:steady|unchanged|on\s+hold)?\b|"
    r"\b(?:giữ\s+nguyên|không\s+đổi|duy\s+trì)\s+lãi\s+suất\b",
    re.IGNORECASE,
)

_DIR_UP_RE = re.compile(
    r"\b(?:rise|rises|rose|surge|surges|surged|jump|jumps|jumped|gain|gains|gained|"
    r"accelerate|accelerates|accelerated|climb|climbs|climbed|expand|expands|expanded|"
    r"tăng(?:\s+tốc)?|bật\s+tăng|leo\s+thang|đi\s+lên|mở\s+rộng)\b",
    re.IGNORECASE,
)
_DIR_DOWN_RE = re.compile(
    r"\b(?:fall|falls|fell|drop|drops|dropped|decline|declines|declined|cool|cools|cooled|"
    r"ease|eases|eased|slow|slows|slowed|contract|contracts|contracted|slump|slumps|"
    r"giảm|hạ\s+nhiệt|chậm\s+lại|suy\s+giảm|đi\s+xuống|co\s+hẹp|lao\s+dốc)\b",
    re.IGNORECASE,
)
_SIGNED_PCT_RE = re.compile(r"(?:^|[\s:(])([+-])\s*\d+(?:[.,]\d+)?\s*%")
_REVISION_RE = re.compile(
    r"\b(?:revised?|revision|revises|adjusted?|điều\s+chỉnh|sửa\s+đổi)\b",
    re.IGNORECASE,
)


class EvidenceBundle(BaseModel):
    cluster_id: UUID
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    evidence_hash: str = Field(min_length=1)
    baseline_verification: VerificationStatus
    independent_group_count: int = Field(ge=0)
    has_official_primary: bool = False
    risk_flags: list[RiskFlag] = Field(default_factory=list)


def _article_sort_key(art: NormalizedArticle) -> tuple[int, datetime, str]:
    ts = art.published_at or datetime.max.replace(tzinfo=UTC)
    return (_TRUST_RANK.get(art.trust_tier, 99), ts, art.canonical_url)


def _has_sufficient_detail(art: NormalizedArticle) -> bool:
    excerpt = (art.content_excerpt or art.summary_excerpt).strip()
    combined = f"{art.title.strip()} {excerpt}".strip()
    if len(combined) < 40:
        return False
    has_numbers = bool(extract_canonical_numbers(combined, include_ambiguous=False))
    if has_numbers:
        return True
    return len(excerpt) >= 50


def _policy_polarity(text: str) -> str | None:
    hits: set[str] = set()
    if _POLICY_HIKE_RE.search(text):
        hits.add("HIKE")
    if _POLICY_CUT_RE.search(text):
        hits.add("CUT")
    if _POLICY_HOLD_RE.search(text):
        hits.add("HOLD")
    if len(hits) == 1:
        return next(iter(hits))
    return None


def _direction_polarity(text: str) -> str | None:
    up = bool(_DIR_UP_RE.search(text))
    down = bool(_DIR_DOWN_RE.search(text))
    if up and not down:
        return "UP"
    if down and not up:
        return "DOWN"
    signs = {m.group(1) for m in _SIGNED_PCT_RE.finditer(text)}
    if signs == {"+"}:
        return "UP"
    if signs == {"-"}:
        return "DOWN"
    return None


def _non_year_numbers(text: str) -> set[str]:
    nums = extract_canonical_numbers(text, include_ambiguous=False)
    return {
        n
        for n in nums
        if not (n.isdigit() and len(n) == 4 and 1990 <= int(n) <= 2099)
    }


def _detect_conflicting_sources(articles: list[NormalizedArticle]) -> bool:
    if len(articles) < 2:
        return False

    # Compare distinct sources/groups
    for i in range(len(articles)):
        a = articles[i]
        a_head = f"{a.title} {a.summary_excerpt[:180]}"
        a_full = f"{a.title} {a.summary_excerpt} {a.content_excerpt}"
        a_pol = _policy_polarity(a.title) or _policy_polarity(a_head)
        a_dir = _direction_polarity(a.title)
        a_title_nums = _non_year_numbers(a.title)
        a_full_nums = _non_year_numbers(a_full)

        for j in range(i + 1, len(articles)):
            b = articles[j]
            if a.source_id == b.source_id and a.independent_group_key == b.independent_group_key:
                continue

            b_head = f"{b.title} {b.summary_excerpt[:180]}"
            b_full = f"{b.title} {b.summary_excerpt} {b.content_excerpt}"
            b_pol = _policy_polarity(b.title) or _policy_polarity(b_head)
            b_dir = _direction_polarity(b.title)
            b_title_nums = _non_year_numbers(b.title)
            b_full_nums = _non_year_numbers(b_full)

            # 1. Policy action contradiction (HIKE vs CUT vs HOLD)
            if a_pol and b_pol and a_pol != b_pol:
                return True

            # 2. Opposite headline signs/directions (UP vs DOWN, + vs -)
            # Unless one explicitly references a revision/previous comparison
            if (
                a_dir
                and b_dir
                and a_dir != b_dir
                and not (_REVISION_RE.search(a_head) or _REVISION_RE.search(b_head))
            ):
                return True

            # 3. Signed delta conflict in titles/leads (+X% vs -Y%)
            a_signs = {m.group(1) for m in _SIGNED_PCT_RE.finditer(a_head)}
            b_signs = {m.group(1) for m in _SIGNED_PCT_RE.finditer(b_head)}
            if len(a_signs) == 1 and len(b_signs) == 1 and a_signs != b_signs:
                return True

            # 4. Disjoint headline figures where neither article mentions the other's figure
            if (
                a_title_nums
                and b_title_nums
                and a_title_nums.isdisjoint(b_full_nums)
                and b_title_nums.isdisjoint(a_full_nums)
                and not (_REVISION_RE.search(a_full) or _REVISION_RE.search(b_full))
            ):
                return True

    return False


def _add_flag(flags: list[RiskFlag], flag: RiskFlag) -> None:
    if flag not in flags:
        flags.append(flag)


def build_evidence_bundle(
    cluster: EventCluster,
    *,
    max_excerpt_chars: int = 1200,
) -> EvidenceBundle:
    """Build deterministic EvidenceItems, compute evidence_hash, and verify baseline evidence."""
    sorted_articles = sorted(cluster.articles, key=_article_sort_key)

    evidence_items: list[EvidenceItem] = []
    hash_records: list[dict[str, object]] = []

    for idx, art in enumerate(sorted_articles, start=1):
        ev_id = f"ev-{idx}"
        raw_excerpt = (art.content_excerpt or art.summary_excerpt).strip()
        excerpt = raw_excerpt[:max_excerpt_chars].rstrip() if max_excerpt_chars > 0 else ""
        is_official = art.trust_tier == TrustTier.OFFICIAL_PRIMARY

        item = EvidenceItem(
            evidence_id=ev_id,
            article_id=art.id,
            source_id=art.source_id,
            source_name=art.source_name,
            source_type=art.source_type,
            trust_tier=art.trust_tier,
            independent_group_key=art.independent_group_key,
            url=art.canonical_url,
            title=art.title,
            excerpt=excerpt,
            published_at=art.published_at,
            language=art.language,
            is_official_primary=is_official,
        )
        evidence_items.append(item)
        hash_records.append(
            {
                "evidence_id": ev_id,
                "source_id": art.source_id,
                "trust_tier": art.trust_tier.value,
                "independent_group_key": art.independent_group_key,
                "url": art.canonical_url,
                "title": art.title,
                "excerpt": excerpt,
                "published_at": art.published_at.isoformat() if art.published_at else None,
            }
        )

    digest_payload = json.dumps(
        {"revision": cluster.revision, "items": hash_records},
        ensure_ascii=False,
        sort_keys=True,
    )
    evidence_hash = hashlib.sha256(digest_payload.encode("utf-8")).hexdigest()

    risk_flags: list[RiskFlag] = []

    if not sorted_articles:
        _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)
        _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)
        return EvidenceBundle(
            cluster_id=cluster.id,
            evidence_items=[],
            evidence_hash=evidence_hash,
            baseline_verification=VerificationStatus.UNVERIFIED,
            independent_group_count=0,
            has_official_primary=False,
            risk_flags=risk_flags,
        )

    if any(art.prompt_injection_flagged for art in sorted_articles):
        _add_flag(risk_flags, RiskFlag.PROMPT_INJECTION_DETECTED)

    non_discovery_articles = [
        art
        for art in sorted_articles
        if not art.is_discovery_only and art.trust_tier != TrustTier.DISCOVERY_ONLY
    ]
    independent_group_keys = {art.independent_group_key for art in non_discovery_articles}
    independent_group_count = len(independent_group_keys)

    official_articles = [
        art for art in non_discovery_articles if art.trust_tier == TrustTier.OFFICIAL_PRIMARY
    ]
    has_official_primary = len(official_articles) > 0

    if not non_discovery_articles:
        _add_flag(risk_flags, RiskFlag.DISCOVERY_ONLY_SOURCE)

    sufficient_articles = [art for art in sorted_articles if _has_sufficient_detail(art)]
    if not sufficient_articles:
        _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)

    # Reliable timestamp assessment
    reliable_articles = [
        art
        for art in sorted_articles
        if art.has_reliable_timestamp and art.published_at is not None
    ]
    reliable_official = [
        art
        for art in official_articles
        if art.has_reliable_timestamp
        and art.published_at is not None
        and _has_sufficient_detail(art)
    ]
    reliable_non_discovery_groups = {
        art.independent_group_key
        for art in non_discovery_articles
        if art.has_reliable_timestamp
        and art.published_at is not None
        and _has_sufficient_detail(art)
    }

    if not reliable_articles or (
        has_official_primary and not reliable_official and len(reliable_non_discovery_groups) < 2
    ):
        _add_flag(risk_flags, RiskFlag.MISSING_TIMESTAMP)

    if _detect_conflicting_sources(sorted_articles):
        _add_flag(risk_flags, RiskFlag.CONFLICTING_SOURCES)

    # Determine baseline verification deterministically
    if RiskFlag.CONFLICTING_SOURCES in risk_flags:
        baseline_verification = VerificationStatus.CONFLICTING
    elif RiskFlag.MISSING_EVIDENCE in risk_flags:
        baseline_verification = VerificationStatus.UNVERIFIED
        _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)
    elif reliable_official or len(reliable_non_discovery_groups) >= 2:
        baseline_verification = VerificationStatus.VERIFIED
    elif independent_group_count >= 1:
        baseline_verification = VerificationStatus.NEEDS_REVIEW
        _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)
    else:
        baseline_verification = VerificationStatus.UNVERIFIED
        _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)

    return EvidenceBundle(
        cluster_id=cluster.id,
        evidence_items=evidence_items,
        evidence_hash=evidence_hash,
        baseline_verification=baseline_verification,
        independent_group_count=independent_group_count,
        has_official_primary=has_official_primary,
        risk_flags=risk_flags,
    )
