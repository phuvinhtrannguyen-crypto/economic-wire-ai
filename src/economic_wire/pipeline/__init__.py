"""Economic Wire AI processing pipeline package."""

from economic_wire.pipeline.cluster import ClusterResult, cluster_events
from economic_wire.pipeline.deduplicate import DeduplicationResult, deduplicate_articles
from economic_wire.pipeline.evidence import EvidenceBundle, build_evidence_bundle
from economic_wire.pipeline.normalize import (
    canonicalize_url,
    extract_reporting_period,
    infer_independent_group_key,
    normalize_article,
    normalize_articles,
    sanitize_untrusted_text,
)
from economic_wire.pipeline.quality_gate import (
    QualityGateResult,
    compute_x_weighted_length,
    evaluate_quality_gates,
    revalidate_edited_draft,
)
from economic_wire.pipeline.score import compute_score

__all__ = [
    "ClusterResult",
    "DeduplicationResult",
    "EvidenceBundle",
    "QualityGateResult",
    "build_evidence_bundle",
    "canonicalize_url",
    "cluster_events",
    "compute_score",
    "compute_x_weighted_length",
    "deduplicate_articles",
    "evaluate_quality_gates",
    "extract_reporting_period",
    "infer_independent_group_key",
    "normalize_article",
    "normalize_articles",
    "revalidate_edited_draft",
    "sanitize_untrusted_text",
]
