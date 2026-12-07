"""Structured Pydantic response schemas for Gemini AI Editor and conversion to domain models."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from economic_wire.desks import get_headings_for_language
from economic_wire.models import (
    AIEditorOutput,
    Claim,
    ClaimKind,
    FigureKind,
    ImportanceComponents,
    KeyFigure,
    RiskFlag,
    Topic,
    VerificationStatus,
    ensure_utc_datetime,
)

PROMPT_VERSION = "editor_v2"

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class ClaimSchema(BaseModel):
    text: str = Field(min_length=1, description="Factual or reported claim statement.")
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="List of cited evidence IDs (e.g. ['ev-1']) supporting this claim.",
    )
    kind: ClaimKind = Field(description="Epistemic kind: fact | reported | forecast.")


class KeyFigureSchema(BaseModel):
    label: str = Field(min_length=1, description="Metric name, e.g. 'US CPI YoY'.")
    value: str = Field(
        min_length=1,
        description="Numeric value verbatim from evidence, e.g. '2.6%'.",
    )
    unit: str = Field(default="", description="Exact unit (%, percentage points, bps, USD, VND).")
    period: str = Field(default="", description="Reporting period, e.g. '2026-10' or 'Q3 2026'.")
    figure_kind: FigureKind = Field(
        default=FigureKind.ACTUAL,
        description="actual | forecast | previous | revised.",
    )
    seasonal_adjustment: str | None = Field(
        default=None,
        description="Seasonal adjustment if stated (SA, NSA) or null.",
    )
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="Cited evidence IDs containing this figure.",
    )


class ImportanceComponentsSchema(BaseModel):
    economic_impact: int = Field(ge=0, le=30)
    timeliness: int = Field(ge=0, le=20)
    audience_relevance: int = Field(ge=0, le=10)
    novelty: int = Field(ge=0, le=10)


class AIEditorResponseSchema(BaseModel):
    """Gemini-compatible structured JSON schema matching SPEC 7.2."""

    article_language: str = Field(
        default="en",
        description="Target output language code from CLUSTER_METADATA ('en', 'vi', or 'ja').",
    )
    headline_en: str = Field(
        min_length=1,
        description="Primary authoritative financial headline in the target_language.",
    )
    headline_vi: str = Field(
        min_length=1,
        description="Secondary editorial subheadline / deck in the target_language.",
    )
    summary_vi: str = Field(
        min_length=1,
        description="Concise 2-3 sentence executive summary in the target_language.",
    )
    article_en: str = Field(
        default="",
        description=(
            "Executive Lead opening of the feature article: 2-3 full paragraphs "
            "in the target_language (no Markdown heading)."
        ),
    )
    section_data_breakdown: str = Field(
        default="",
        description=(
            "Detailed body for 'Key Developments & Data Breakdown': 3 full paragraphs "
            "in the target_language (no ## heading line)."
        ),
    )
    section_macro_context: str = Field(
        default="",
        description=(
            "Detailed body for 'Macroeconomic Context': 3 full paragraphs "
            "in the target_language (no ## heading line)."
        ),
    )
    section_policy_dynamics: str = Field(
        default="",
        description=(
            "Detailed body for 'Policy & Institutional Dynamics': 2-3 full paragraphs "
            "in the target_language (no ## heading line)."
        ),
    )
    section_market_implications: str = Field(
        default="",
        description=(
            "Detailed body for 'Market & Cross-Asset Implications': 2-3 full paragraphs "
            "in the target_language (no ## heading line)."
        ),
    )
    topic: Topic
    event_at: str | None = Field(
        default=None,
        description="ISO-8601 UTC event timestamp if known from evidence, else null.",
    )
    verification_status: VerificationStatus
    claims: list[ClaimSchema] = Field(default_factory=list)
    key_figures: list[KeyFigureSchema] = Field(default_factory=list)
    potential_impact_vi: str = Field(default="")
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    importance_components: ImportanceComponentsSchema
    post_en: str = Field(default="")
    post_vi: str = Field(default="")
    thread_en: list[str] = Field(default_factory=list)
    thread_vi: list[str] = Field(default_factory=list)
    card_headline: str = Field(default="")
    card_metric: str = Field(default="")
    x_worthiness: Literal["high", "medium", "skip"] = Field(
        default="high",
        description=(
            "'high' for market-moving macro/finance/tech news, 'medium' for useful sector updates, "
            "'skip' if mundane administrative/lifestyle/non-market fluff unworthy of Financial X."
        ),
    )
    image_search_queries: list[str] = Field(
        default_factory=list,
        description=(
            "3 specific Google Images photography search queries in English (e.g. "
            "'Jerome Powell Federal Reserve press conference', "
            "'Tokyo Stock Exchange trading board') for real-world news photos."
        ),
    )
    what_changed: str | None = Field(default=None)

    def to_ai_editor_output(self) -> AIEditorOutput:
        """Convert validated Gemini response schema into domain AIEditorOutput."""
        parsed_event_at = None
        if self.event_at and self.event_at.strip():
            try:
                parsed_event_at = ensure_utc_datetime(self.event_at)
            except (ValueError, TypeError):
                parsed_event_at = None

        def _clean_section(raw_sec: str) -> str:
            cleaned = raw_sec.strip()
            cleaned = re.sub(r"^#{1,3}\s+[^\n]+\n+", "", cleaned).strip()
            return cleaned

        sec_data = _clean_section(self.section_data_breakdown)
        sec_macro = _clean_section(self.section_macro_context)
        sec_policy = _clean_section(self.section_policy_dynamics)
        sec_market = _clean_section(self.section_market_implications)
        lead_text = self.article_en.strip()

        h1, h2, h3, h4 = get_headings_for_language(self.article_language)
        if sec_data or sec_macro or sec_policy or sec_market:
            blocks: list[str] = []
            if lead_text:
                blocks.append(lead_text)
            if sec_data:
                blocks.append(f"## {h1}\n{sec_data}")
            if sec_macro:
                blocks.append(f"## {h2}\n{sec_macro}")
            if sec_policy:
                blocks.append(f"## {h3}\n{sec_policy}")
            if sec_market:
                blocks.append(f"## {h4}\n{sec_market}")
            assembled_article = "\n\n".join(blocks)
        else:
            assembled_article = lead_text

        return AIEditorOutput(
            headline_en=self.headline_en.strip(),
            headline_vi=self.headline_vi.strip(),
            summary_vi=self.summary_vi.strip(),
            article_en=assembled_article,
            x_worthiness=self.x_worthiness,
            image_search_queries=[
                q.strip() for q in self.image_search_queries if q and q.strip()
            ][:4],
            topic=self.topic,
            event_at=parsed_event_at,
            verification_status=self.verification_status,
            claims=[
                Claim(
                    text=c.text.strip(),
                    evidence_ids=[eid.strip() for eid in c.evidence_ids if eid.strip()],
                    kind=c.kind,
                )
                for c in self.claims
            ],
            key_figures=[
                KeyFigure(
                    label=k.label.strip(),
                    value=k.value.strip(),
                    unit=k.unit.strip(),
                    period=k.period.strip(),
                    figure_kind=k.figure_kind,
                    seasonal_adjustment=k.seasonal_adjustment,
                    evidence_ids=[eid.strip() for eid in k.evidence_ids if eid.strip()],
                )
                for k in self.key_figures
            ],
            potential_impact_vi=self.potential_impact_vi.strip(),
            risk_flags=list(dict.fromkeys(self.risk_flags)),
            importance_components=ImportanceComponents(
                economic_impact=self.importance_components.economic_impact,
                timeliness=self.importance_components.timeliness,
                audience_relevance=self.importance_components.audience_relevance,
                novelty=self.importance_components.novelty,
            ),
            post_en=self.post_en.strip(),
            post_vi=self.post_vi.strip(),
            thread_en=[part.strip() for part in self.thread_en if part.strip()],
            thread_vi=[part.strip() for part in self.thread_vi if part.strip()],
            card_headline=self.card_headline.strip(),
            card_metric=self.card_metric.strip(),
            what_changed=(
                self.what_changed.strip()
                if self.what_changed and self.what_changed.strip()
                else None
            ),
        )


def strip_json_fences(raw_text: str) -> str:
    """Strip optional markdown code fences around JSON output."""
    match = _CODE_FENCE_RE.match(raw_text.strip())
    if match:
        return match.group(1).strip()
    return raw_text.strip()


def parse_ai_editor_output(payload: str | dict[str, Any] | AIEditorOutput) -> AIEditorOutput:
    """Parse raw JSON string, dict, or AIEditorOutput into validated AIEditorOutput."""
    if isinstance(payload, AIEditorOutput):
        return payload
    if isinstance(payload, dict):
        # Accept either AIEditorResponseSchema-shaped dict or direct AIEditorOutput dict
        schema_obj = AIEditorResponseSchema.model_validate(payload)
        return schema_obj.to_ai_editor_output()
    cleaned = strip_json_fences(payload)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("AI response JSON root must be an object")
    schema_obj = AIEditorResponseSchema.model_validate(data)
    return schema_obj.to_ai_editor_output()
