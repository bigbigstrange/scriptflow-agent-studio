"""文稿质检的输入、语义评判与报告契约。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.assets_loader import RedlineId, ResolvedFactResult

__all__ = [
    "FactCitation", "ScriptDraftInput", "RedlineViolation", "RedlineScorecard",
    "SemanticJudgment", "ScriptMetrics", "CriticReport",
]


class _CriticModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FactCitation(_CriticModel):
    claim: str
    fact_source: Literal["official_live", "official_live_confirmed", "local_static_asset"]
    source_url: str | None = None
    country_code: str | None = None
    school_id: str | None = None


class KnowledgeCitation(_CriticModel):
    source: int
    excerpt: str
    sentence: str


class ScriptDraftInput(_CriticModel):
    title: str
    body: str
    referenced_case_ids: list[str] = Field(default_factory=list)
    referenced_magnet_ids: list[str] = Field(default_factory=list)
    kb_citations: list[KnowledgeCitation] = Field(default_factory=list)
    fact_citations: list[FactCitation] = Field(default_factory=list)
    resolved_facts: list[ResolvedFactResult] = Field(default_factory=list)


class RedlineViolation(_CriticModel):
    redline_id: RedlineId
    severity: Literal["VETO", "WARNING"]
    code: str
    message: str
    evidence: str
    fix_suggestion: str


class RedlineScorecard(_CriticModel):
    redline_id: RedlineId
    name: str
    passed: bool
    score: int = Field(ge=0, le=100)
    violations: list[RedlineViolation]


class SemanticJudgment(_CriticModel):
    hook_score: int = Field(ge=0, le=100)
    conclusion_within_first_3_sentences: bool
    metaphor_count: int = Field(ge=0)
    emotional_turn_count: int = Field(ge=0)
    notes: list[str] = Field(default_factory=list)


class ScriptMetrics(_CriticModel):
    total_chars: int
    sentence_count: int
    opening_25_chars: str
    first_3_sentences: list[str]
    avg_sentence_chars: float
    max_sentence_chars: int
    long_sentence_count: int
    long_sentence_ratio: float
    ai_banned_hits: list[str]
    old_script_hits: list[str]
    xhs_hard_ban_hits: list[str]
    metaphor_markers_found: list[str]
    emotional_turn_markers_found: list[str]


class CriticReport(_CriticModel):
    passed: bool
    overall_score: int = Field(ge=0, le=100)
    veto_count: int
    warning_count: int
    metrics: ScriptMetrics
    scorecards: list[RedlineScorecard]
    violations: list[RedlineViolation]
    rewrite_instructions: list[str]
