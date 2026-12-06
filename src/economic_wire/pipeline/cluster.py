"""Cross-lingual event clustering, candidate blocking, and revision detection."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from economic_wire.models import (
    EventCluster,
    NormalizedArticle,
    Topic,
    TrustTier,
    VerificationStatus,
)
from economic_wire.pipeline.normalize import extract_canonical_numbers, periods_compatible

_TRUST_PRIORITY: dict[TrustTier, int] = {
    TrustTier.OFFICIAL_PRIMARY: 0,
    TrustTier.REPUTABLE_MEDIA: 1,
    TrustTier.DISCOVERY_ONLY: 2,
}

_INSTITUTION_ENTITIES = frozenset(
    {"FED", "ECB", "BOE", "BOJ", "SBV", "IMF", "WORLD_BANK", "OECD", "BIS"}
)
_INDICATOR_ENTITIES = frozenset({"CPI", "PCE", "PPI", "GDP", "NFP", "UNEMPLOYMENT"})
_ASSET_ENTITIES = frozenset({"GOLD", "BITCOIN", "VN_INDEX", "SP500", "USD_VND"})

_CONCEPT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "CONCEPT_HOLD",
        re.compile(
            r"\b(?:hold|holds|held|unchanged|steady|pause|paused|keep|keeps|kept|maintain|"
            r"giữ\s+nguyên|duy\s+trì|không\s+đổi|tạm\s+dừng)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONCEPT_CUT",
        re.compile(
            r"\b(?:cut|cuts|lower|lowers|lowered|trim|slash|reduce|"
            r"(?<!chưa\s)(?<!không\s)(?:giảm|hạ|cắt\s+giảm))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONCEPT_HIKE",
        re.compile(
            r"\b(?:hike|hikes|hiked|raise|raises|raised|lift|increase|"
            r"(?<!tăng\s)nâng|tăng(?!\s+trưởng))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONCEPT_UP",
        re.compile(
            r"\b(?:rise|rises|rose|jump|jumps|surge|surges|accelerate|accelerates|climb|"
            r"grow|grows|grew|expand|expands|expanded|"
            r"tăng\s+trưởng|bật\s+tăng|tăng\s+tốc|leo\s+thang|vượt)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONCEPT_DOWN",
        re.compile(
            r"\b(?:fall|falls|fell|drop|drops|decline|declines|cool|cools|ease|eases|slow|slows|"
            r"contract|contracts|hạ\s+nhiệt|chậm\s+lại|suy\s+giảm|lao\s+dốc)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONCEPT_RATE",
        re.compile(
            r"\b(?:interest\s+rates?|benchmark\s+rates?|policy\s+rates?|target\s+range|"
            r"fed\s+funds|lãi\s+suất(?:\s+điều\s+hành)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONCEPT_REVISED",
        re.compile(
            r"\b(?:revised?|revision|adjust(?:ed)?|upgrad(?:e|ed)|downgrad(?:e|ed)|"
            r"điều\s+chỉnh|sửa\s+đổi|cập\s+nhật)\b",
            re.IGNORECASE,
        ),
    ),
)

_REVISION_MARKER_RE = re.compile(
    r"\b(?:revised?|revision|revises|adjust(?:ed|s)?|upgrad(?:e|ed|es)|"
    r"downgrad(?:e|ed|es)|updated?|follow-?up|minutes\s+show|"
    r"điều\s+chỉnh|sửa\s+đổi|cập\s+nhật|bổ\s+sung|nâng\s+dự\s+báo|hạ\s+dự\s+báo)\b",
    re.IGNORECASE,
)

_JURISDICTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "US",
        re.compile(
            r"\b(?:u\.?s\.?|united\s+states|america|american|mỹ|hoa\s+kỳ|bls|bea|fed|fomc|treasury)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "VN",
        re.compile(
            r"\b(?:vietnam|việt\s+nam|vn-?index|sbv|nhnn|ngân\s+hàng\s+nhà\s+nước|"
            r"sjc|vnd|cục\s+thống\s+kê|tổng\s+cục\s+thống\s+kê)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "EU",
        re.compile(
            r"\b(?:eurozone|euro\s+area|ecb|eurostat|châu\s+âu)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "UK",
        re.compile(
            r"\b(?:u\.?k\.?|britain|british|boe|bank\s+of\s+england)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "JP",
        re.compile(
            r"(?:\b(?:japan|japanese|boj|bank\s+of\s+japan|yen|tokyo|nikkei|nhật\s+bản)\b|"
            r"日銀|日本銀行|円安|円高|円相場|総務省|内閣府|財務省|日経平均|東証)",
            re.IGNORECASE,
        ),
    ),
)

_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "and",
        "or",
        "that",
        "this",
        "after",
        "amid",
        "into",
        "over",
        "của",
        "và",
        "các",
        "tại",
        "trong",
        "với",
        "cho",
        "khi",
        "về",
        "theo",
        "ở",
        "mức",
        "đã",
        "đang",
        "sẽ",
        "này",
        "đến",
        "từ",
        "lên",
        "xuống",
    }
)


class ClusterResult(BaseModel):
    clusters: list[EventCluster] = Field(default_factory=list)
    new_clusters: list[EventCluster] = Field(default_factory=list)
    updated_clusters: list[EventCluster] = Field(default_factory=list)


def _article_timestamp(article: NormalizedArticle) -> datetime:
    return article.published_at or article.event_at or article.fetched_at


def _cluster_timestamp(cluster: EventCluster) -> datetime:
    if cluster.event_at is not None:
        return cluster.event_at
    if cluster.articles:
        return max(_article_timestamp(a) for a in cluster.articles)
    return cluster.last_updated_at


def _extract_concepts(text: str) -> set[str]:
    concepts: set[str] = set()
    for tag, pattern in _CONCEPT_PATTERNS:
        if pattern.search(text):
            concepts.add(tag)
    return concepts


def _extract_jurisdictions(text: str) -> set[str]:
    found: set[str] = set()
    for code, pattern in _JURISDICTION_PATTERNS:
        if pattern.search(text):
            found.add(code)
    return found


def _extract_content_tokens(text: str) -> set[str]:
    nfc = unicodedata.normalize("NFC", text).lower()
    nfc = re.sub(r"(\d),(\d)", r"\1.\2", nfc)
    tokens = re.findall(r"[\w.%-]+", nfc)
    return {t for t in tokens if len(t) > 1 and t not in _STOPWORDS}


def _non_year_numbers(text: str) -> set[str]:
    nums = extract_canonical_numbers(text, include_ambiguous=False)
    return {
        n
        for n in nums
        if not (n.isdigit() and len(n) == 4 and 1990 <= int(n) <= 2099)
    }


def _primary_topic(article: NormalizedArticle) -> Topic:
    for t in article.topics:
        if t != Topic.OTHER:
            return t
    return article.topics[0] if article.topics else Topic.OTHER


def _compatible_topics(art: NormalizedArticle, cluster: EventCluster) -> bool:
    art_topics = {t for t in art.topics if t != Topic.OTHER}
    if not art_topics or cluster.topic == Topic.OTHER:
        return True
    if cluster.topic in art_topics:
        return True
    # Allow cross-topic linkage on strong macro entities (e.g., Fed + inflation)
    shared_entities = set(art.entities) & set(cluster.entities)
    if shared_entities & (_INSTITUTION_ENTITIES | _INDICATOR_ENTITIES):
        macro_pair = {Topic.MONETARY_POLICY, Topic.INFLATION, Topic.JOBS, Topic.GDP, Topic.FX}
        if cluster.topic in macro_pair and (art_topics & macro_pair):
            return True
    return False


def _regions_compatible(art: NormalizedArticle, cluster: EventCluster) -> bool:
    if art.region == "GLOBAL" or cluster.region == "GLOBAL":
        return True
    if art.region == cluster.region:
        return True
    # Cross-lingual entity overlap can connect e.g. VN outlet writing about US Fed
    shared_entities = set(art.entities) & set(cluster.entities)
    return bool(shared_entities)


def _has_entity_or_jurisdiction_conflict(
    art: NormalizedArticle,
    cluster: EventCluster,
) -> bool:
    art_entities = set(art.entities)
    clu_entities = set(cluster.entities)

    for exclusive_group in (_INSTITUTION_ENTITIES, _INDICATOR_ENTITIES, _ASSET_ENTITIES):
        art_sub = art_entities & exclusive_group
        clu_sub = clu_entities & exclusive_group
        if art_sub and clu_sub and art_sub.isdisjoint(clu_sub):
            return True

    art_text = f"{art.title} {art.summary_excerpt}"
    clu_text = f"{cluster.canonical_title} " + " ".join(
        a.summary_excerpt for a in cluster.articles[:3]
    )
    art_jur = _extract_jurisdictions(art_text)
    clu_jur = _extract_jurisdictions(clu_text)
    return bool(art_jur and clu_jur and art_jur.isdisjoint(clu_jur))


def _cluster_similarity(article: NormalizedArticle, cluster: EventCluster) -> float:
    if not periods_compatible(article.reporting_period, cluster.reporting_period):
        return 0.0

    # Time proximity blocking (allow up to 60 days for explicit YYYY-MM / YYYY-QN macro revisions)
    has_exact_year_subperiod = bool(
        article.reporting_period
        and cluster.reporting_period
        and article.reporting_period == cluster.reporting_period
        and re.fullmatch(r"\d{4}-(?:Q[1-4]|H[12]|\d{2})", article.reporting_period)
    )
    max_hours = 1440 if has_exact_year_subperiod else 96
    delta_hours = abs(
        (_article_timestamp(article) - _cluster_timestamp(cluster)).total_seconds()
    ) / 3600.0
    if delta_hours > max_hours:
        return 0.0

    if not _compatible_topics(article, cluster):
        return 0.0
    if not _regions_compatible(article, cluster):
        return 0.0
    if _has_entity_or_jurisdiction_conflict(article, cluster):
        return 0.0

    art_entities = set(article.entities)
    clu_entities = set(cluster.entities)
    shared_entities = art_entities & clu_entities

    # Candidate blocking: require either same region+topic or shared entity
    same_region = (
        article.region == cluster.region
        or article.region == "GLOBAL"
        or cluster.region == "GLOBAL"
    )
    same_topic = (
        cluster.topic in set(article.topics)
        or cluster.topic == Topic.OTHER
        or not article.topics
    )
    same_region_topic = same_region and same_topic
    if not same_region_topic and not shared_entities:
        return 0.0

    art_text = f"{article.title} {article.summary_excerpt[:240]}"
    clu_title_and_lead = cluster.canonical_title
    if cluster.articles:
        clu_title_and_lead += " " + " ".join(
            a.summary_excerpt[:200] for a in cluster.articles[:2]
        )

    art_concepts = _extract_concepts(art_text)
    clu_concepts = _extract_concepts(clu_title_and_lead)
    art_nums = _non_year_numbers(article.title)
    clu_nums = _non_year_numbers(cluster.canonical_title)

    # Concept/entity/number alignment score (works both same-language and cross-lingually)
    concept_score = 0.0
    if shared_entities:
        # Overlap coefficient avoids penalizing when one headline names agency (BEA+GDP vs GDP)
        min_entity_len = min(len(art_entities), len(clu_entities))
        entity_overlap = len(shared_entities) / min_entity_len if min_entity_len else 0.0
        concept_score += 45.0 * entity_overlap + 15.0

        shared_concepts = art_concepts & clu_concepts
        concept_union = art_concepts | clu_concepts
        if shared_concepts and concept_union:
            concept_score += 30.0 * (len(shared_concepts) / len(concept_union)) + 10.0

        if art_nums and clu_nums and (art_nums & clu_nums):
            concept_score += 20.0
        if (
            article.reporting_period
            and cluster.reporting_period
            and article.reporting_period == cluster.reporting_period
        ):
            concept_score += 10.0

    # Same-language RapidFuzz title comparison
    cluster_langs = {a.language for a in cluster.articles}
    title_score = 0.0
    if not cluster_langs or article.language in cluster_langs:
        best_title_sim = 0.0
        ref_titles = [a.normalized_title for a in cluster.articles[:5]] or [
            cluster.canonical_title.lower()
        ]
        for ref_title in ref_titles:
            tsr = fuzz.token_sort_ratio(article.normalized_title, ref_title)
            tset = fuzz.token_set_ratio(article.normalized_title, ref_title) * 0.9
            best_title_sim = max(best_title_sim, tsr, tset)
        title_score = best_title_sim

    return min(100.0, max(title_score, concept_score))


def _is_article_already_in_cluster(
    article: NormalizedArticle,
    cluster: EventCluster,
) -> bool:
    for existing in cluster.articles:
        if existing.id == article.id or existing.canonical_url == article.canonical_url:
            return True
        if (
            article.source_guid is not None
            and existing.source_guid is not None
            and existing.source_id == article.source_id
            and existing.source_guid == article.source_guid
        ):
            return True
    return False


def _detect_material_change(
    article: NormalizedArticle,
    cluster: EventCluster,
) -> str | None:
    """Return a concise what_changed note for new figures/revisions/developments."""
    if not cluster.articles:
        return None

    existing_text = "\n".join(
        f"{a.title} {a.summary_excerpt} {a.content_excerpt}" for a in cluster.articles
    )
    new_text = f"{article.title} {article.summary_excerpt} {article.content_excerpt}".strip()

    existing_nums = _non_year_numbers(existing_text)
    new_nums = _non_year_numbers(new_text)
    added_nums = sorted(new_nums - existing_nums)

    has_revision_marker = bool(_REVISION_MARKER_RE.search(new_text))

    # 1. Explicit revision marker or genuinely new numeric figures
    if added_nums:
        nums_preview = ", ".join(added_nums[:4])
        prefix = "Revised/updated figures" if has_revision_marker else "New figures reported"
        source_label = article.source_name or article.source_id
        return f"{prefix} ({nums_preview}) from {source_label}: {article.title}"

    if has_revision_marker:
        # Ensure it's not identical to an existing title/summary
        max_sim = max(
            fuzz.token_sort_ratio(article.normalized_title, a.normalized_title)
            for a in cluster.articles
        )
        if max_sim < 92.0 or len(article.summary_excerpt) > 40:
            source_label = article.source_name or article.source_id
            return f"Updated/revised report from {source_label}: {article.title}"

    # 2. Check substantive new development (not mere title rewording with same data)
    existing_tokens = _extract_content_tokens(existing_text)
    new_tokens = _extract_content_tokens(new_text)
    if new_tokens and existing_tokens:
        novel_tokens = new_tokens - existing_tokens
        novelty_ratio = len(novel_tokens) / len(new_tokens)
        # Require substantial new content tokens AND an excerpt/body
        has_substantive_body = len(article.summary_excerpt or article.content_excerpt) >= 60
        if has_substantive_body and novelty_ratio >= 0.60 and len(novel_tokens) >= 6:
            source_label = article.source_name or article.source_id
            return f"New development from {source_label}: {article.title}"

    return None


def _recompute_cluster_metadata(cluster: EventCluster) -> None:
    if not cluster.articles:
        return

    best_article = min(
        cluster.articles,
        key=lambda a: (
            _TRUST_PRIORITY.get(a.trust_tier, 99),
            -len(a.content_excerpt or a.summary_excerpt),
        ),
    )
    cluster.canonical_title = best_article.title

    if cluster.topic == Topic.OTHER:
        for a in cluster.articles:
            candidate_topic = _primary_topic(a)
            if candidate_topic != Topic.OTHER:
                cluster.topic = candidate_topic
                break

    if cluster.region == "GLOBAL":
        for a in cluster.articles:
            if a.region != "GLOBAL":
                cluster.region = a.region
                break
        if cluster.region == "GLOBAL":
            inferred_jurs = _extract_jurisdictions(
                f"{cluster.canonical_title} "
                + " ".join(a.summary_excerpt[:200] for a in cluster.articles[:2])
            )
            if len(inferred_jurs) == 1:
                cluster.region = next(iter(inferred_jurs))

    merged_entities: list[str] = list(cluster.entities)
    for a in cluster.articles:
        for ent in a.entities:
            if ent not in merged_entities:
                merged_entities.append(ent)
    cluster.entities = merged_entities

    if cluster.reporting_period is None:
        for a in cluster.articles:
            if a.reporting_period is not None:
                cluster.reporting_period = a.reporting_period
                break

    cluster.independent_group_keys = list(
        dict.fromkeys(a.independent_group_key for a in cluster.articles)
    )
    cluster.has_official_primary = any(
        a.trust_tier == TrustTier.OFFICIAL_PRIMARY for a in cluster.articles
    )

    reliable_times = [
        a.published_at
        for a in cluster.articles
        if a.has_reliable_timestamp and a.published_at is not None
    ]
    if reliable_times:
        cluster.event_at = min(reliable_times)

    cluster.first_seen_at = min(_article_timestamp(a) for a in cluster.articles)
    cluster.last_updated_at = max(a.fetched_at for a in cluster.articles)

    # Set preliminary cluster-level verification status
    non_discovery_reliable_groups = {
        a.independent_group_key
        for a in cluster.articles
        if not a.is_discovery_only
        and a.trust_tier != TrustTier.DISCOVERY_ONLY
        and a.has_reliable_timestamp
    }
    has_reliable_official = any(
        a.trust_tier == TrustTier.OFFICIAL_PRIMARY and a.has_reliable_timestamp
        for a in cluster.articles
    )
    if has_reliable_official or len(non_discovery_reliable_groups) >= 2:
        cluster.verification_status = VerificationStatus.VERIFIED
    elif any(not a.is_discovery_only for a in cluster.articles):
        cluster.verification_status = VerificationStatus.NEEDS_REVIEW
    else:
        cluster.verification_status = VerificationStatus.UNVERIFIED


def _make_cluster_key(article: NormalizedArticle) -> str:
    topic_str = _primary_topic(article).value
    period_str = article.reporting_period or _article_timestamp(article).strftime("%Y-%m-%d")
    ent_str = "-".join(sorted(article.entities)[:3]).lower() or "macro"
    digest = hashlib.sha256(
        f"{article.region}:{topic_str}:{period_str}:{article.normalized_title}".encode()
    ).hexdigest()[:10]
    return f"{article.region.lower()}-{topic_str}-{ent_str}-{period_str.lower()}-{digest}"


def cluster_events(
    articles: list[NormalizedArticle],
    existing_clusters: list[EventCluster] | None = None,
    *,
    similarity_threshold: float = 75.0,
) -> ClusterResult:
    """Cluster normalized articles into cross-lingual Economic Events with revision tracking."""
    working_clusters: list[EventCluster] = [
        c.model_copy(deep=True) for c in (existing_clusters or [])
    ]
    existing_ids = {c.id for c in working_clusters}
    updated_ids: set[str] = set()
    new_clusters: list[EventCluster] = []

    # Process official/reputable articles first so canonical cluster properties anchor well
    ordered_articles = sorted(
        articles,
        key=lambda a: (
            _TRUST_PRIORITY.get(a.trust_tier, 99),
            _article_timestamp(a),
        ),
    )

    for art in ordered_articles:
        best_cluster: EventCluster | None = None
        best_score = 0.0

        for cluster in working_clusters:
            if _is_article_already_in_cluster(art, cluster):
                best_cluster = cluster
                best_score = 100.0
                break
            sim = _cluster_similarity(art, cluster)
            if sim >= similarity_threshold and sim > best_score:
                best_score = sim
                best_cluster = cluster

        if best_cluster is not None:
            if _is_article_already_in_cluster(art, best_cluster):
                continue

            if best_cluster.id in existing_ids:
                change_note = _detect_material_change(art, best_cluster)
                best_cluster.articles.append(art)
                _recompute_cluster_metadata(best_cluster)
                if change_note is not None:
                    best_cluster.revision += 1
                    best_cluster.what_changed = change_note
                updated_ids.add(str(best_cluster.id))
            else:
                best_cluster.articles.append(art)
                _recompute_cluster_metadata(best_cluster)
        else:
            new_cluster = EventCluster(
                cluster_key=_make_cluster_key(art),
                canonical_title=art.title,
                topic=_primary_topic(art),
                region=art.region,
                entities=list(art.entities),
                reporting_period=art.reporting_period,
                event_at=art.event_at,
                first_seen_at=_article_timestamp(art),
                last_updated_at=art.fetched_at,
                articles=[art],
                independent_group_keys=[art.independent_group_key],
                has_official_primary=(art.trust_tier == TrustTier.OFFICIAL_PRIMARY),
            )
            _recompute_cluster_metadata(new_cluster)
            working_clusters.append(new_cluster)
            new_clusters.append(new_cluster)

    updated_clusters = [c for c in working_clusters if str(c.id) in updated_ids]
    return ClusterResult(
        clusters=working_clusters,
        new_clusters=new_clusters,
        updated_clusters=updated_clusters,
    )
