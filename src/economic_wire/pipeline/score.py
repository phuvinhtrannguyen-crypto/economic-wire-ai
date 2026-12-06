"""Deterministic backend scoring and tier/eligibility evaluation."""

from __future__ import annotations

from datetime import datetime

from economic_wire.config import ScoringConfig
from economic_wire.models import (
    AIEditorOutput,
    EventCluster,
    RiskFlag,
    ScoreBreakdown,
    VerificationStatus,
)
from economic_wire.pipeline.evidence import EvidenceBundle
from economic_wire.pipeline.normalize import extract_canonical_numbers


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _scale_weight(value_on_base: int, base_max: int, target_max: int) -> int:
    if target_max <= 0 or base_max <= 0:
        return 0
    return _clamp(round(value_on_base * target_max / base_max), 0, target_max)


def _compute_reliability_score(
    evidence: EvidenceBundle,
    effective_verification: VerificationStatus,
    combined_flags: list[RiskFlag],
    max_weight: int,
) -> int:
    """Compute backend reliability score deterministically from evidence verification."""
    if max_weight <= 0:
        return 0

    if effective_verification == VerificationStatus.CONFLICTING:
        raw_30 = 5
    elif effective_verification == VerificationStatus.UNVERIFIED:
        if RiskFlag.MISSING_EVIDENCE in combined_flags:
            raw_30 = 2 if evidence.evidence_items else 0
        elif RiskFlag.DISCOVERY_ONLY_SOURCE in combined_flags:
            raw_30 = 8
        else:
            raw_30 = 4
    elif effective_verification == VerificationStatus.NEEDS_REVIEW:
        if evidence.has_official_primary:
            raw_30 = 15
        elif RiskFlag.MISSING_TIMESTAMP in combined_flags:
            raw_30 = 12
        else:
            raw_30 = 16
    else:
        # VERIFIED
        if evidence.has_official_primary and evidence.independent_group_count >= 2:
            raw_30 = 30
        elif evidence.has_official_primary or evidence.independent_group_count >= 3:
            raw_30 = 28
        else:
            raw_30 = 25

    if RiskFlag.PROMPT_INJECTION_DETECTED in combined_flags:
        raw_30 = min(raw_30, 12)
    if RiskFlag.INVALID_URL in combined_flags or RiskFlag.HALLUCINATED_FIGURE in combined_flags:
        raw_30 = min(raw_30, 14)

    return _scale_weight(raw_30, 30, max_weight)


def _reference_timestamp(cluster: EventCluster, evidence: EvidenceBundle) -> datetime | None:
    if cluster.event_at is not None:
        return cluster.event_at
    published = [
        item.published_at for item in evidence.evidence_items if item.published_at is not None
    ]
    if published:
        return min(published)
    return None


def _freshness_cap_20(age_hours: float) -> int:
    if age_hours <= 2.0:
        return 20
    if age_hours <= 6.0:
        return 17
    if age_hours <= 12.0:
        return 14
    if age_hours <= 24.0:
        return 10
    if age_hours <= 48.0:
        return 6
    return 3


def _fallback_components(
    cluster: EventCluster,
    evidence: EvidenceBundle,
    scoring_cfg: ScoringConfig,
    combined_flags: list[RiskFlag],
    now: datetime | None,
) -> tuple[int, int, int, int]:
    """Deterministic fallback component scores when AI output is unavailable."""
    weights = scoring_cfg.weights
    text_corpus = " ".join(
        [cluster.canonical_title]
        + [f"{item.title} {item.excerpt}" for item in evidence.evidence_items]
    ).lower()

    kw_hits = sum(1 for kw in scoring_cfg.priority_keywords if kw.lower() in text_corpus)
    has_priority_topic = cluster.topic in scoring_cfg.priority_topics
    has_numbers = bool(extract_canonical_numbers(text_corpus, include_ambiguous=False))

    # Economic impact (base 30)
    impact_30 = 12
    if has_priority_topic:
        impact_30 += 6
    if evidence.has_official_primary:
        impact_30 += 5
    if has_numbers:
        impact_30 += 3
    impact_30 += min(4, kw_hits * 2)
    if RiskFlag.MISSING_EVIDENCE in combined_flags:
        impact_30 = min(impact_30, 8)
    economic_impact = _scale_weight(min(30, impact_30), 30, weights.economic_impact)

    # Timeliness (base 20)
    ref_ts = _reference_timestamp(cluster, evidence)
    if RiskFlag.MISSING_TIMESTAMP in combined_flags or ref_ts is None:
        time_20 = 6
    elif RiskFlag.STALE_NEWS in combined_flags:
        time_20 = 3
    else:
        ref_now = now or cluster.last_updated_at
        age_hours = max(0.0, (ref_now - ref_ts).total_seconds() / 3600.0)
        time_20 = _freshness_cap_20(age_hours)
    timeliness = _scale_weight(time_20, 20, weights.timeliness)

    # Audience relevance (base 10)
    rel_10 = 5
    if has_priority_topic:
        rel_10 += 2
    if cluster.region in {"VN", "US", "GLOBAL"}:
        rel_10 += 2
    if kw_hits >= 1:
        rel_10 += 1
    audience_relevance = _scale_weight(min(10, rel_10), 10, weights.audience_relevance)

    # Novelty (base 10)
    nov_10 = 7 if cluster.revision == 1 else (8 if cluster.what_changed else 5)
    novelty = _scale_weight(nov_10, 10, weights.novelty)

    return (economic_impact, timeliness, audience_relevance, novelty)


def compute_score(
    cluster: EventCluster,
    evidence: EvidenceBundle,
    ai_output: AIEditorOutput | None,
    scoring_cfg: ScoringConfig,
    *,
    now: datetime | None = None,
) -> ScoreBreakdown:
    """Compute backend-clamped 0-100 ScoreBreakdown, tier, and channel eligibility."""
    weights = scoring_cfg.weights
    thresholds = scoring_cfg.thresholds

    combined_flags: list[RiskFlag] = list(evidence.risk_flags)
    if ai_output is not None:
        for flag in ai_output.risk_flags:
            if flag not in combined_flags:
                combined_flags.append(flag)

    # AI may downgrade verification status, never upgrade above baseline_verification
    effective_verification = evidence.baseline_verification
    if ai_output is not None:
        if ai_output.verification_status == VerificationStatus.CONFLICTING:
            effective_verification = VerificationStatus.CONFLICTING
            if RiskFlag.CONFLICTING_SOURCES not in combined_flags:
                combined_flags.append(RiskFlag.CONFLICTING_SOURCES)
        elif (
            evidence.baseline_verification == VerificationStatus.VERIFIED
            and ai_output.verification_status
            in {VerificationStatus.NEEDS_REVIEW, VerificationStatus.UNVERIFIED}
        ):
            effective_verification = ai_output.verification_status

    reliability_evidence = _compute_reliability_score(
        evidence,
        effective_verification,
        combined_flags,
        weights.reliability_evidence,
    )

    ref_ts = _reference_timestamp(cluster, evidence)

    if ai_output is not None:
        comp = ai_output.importance_components
        economic_impact = _clamp(comp.economic_impact, 0, weights.economic_impact)
        timeliness = _clamp(comp.timeliness, 0, weights.timeliness)
        audience_relevance = _clamp(comp.audience_relevance, 0, weights.audience_relevance)
        novelty = _clamp(comp.novelty, 0, weights.novelty)

        # Enforce backend timeliness caps for missing/stale timestamps
        if RiskFlag.MISSING_TIMESTAMP in combined_flags or ref_ts is None:
            timeliness = min(timeliness, _scale_weight(6, 20, weights.timeliness))
        elif RiskFlag.STALE_NEWS in combined_flags:
            timeliness = min(timeliness, _scale_weight(3, 20, weights.timeliness))
        elif now is not None:
            age_hours = max(0.0, (now - ref_ts).total_seconds() / 3600.0)
            cap = _scale_weight(_freshness_cap_20(age_hours), 20, weights.timeliness)
            timeliness = min(timeliness, cap)

        if RiskFlag.MISSING_EVIDENCE in combined_flags:
            economic_impact = min(economic_impact, _scale_weight(12, 30, weights.economic_impact))
    else:
        economic_impact, timeliness, audience_relevance, novelty = _fallback_components(
            cluster, evidence, scoring_cfg, combined_flags, now
        )

    total_score = (
        economic_impact
        + reliability_evidence
        + timeliness
        + audience_relevance
        + novelty
    )

    blocking_reasons: list[str] = []
    if ai_output is None:
        blocking_reasons.append("AI output unavailable or pending")
    if effective_verification != VerificationStatus.VERIFIED:
        blocking_reasons.append(f"Verification status is {effective_verification.value}")

    active_blocking_flags = [
        flag for flag in combined_flags if flag in scoring_cfg.blocking_risk_flags
    ]
    for flag in active_blocking_flags:
        blocking_reasons.append(f"Blocking risk flag: {flag.value}")

    is_verified = effective_verification == VerificationStatus.VERIFIED
    has_no_blocks = len(active_blocking_flags) == 0 and ai_output is not None

    eligible_breaking = (
        total_score >= thresholds.breaking_min and is_verified and has_no_blocks
    )
    eligible_telegram = (
        total_score >= thresholds.telegram_min and is_verified and has_no_blocks
    )
    eligible_dashboard = total_score >= thresholds.dashboard_min

    if not eligible_telegram and total_score < thresholds.telegram_min:
        blocking_reasons.append(
            f"Total score {total_score} below telegram threshold {thresholds.telegram_min}"
        )

    if eligible_breaking:
        tier = "breaking"
    elif total_score >= thresholds.telegram_min:
        tier = "standard"
    elif total_score >= thresholds.dashboard_min:
        tier = "dashboard_only"
    else:
        tier = "filtered"

    return ScoreBreakdown(
        economic_impact=economic_impact,
        reliability_evidence=reliability_evidence,
        timeliness=timeliness,
        audience_relevance=audience_relevance,
        novelty=novelty,
        total_score=total_score,
        tier=tier,
        eligible_breaking=eligible_breaking,
        eligible_telegram=eligible_telegram,
        eligible_dashboard=eligible_dashboard,
        blocking_reasons=blocking_reasons,
    )
