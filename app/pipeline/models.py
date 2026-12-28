"""官网调研、人工选钩子与口播生成的数据契约。"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.assets_loader import (
    FactConflictRecord, OfficialResearchTargets, ResolvedFactResult,
)
from app.hot_news import HotNewsContext
from app.pipeline.critic_models import CriticReport, ScriptDraftInput
from app.style_packs import DEFAULT_STYLE_PACK_ID

__all__ = [
    "LiveSearchCategory", "HookOptionId", "TrafficMode", "TopicRequest", "LiveOfficialEvidence",
    "LocalKBFactReference", "MergedResearchBundle", "HookOption", "RouterOutput", "OutlineSection",
    "ScriptOutline", "PipelineRunResult",
]

LiveSearchCategory = Literal[
    "university_official_admissions", "government_immigration_and_education_policy",
    "study_abroad_breaking_news",
    "industry_authoritative_data", "industry_breaking_news",
]
HookOptionId = Literal["A", "B", "C"]
TrafficMode = Literal["pure_organic", "organic_soft_hook"]


class _PipelineModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TopicRequest(_PipelineModel):
    topic: str = Field(min_length=2)
    target_countries: list[str] = Field(default_factory=list)
    target_schools: list[str] = Field(default_factory=list)
    target_audience: str = "留学申请学生及家长"
    platform: Literal["xiaohongshu", "douyin"] = "xiaohongshu"
    target_duration_minutes: int = Field(default=4, ge=1, le=15)
    include_lead_magnet: bool = True
    traffic_mode: TrafficMode = "pure_organic"
    preferred_architecture: str | None = None
    style_pack_id: str = DEFAULT_STYLE_PACK_ID
    style_profile_id: str | None = None
    hot_news_context: HotNewsContext | None = None
    ip_profile_id: str | None = None
    industry: str = "study_abroad"
    ip_context: dict[str, Any] | None = None


class LiveOfficialEvidence(_PipelineModel):
    title: str
    url: str
    domain: str
    category: LiveSearchCategory
    snippet: str
    retrieved_at: str
    extracted_facts: dict[str, str] = Field(default_factory=dict)


class LocalKBFactReference(_PipelineModel):
    category_id: str
    category_name: str
    name: str
    relative_path: str
    fact_only_isolation: bool
    snippet: str
    rule_note: str


class MergedResearchBundle(_PipelineModel):
    topic: str
    country_codes: list[str]
    school_ids: list[str]
    official_targets: OfficialResearchTargets
    live_evidences: list[LiveOfficialEvidence]
    resolved_facts: list[ResolvedFactResult]
    conflicts_found: list[FactConflictRecord]
    matched_case_ids: list[str]
    matched_insight_ids: list[str]
    recommended_magnet_id: str | None
    live_search_succeeded: bool
    domain_mode: str = "study_abroad"
    local_kb_references: list[LocalKBFactReference] = Field(default_factory=list)
    research_notes: list[str] = Field(default_factory=list)


class HookOption(_PipelineModel):
    option_id: HookOptionId
    hook_type_id: str
    bridge_type_id: str
    opening_3s_text: str
    bridge_sentence: str
    core_conclusion_sentence: str
    rationale: str


class RouterOutput(_PipelineModel):
    architecture_id: str
    architecture_name: str
    style_pack_id: str = DEFAULT_STYLE_PACK_ID
    routing_rationale: str
    hook_options: list[HookOption] = Field(min_length=3, max_length=3)
    recommended_case_ids: list[str]
    recommended_magnet_id: str | None


class OutlineSection(_PipelineModel):
    stage_name: str
    goal: str
    key_facts_to_use: list[str]
    metaphor_or_micro_hook: str
    target_emotion: str


class ScriptOutline(_PipelineModel):
    architecture_id: str
    selected_hook: HookOption
    core_metaphor: str
    sections: list[OutlineSection] = Field(min_length=3)
    ending_cta_strategy: str


class PipelineRunResult(_PipelineModel):
    request: TopicRequest
    research: MergedResearchBundle
    router: RouterOutput
    selected_hook_option_id: HookOptionId
    outline: ScriptOutline
    final_draft: ScriptDraftInput
    critic_report: CriticReport
    revision_rounds: int = Field(ge=0)
    revision_history: list[CriticReport]
