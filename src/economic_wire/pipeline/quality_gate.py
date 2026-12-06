"""Post-AI quality gates, X weighted length validation, and draft edit revalidation."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from pydantic import BaseModel, Field

from economic_wire.config import ScoringConfig
from economic_wire.models import (
    AIEditorOutput,
    DraftRecord,
    DraftStatus,
    EventCluster,
    EvidenceItem,
    ImportanceComponents,
    NormalizedArticle,
    RiskFlag,
    ScoreBreakdown,
    SourceType,
    TrustTier,
    VerificationStatus,
)
from economic_wire.pipeline.evidence import EvidenceBundle
from economic_wire.pipeline.normalize import (
    canonicalize_url,
    extract_canonical_numbers,
    sanitize_untrusted_text,
)
from economic_wire.pipeline.score import compute_score

X_MAX_WEIGHTED_LENGTH = 280
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_NEGATIVE_CONTEXT_RE = re.compile(
    r"\b(?:fall|falls|fell|drop|drops|dropped|decline|declines|declined|down|"
    r"negative|minus|contract|contracted|cut|lower|giảm|hạ|âm|suy\s+giảm)\b",
    re.IGNORECASE,
)


class QualityGateResult(BaseModel):
    passed: bool
    final_verification_status: VerificationStatus
    suggested_draft_status: DraftStatus
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    score: ScoreBreakdown


def compute_x_weighted_length(text: str) -> int:
    """Compute X v3 weighted length (NFC, URLs=23, U+1E00..U+1EFF and >U+10FF=2)."""
    if not text:
        return 0

    normalized = unicodedata.normalize("NFC", text)
    total = 0
    cursor = 0

    for match in _URL_RE.finditer(normalized):
        segment = normalized[cursor : match.start()]
        total += _weighted_plain_length(segment)
        total += 23
        cursor = match.end()

    if cursor < len(normalized):
        total += _weighted_plain_length(normalized[cursor:])

    return total


def _weighted_plain_length(segment: str) -> int:
    weight = 0
    for ch in segment:
        cp = ord(ch)
        if (0x1E00 <= cp <= 0x1EFF) or (cp > 0x10FF):
            weight += 2
        else:
            weight += 1
    return weight


def _add_flag(flags: list[RiskFlag], flag: RiskFlag) -> None:
    if flag not in flags:
        flags.append(flag)


def _add_reason(reasons: list[str], reason: str) -> None:
    if reason not in reasons:
        reasons.append(reason)


def _extract_urls(texts: list[str]) -> list[str]:
    found: list[str] = []
    for text in texts:
        if not text:
            continue
        for match in _URL_RE.finditer(text):
            cleaned = match.group(0).rstrip(".,;:!?)]}\"'")
            if cleaned:
                found.append(cleaned)
    return found


def _downgrade_if_verified(status: VerificationStatus) -> VerificationStatus:
    if status == VerificationStatus.VERIFIED:
        return VerificationStatus.NEEDS_REVIEW
    return status


def _validate_claims_and_figures(
    *,
    claims: list[AnyClaim],
    key_figures: list[AnyKeyFigure],
    evidence_map: dict[str, EvidenceItem],
    risk_flags: list[RiskFlag],
    reasons: list[str],
    final_status: VerificationStatus,
) -> VerificationStatus:
    if not claims:
        _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)
        _add_reason(reasons, "No claims provided; evidence attribution required")
        final_status = _downgrade_if_verified(final_status)
    else:
        for claim in claims:
            if not claim.evidence_ids:
                _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)
                _add_reason(reasons, f"Claim missing evidence_ids: {claim.text[:60]}")
                final_status = _downgrade_if_verified(final_status)
                continue
            unknown_ids = [eid for eid in claim.evidence_ids if eid not in evidence_map]
            if unknown_ids:
                _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)
                _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)
                _add_reason(reasons, f"Claim references unknown evidence_id(s): {unknown_ids}")
                final_status = _downgrade_if_verified(final_status)

    for kf in key_figures:
        if not kf.evidence_ids:
            _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)
            _add_flag(risk_flags, RiskFlag.HALLUCINATED_FIGURE)
            _add_reason(reasons, f"Key figure '{kf.label}' has no evidence_ids")
            final_status = _downgrade_if_verified(final_status)
            continue

        unknown_ids = [eid for eid in kf.evidence_ids if eid not in evidence_map]
        if unknown_ids:
            _add_flag(risk_flags, RiskFlag.MISSING_EVIDENCE)
            _add_flag(risk_flags, RiskFlag.HALLUCINATED_FIGURE)
            _add_reason(
                reasons,
                f"Key figure '{kf.label}' cites unknown evidence_id(s): {unknown_ids}",
            )
            final_status = _downgrade_if_verified(final_status)
            continue

        cited_corpus = "\n".join(
            f"{evidence_map[eid].title}\n{evidence_map[eid].excerpt}"
            for eid in kf.evidence_ids
        )
        kf_nums = extract_canonical_numbers(kf.value, include_ambiguous=False)
        cited_nums = extract_canonical_numbers(cited_corpus, include_ambiguous=True)
        has_neg_context = bool(_NEGATIVE_CONTEXT_RE.search(cited_corpus))

        if kf_nums:
            missing_nums: list[str] = []
            for num in sorted(kf_nums):
                if num in cited_nums:
                    continue
                if num.startswith("-") and has_neg_context and num[1:] in cited_nums:
                    continue
                missing_nums.append(num)
            if missing_nums:
                _add_flag(risk_flags, RiskFlag.HALLUCINATED_FIGURE)
                _add_reason(
                    reasons,
                    f"Key figure '{kf.label}={kf.value}' not found in cited {kf.evidence_ids}",
                )
                final_status = _downgrade_if_verified(final_status)
        else:
            val_lower = kf.value.strip().lower()
            if val_lower and val_lower not in cited_corpus.lower():
                _add_flag(risk_flags, RiskFlag.HALLUCINATED_FIGURE)
                _add_reason(
                    reasons,
                    f"Key figure '{kf.label}={kf.value}' not found in cited {kf.evidence_ids}",
                )
                final_status = _downgrade_if_verified(final_status)

    return final_status


# Protocol-friendly type aliases for Claim / KeyFigure duck typing
from economic_wire.models import Claim as AnyClaim  # noqa: E402
from economic_wire.models import KeyFigure as AnyKeyFigure  # noqa: E402


def _check_urls_and_lengths(
    *,
    texts_for_urls: list[str],
    allowed_urls: set[str],
    post_en: str,
    post_vi: str,
    thread_en: list[str],
    thread_vi: list[str],
    risk_flags: list[RiskFlag],
    reasons: list[str],
    final_status: VerificationStatus,
) -> VerificationStatus:
    for found_url in _extract_urls(texts_for_urls):
        try:
            canon = canonicalize_url(found_url)
        except ValueError:
            _add_flag(risk_flags, RiskFlag.INVALID_URL)
            _add_reason(reasons, f"Invalid URL detected in output: {found_url}")
            final_status = _downgrade_if_verified(final_status)
            continue

        if found_url not in allowed_urls and canon not in allowed_urls:
            _add_flag(risk_flags, RiskFlag.INVALID_URL)
            _add_reason(reasons, f"Fabricated or non-evidence URL detected: {found_url}")
            final_status = _downgrade_if_verified(final_status)

    length_targets: list[tuple[str, str]] = []
    if post_en.strip():
        length_targets.append(("post_en", post_en))
    if post_vi.strip():
        length_targets.append(("post_vi", post_vi))
    for idx, part in enumerate(thread_en, start=1):
        if part.strip():
            length_targets.append((f"thread_en[{idx}]", part))
    for idx, part in enumerate(thread_vi, start=1):
        if part.strip():
            length_targets.append((f"thread_vi[{idx}]", part))

    for label, content in length_targets:
        wlen = compute_x_weighted_length(content)
        if wlen > X_MAX_WEIGHTED_LENGTH:
            _add_flag(risk_flags, RiskFlag.LENGTH_VIOLATION)
            _add_reason(
                reasons,
                f"{label} exceeds X weighted limit ({wlen} > {X_MAX_WEIGHTED_LENGTH})",
            )

    return final_status


def evaluate_quality_gates(
    cluster: EventCluster,
    evidence: EvidenceBundle,
    ai_output: AIEditorOutput | None,
    scoring_cfg: ScoringConfig,
    *,
    now: datetime | None = None,
) -> QualityGateResult:
    """Validate AI output against grounding, URL, figure, length, and verification gates."""
    risk_flags: list[RiskFlag] = list(evidence.risk_flags)
    reasons: list[str] = []
    final_status = evidence.baseline_verification

    if RiskFlag.MISSING_TIMESTAMP in risk_flags:
        _add_reason(reasons, "Missing reliable source timestamp")
        final_status = _downgrade_if_verified(final_status)

    if RiskFlag.PROMPT_INJECTION_DETECTED in risk_flags:
        _add_reason(reasons, "Prompt injection pattern detected in source text")

    if RiskFlag.CONFLICTING_SOURCES in risk_flags:
        _add_reason(reasons, "Conflicting data or direction detected across sources")
        final_status = VerificationStatus.CONFLICTING

    if ai_output is None:
        _add_reason(reasons, "AI editor output is missing or pending")
        score = compute_score(cluster, evidence, None, scoring_cfg, now=now)
        return QualityGateResult(
            passed=False,
            final_verification_status=final_status,
            suggested_draft_status=DraftStatus.NEEDS_REVIEW,
            risk_flags=risk_flags,
            reasons=reasons,
            score=score,
        )

    for flag in ai_output.risk_flags:
        _add_flag(risk_flags, flag)

    # AI may downgrade verification status, never upgrade above baseline
    if (
        ai_output.verification_status == VerificationStatus.VERIFIED
        and evidence.baseline_verification != VerificationStatus.VERIFIED
    ):
        _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)
        _add_reason(
            reasons,
            "AI output cannot upgrade verification_status to verified without qualifying baseline",
        )
        final_status = evidence.baseline_verification
    elif ai_output.verification_status == VerificationStatus.CONFLICTING:
        final_status = VerificationStatus.CONFLICTING
        _add_flag(risk_flags, RiskFlag.CONFLICTING_SOURCES)
        _add_reason(reasons, "AI editor flagged conflicting sources")
    elif (
        evidence.baseline_verification == VerificationStatus.VERIFIED
        and ai_output.verification_status
        in {VerificationStatus.NEEDS_REVIEW, VerificationStatus.UNVERIFIED}
    ):
        final_status = ai_output.verification_status
        _add_reason(
            reasons,
            f"AI editor downgraded verification_status to {ai_output.verification_status.value}",
        )

    evidence_map = {item.evidence_id: item for item in evidence.evidence_items}
    final_status = _validate_claims_and_figures(
        claims=ai_output.claims,
        key_figures=ai_output.key_figures,
        evidence_map=evidence_map,
        risk_flags=risk_flags,
        reasons=reasons,
        final_status=final_status,
    )

    allowed_urls: set[str] = set()
    for item in evidence.evidence_items:
        allowed_urls.add(item.url)
        allowed_urls.add(canonicalize_url(item.url))
    for art in cluster.articles:
        allowed_urls.add(art.raw_url)
        allowed_urls.add(art.canonical_url)

    texts_to_check = [
        ai_output.headline_en,
        ai_output.headline_vi,
        ai_output.summary_vi,
        ai_output.article_en,
        ai_output.potential_impact_vi,
        ai_output.post_en,
        ai_output.post_vi,
        *ai_output.thread_en,
        *ai_output.thread_vi,
    ]
    for txt in texts_to_check:
        _, injected = sanitize_untrusted_text(txt)
        if injected:
            _add_flag(risk_flags, RiskFlag.PROMPT_INJECTION_DETECTED)
            _add_reason(reasons, "Prompt injection pattern detected in generated content")
            break

    final_status = _check_urls_and_lengths(
        texts_for_urls=texts_to_check,
        allowed_urls=allowed_urls,
        post_en=ai_output.post_en,
        post_vi=ai_output.post_vi,
        thread_en=ai_output.thread_en,
        thread_vi=ai_output.thread_vi,
        risk_flags=risk_flags,
        reasons=reasons,
        final_status=final_status,
    )

    effective_evidence = evidence.model_copy(
        update={
            "baseline_verification": final_status,
            "risk_flags": risk_flags,
        }
    )
    score = compute_score(cluster, effective_evidence, ai_output, scoring_cfg, now=now)

    blocking_set = set(scoring_cfg.blocking_risk_flags)
    has_blocking_flag = any(flag in blocking_set for flag in risk_flags)

    if final_status == VerificationStatus.VERIFIED and not has_blocking_flag:
        if score.eligible_dashboard:
            passed = True
            suggested_status = DraftStatus.READY
        else:
            passed = False
            suggested_status = DraftStatus.NEW
            _add_reason(
                reasons,
                f"Total score {score.total_score} below dashboard minimum "
                f"{scoring_cfg.thresholds.dashboard_min}",
            )
    else:
        passed = False
        suggested_status = DraftStatus.NEEDS_REVIEW

    return QualityGateResult(
        passed=passed,
        final_verification_status=final_status,
        suggested_draft_status=suggested_status,
        risk_flags=risk_flags,
        reasons=reasons,
        score=score,
    )


def _baseline_from_evidence_items(
    items: list[EvidenceItem],
    existing_flags: list[RiskFlag],
) -> tuple[VerificationStatus, list[RiskFlag], int, bool]:
    """Recompute deterministic baseline verification from stored EvidenceItems on a DraftRecord."""
    flags: list[RiskFlag] = [
        f
        for f in existing_flags
        if f
        in {
            RiskFlag.CONFLICTING_SOURCES,
            RiskFlag.DISCOVERY_ONLY_SOURCE,
            RiskFlag.PROMPT_INJECTION_DETECTED,
            RiskFlag.STALE_NEWS,
        }
    ]
    if not items:
        _add_flag(flags, RiskFlag.MISSING_EVIDENCE)
        _add_flag(flags, RiskFlag.UNVERIFIED_CLAIM)
        return (VerificationStatus.UNVERIFIED, flags, 0, False)

    non_discovery = [item for item in items if item.trust_tier != TrustTier.DISCOVERY_ONLY]
    independent_group_count = len({item.independent_group_key for item in non_discovery})
    has_official_primary = any(
        item.is_official_primary or item.trust_tier == TrustTier.OFFICIAL_PRIMARY
        for item in non_discovery
    )

    if not non_discovery:
        _add_flag(flags, RiskFlag.DISCOVERY_ONLY_SOURCE)

    reliable_official = any(
        (item.is_official_primary or item.trust_tier == TrustTier.OFFICIAL_PRIMARY)
        and item.published_at is not None
        for item in non_discovery
    )
    reliable_groups = {
        item.independent_group_key for item in non_discovery if item.published_at is not None
    }
    if not any(item.published_at is not None for item in items) or (
        has_official_primary and not reliable_official and len(reliable_groups) < 2
    ):
        _add_flag(flags, RiskFlag.MISSING_TIMESTAMP)

    if RiskFlag.CONFLICTING_SOURCES in flags:
        status = VerificationStatus.CONFLICTING
    elif reliable_official or len(reliable_groups) >= 2:
        status = VerificationStatus.VERIFIED
    elif independent_group_count >= 1:
        status = VerificationStatus.NEEDS_REVIEW
        _add_flag(flags, RiskFlag.UNVERIFIED_CLAIM)
    else:
        status = VerificationStatus.UNVERIFIED
        _add_flag(flags, RiskFlag.UNVERIFIED_CLAIM)

    return (status, flags, independent_group_count, has_official_primary)


def revalidate_edited_draft(
    draft: DraftRecord,
    scoring_cfg: ScoringConfig,
    *,
    now: datetime | None = None,
) -> QualityGateResult:
    """Re-run quality gates after manual draft editing without elevating to VERIFIED."""
    evidence_baseline, risk_flags, group_count, has_official = _baseline_from_evidence_items(
        draft.evidence_items,
        draft.risk_flags,
    )
    reasons: list[str] = []

    # Never allow manual text edits (or attempting to edit verification_status) to elevate
    # an unverified/needs_review/conflicting draft above evidence_baseline or above its status.
    final_status: VerificationStatus
    if draft.verification_status != VerificationStatus.VERIFIED:
        final_status = draft.verification_status
        if evidence_baseline == VerificationStatus.VERIFIED:
            # Preserving non-verified state until backend/evidence re-run explicitly verifies it
            _add_reason(
                reasons,
                f"Draft verification_status remains {draft.verification_status.value}; "
                "edits cannot elevate to verified",
            )
    else:
        final_status = evidence_baseline
        if evidence_baseline != VerificationStatus.VERIFIED:
            _add_flag(risk_flags, RiskFlag.UNVERIFIED_CLAIM)
            _add_reason(
                reasons,
                "Draft evidence does not qualify for verified status; downgraded to baseline",
            )

    if RiskFlag.MISSING_TIMESTAMP in risk_flags:
        final_status = _downgrade_if_verified(final_status)
        _add_reason(reasons, "Missing reliable source timestamp")

    evidence_map = {item.evidence_id: item for item in draft.evidence_items}
    final_status = _validate_claims_and_figures(
        claims=draft.claims,
        key_figures=draft.key_figures,
        evidence_map=evidence_map,
        risk_flags=risk_flags,
        reasons=reasons,
        final_status=final_status,
    )

    allowed_urls: set[str] = {draft.primary_source_url, canonicalize_url(draft.primary_source_url)}
    for item in draft.evidence_items:
        allowed_urls.add(item.url)
        allowed_urls.add(canonicalize_url(item.url))

    texts_to_check = [
        draft.headline_en,
        draft.headline_vi,
        draft.summary_vi,
        draft.article_en,
        draft.potential_impact_vi,
        draft.post_en,
        draft.post_vi,
        *draft.thread_en,
        *draft.thread_vi,
    ]
    for txt in texts_to_check:
        _, injected = sanitize_untrusted_text(txt)
        if injected:
            _add_flag(risk_flags, RiskFlag.PROMPT_INJECTION_DETECTED)
            _add_reason(reasons, "Prompt injection pattern detected in edited draft text")
            break

    final_status = _check_urls_and_lengths(
        texts_for_urls=texts_to_check,
        allowed_urls=allowed_urls,
        post_en=draft.post_en,
        post_vi=draft.post_vi,
        thread_en=draft.thread_en,
        thread_vi=draft.thread_vi,
        risk_flags=risk_flags,
        reasons=reasons,
        final_status=final_status,
    )

    # Reconstruct lightweight cluster & evidence bundle to recompute score deterministically
    synthetic_articles = [
        NormalizedArticle(
            id=item.article_id,
            source_id=item.source_id,
            source_name=item.source_name,
            source_type=item.source_type,
            trust_tier=item.trust_tier,
            raw_url=item.url,
            canonical_url=canonicalize_url(item.url),
            title=item.title,
            normalized_title=item.title.lower(),
            summary_excerpt=item.excerpt,
            content_hash="draft-revalidate",
            title_hash="draft-revalidate",
            language=item.language,
            topics=[draft.topic],
            independent_group_key=item.independent_group_key,
            is_discovery_only=(item.trust_tier == TrustTier.DISCOVERY_ONLY),
            has_reliable_timestamp=(item.published_at is not None),
            published_at=item.published_at,
            event_at=draft.event_at,
        )
        for item in draft.evidence_items
    ]
    if not synthetic_articles:
        synthetic_articles = [
            NormalizedArticle(
                source_id="draft_primary",
                source_type=SourceType.RSS,
                trust_tier=TrustTier.DISCOVERY_ONLY,
                raw_url=draft.primary_source_url,
                canonical_url=canonicalize_url(draft.primary_source_url),
                title=draft.headline_en,
                normalized_title=draft.headline_en.lower(),
                content_hash="draft-revalidate",
                title_hash="draft-revalidate",
                topics=[draft.topic],
                independent_group_key="draft:primary",
                is_discovery_only=True,
                has_reliable_timestamp=(draft.event_at is not None),
                published_at=draft.event_at,
                event_at=draft.event_at,
            )
        ]

    cluster = EventCluster(
        id=draft.event_id,
        cluster_key=draft.idempotency_key,
        canonical_title=draft.headline_en,
        topic=draft.topic,
        event_at=draft.event_at,
        articles=synthetic_articles,
        independent_group_keys=list(
            dict.fromkeys(item.independent_group_key for item in draft.evidence_items)
        ),
        has_official_primary=has_official,
        verification_status=final_status,
        revision=draft.revision,
        what_changed=draft.what_changed,
    )
    evidence = EvidenceBundle(
        cluster_id=draft.event_id,
        evidence_items=draft.evidence_items,
        evidence_hash=f"revalidated-{draft.id}-{draft.version_lock}",
        baseline_verification=final_status,
        independent_group_count=group_count,
        has_official_primary=has_official,
        risk_flags=risk_flags,
    )
    ai_equiv = AIEditorOutput(
        headline_en=draft.headline_en,
        headline_vi=draft.headline_vi,
        summary_vi=draft.summary_vi,
        article_en=draft.article_en,
        topic=draft.topic,
        event_at=draft.event_at,
        verification_status=final_status,
        claims=draft.claims,
        key_figures=draft.key_figures,
        potential_impact_vi=draft.potential_impact_vi,
        risk_flags=risk_flags,
        importance_components=ImportanceComponents(
            economic_impact=draft.score.economic_impact,
            timeliness=draft.score.timeliness,
            audience_relevance=draft.score.audience_relevance,
            novelty=draft.score.novelty,
        ),
        post_en=draft.post_en,
        post_vi=draft.post_vi,
        thread_en=draft.thread_en,
        thread_vi=draft.thread_vi,
        card_headline=draft.card_headline,
        card_metric=draft.card_metric,
        what_changed=draft.what_changed,
    )
    score = compute_score(cluster, evidence, ai_equiv, scoring_cfg, now=now)

    blocking_set = set(scoring_cfg.blocking_risk_flags)
    has_blocking_flag = any(flag in blocking_set for flag in risk_flags)

    if final_status == VerificationStatus.VERIFIED and not has_blocking_flag:
        passed = score.eligible_dashboard
        suggested_status = DraftStatus.READY if passed else DraftStatus.NEW
    else:
        passed = False
        suggested_status = DraftStatus.NEEDS_REVIEW

    return QualityGateResult(
        passed=passed,
        final_verification_status=final_status,
        suggested_draft_status=suggested_status,
        risk_flags=risk_flags,
        reasons=reasons,
        score=score,
    )
