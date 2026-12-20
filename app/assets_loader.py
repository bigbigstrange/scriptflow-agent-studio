"""加载阶段一知识资产，查询官网检索入口并裁决实时事实。"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


DEFAULT_ASSETS_DIR: Path = Path(__file__).resolve().parent / "assets"
OfficialRule = Literal["official_live_overrides_local"]
CountryCode = Literal["UK", "HK", "SG", "AU", "NZ", "US", "MO", "CA", "EU_CH_ASIA"]
ArchitectureId = Literal[
    "evolution_blocks", "detective_flashback", "ideal_model_plus_friction",
    "onion_four_layers", "multi_entity_comparison",
]
RedlineId = Literal[
    "hook_strength", "conclusion_early", "emotion_and_metaphor",
    "anti_ai_and_conciseness", "fact_grounding_and_compliance",
]
NonEmptyTexts = Annotated[list[str], Field(min_length=1)]


class AssetModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DatedMeta(AssetModel):
    version: str
    updated_at: str


class GoldenBenchmarkMeta(DatedMeta):
    scope: str


class TopicEndingExample(AssetModel):
    topic_type: str
    decision_point: str
    ending_example: str


class GoldenBenchmarksAsset(AssetModel):
    meta: GoldenBenchmarkMeta
    anti_cliche_rules: NonEmptyTexts
    topic_specific_ending_examples: list[TopicEndingExample] = Field(min_length=3)
    ending_anti_copy_rule: str


class OralStyleMeta(DatedMeta):
    description: str


class OralTransitionSlot(AssetModel):
    slot_id: str
    name: str
    purpose: str
    phrases: NonEmptyTexts


class OralCadenceMove(AssetModel):
    id: str
    name: str
    technique: str
    example: str


class OralRewritePair(AssetModel):
    before: str
    after: str


class OralStyleBankAsset(AssetModel):
    meta: OralStyleMeta
    usage_rules: NonEmptyTexts
    transition_slots: list[OralTransitionSlot] = Field(min_length=6)
    xiaolin_cadence_moves: list[OralCadenceMove] = Field(min_length=5)
    written_to_oral_pairs: list[OralRewritePair] = Field(min_length=6)


class OfficialVerificationPolicy(AssetModel):
    require_live_official_fetch: Literal[True]
    conflict_resolution_rule: OfficialRule
    priority_order: NonEmptyTexts
    on_conflict_action: Literal["adopt_official_live_and_flag_local_stale"]
    live_search_categories: NonEmptyTexts
    freshness_sensitive_fields: NonEmptyTexts

    @field_validator("require_live_official_fetch", mode="before")
    @classmethod
    def require_true(cls, value: Any) -> bool:
        if value is not True:
            raise ValueError("require_live_official_fetch must be true")
        return True


class OfficialPolicySource(AssetModel):
    name: str
    domain: str
    category: str


class NationalPolicyItem(AssetModel):
    policy_id: str
    title: str
    summary: str
    effective_date: str
    verified_official: bool
    key_numbers: list[str]


class UniversityProfile(AssetModel):
    school_id: str
    name_zh: str
    name_en: str
    aliases: list[str]
    official_domains: NonEmptyTexts
    admissions_urls: NonEmptyTexts
    ranking_and_tier_note: str
    annual_cost_cny: str
    admission_thresholds: list[str]
    flagship_programs: list[str]
    special_rules: list[str]


class CountryKnowledge(AssetModel):
    country_code: CountryCode
    name_zh: str
    name_en: str
    official_policy_sources: list[OfficialPolicySource]
    annual_cost_summary_cny: str
    national_policies: list[NationalPolicyItem]
    visa_and_employment: dict[str, str]
    universities: Annotated[list[UniversityProfile], Field(min_length=1)]


class ContrarianInsight(AssetModel):
    insight_id: str
    title: str
    myth_debunked: str
    fact_support: str
    country_codes: list[CountryCode]
    recommended_architecture: ArchitectureId


class FactsMeta(DatedMeta):
    organization_hierarchy: Literal["country -> university"]
    fact_grounding_rule: str


class TopUpRegion(AssetModel):
    region: str
    friendliness: str
    assessment: str


class Scholarship(AssetModel):
    program: str
    support: str
    conditions: str


class BiotechHub(AssetModel):
    region: str
    evidence: str
    universities: str


class ArtDestination(AssetModel):
    region: str
    summary: str


class ResearchTool(AssetModel):
    name: str
    domain: str
    purpose: str


class CrossCountryRules(AssetModel):
    top_up_region_matrix: list[TopUpRegion]
    global_scholarships: list[Scholarship]
    biotech_global_hubs: list[BiotechHub]
    art_high_roi_destinations: list[ArtDestination]
    diy_official_tools: list[ResearchTool]
    cscse_verification_rules: dict[str, str]
    domestic_public_sector_redline: str


class StudyAbroadFactsAsset(AssetModel):
    meta: FactsMeta
    verification_policy: OfficialVerificationPolicy
    countries: list[CountryKnowledge] = Field(min_length=9, max_length=9)
    cross_country_rules: CrossCountryRules
    contrarian_insights: list[ContrarianInsight] = Field(min_length=22, max_length=22)

    @model_validator(mode="after")
    def validate_directory(self) -> Self:
        if len({country.country_code for country in self.countries}) != 9:
            raise ValueError("expected nine distinct country codes")
        ids = [u.school_id.casefold() for c in self.countries for u in c.universities]
        if len(ids) != 61 or len(set(ids)) != len(ids):
            raise ValueError("expected 61 distinct school IDs")
        if {i.insight_id for i in self.contrarian_insights} != {f"{i:02}" for i in range(1, 23)}:
            raise ValueError("expected insight IDs 01 through 22")
        return self


class PatternMeta(AssetModel):
    version: str
    source: str
    sole_writing_methodology: Literal[True]
    description: str


class NamedPattern(AssetModel):
    id: str
    name: str


class XiaoLinHook(NamedPattern):
    approx_count: int
    psychology: str
    examples: NonEmptyTexts
    template: str
    study_abroad_adaptation: str


class XiaoLinBridge(NamedPattern):
    solves_flaw: str
    logic: str
    examples: NonEmptyTexts


class XiaoLinArchitecture(NamedPattern):
    id: ArchitectureId
    best_for_study_abroad: str
    stages: NonEmptyTexts
    xiaolin_examples: NonEmptyTexts


class RhythmValve(NamedPattern):
    mechanism: str
    triggers_or_phrases: NonEmptyTexts


class MetaphorPool(NamedPattern):
    xiaolin_examples: NonEmptyTexts
    study_abroad_examples: NonEmptyTexts
    technique: str


class DeAiOralDictionary(AssetModel):
    banned_written_connectors: NonEmptyTexts
    connector_replacements: dict[str, list[str]]
    dialog_particles: NonEmptyTexts
    roleplay_rules: NonEmptyTexts
    self_deprecation_phrases: NonEmptyTexts


class XiaoLinPatternsAsset(AssetModel):
    meta: PatternMeta
    hooks: list[XiaoLinHook] = Field(min_length=7, max_length=7)
    bridges: list[XiaoLinBridge] = Field(min_length=6, max_length=6)
    architectures: list[XiaoLinArchitecture] = Field(min_length=5, max_length=5)
    rhythm_valves: list[RhythmValve] = Field(min_length=7, max_length=7)
    metaphor_pools: list[MetaphorPool] = Field(min_length=4, max_length=4)
    de_ai_oral_dictionary: DeAiOralDictionary


class PersonaMeta(DatedMeta):
    style_isolation_enforced: Literal[True]


class AccountProfile(AssetModel):
    nickname: str
    account_id: str
    verification: str
    followers: str
    interaction: str
    location: str | None = None
    certified_entity: str | None = None


class PlatformAccounts(AssetModel):
    xiaohongshu: AccountProfile
    douyin: AccountProfile


class PersonaStance(AssetModel):
    commercial_foundation_programs: str
    free_ipad_promo_policy: str


class PersonaProfile(AssetModel):
    ip_name: str
    accounts: PlatformAccounts
    company_entity: str
    studio_name: str
    academic_credentials: NonEmptyTexts
    years_experience: Literal[9]
    track_record_summary: str
    team_positioning: str
    core_values: NonEmptyTexts
    stance_consistency: PersonaStance
    writing_isolation_rules: NonEmptyTexts


class RealStudentCase(AssetModel):
    case_id: str
    title: str
    case_type: str
    country_code: CountryCode
    target_school: str
    student_background: str
    key_strategy_or_pitfall: str
    outcome: str
    applicable_topics: NonEmptyTexts
    verified_real: Literal[True]


class AudiencePainQuote(AssetModel):
    quote_id: str
    scenario: str
    raw_quotes: NonEmptyTexts
    source_platform: str


class PersonaAndCasesAsset(AssetModel):
    meta: PersonaMeta
    persona: PersonaProfile
    real_cases: list[RealStudentCase] = Field(min_length=12, max_length=12)
    real_audience_pain_quotes: list[AudiencePainQuote] = Field(min_length=6, max_length=6)


class RedlineRule(NamedPattern):
    id: RedlineId
    severity: Literal["VETO"]
    check_type: str
    numeric_thresholds: dict[str, int]
    pass_criteria: str
    fail_examples: NonEmptyTexts


class XiaohongshuCompliance(AssetModel):
    content_ratio_rule: str
    hard_ban_words: NonEmptyTexts
    old_script_ban_phrases: NonEmptyTexts
    comment_homophone_reference: NonEmptyTexts


class LeadMagnetItem(AssetModel):
    magnet_id: str
    title: str
    source_ref: str
    status: Literal["ready_to_package", "delivered"]
    has_deliverable_file: bool = False
    target_audience: str


class ServiceCTAItem(AssetModel):
    cta_id: str
    scenario: str
    service_scope: str
    sample_ending: str


class StyleAndRedlinesAsset(AssetModel):
    meta: DatedMeta
    four_plus_one_redlines: list[RedlineRule] = Field(min_length=5, max_length=5)
    xiaohongshu_compliance: XiaohongshuCompliance
    lead_magnet_catalog: list[LeadMagnetItem] = Field(min_length=6, max_length=6)
    service_cta_catalog: list[ServiceCTAItem] = Field(default_factory=list)
    ai_stage_direction_ban_phrases: list[str] = Field(default_factory=list)


class FactConflictRecord(AssetModel):
    field_name: str
    local_value: Any
    official_live_value: Any
    official_source_url: str | None
    retrieved_at: str | None
    resolution_rule: OfficialRule


class ResolvedFactResult(AssetModel):
    field_name: str
    effective_value: Any
    source_used: Literal["official_live", "official_live_confirmed", "local_static_unverified"]
    conflict_detected: bool
    local_needs_update: bool
    needs_live_verification: bool
    official_source_url: str | None
    conflict_record: FactConflictRecord | None


class OfficialResearchTargets(AssetModel):
    country_codes: list[str]
    policy_domains: list[str]
    university_domains: dict[str, list[str]]
    admissions_urls: dict[str, list[str]]
    live_search_categories: list[str]
    conflict_resolution_rule: OfficialRule


def _lookup_key(value: str) -> str:
    return value.strip().casefold()


def _normalize_fact(value: Any) -> Any:
    """忽略文本空白差异，保留金额单位、文字大小写及列表顺序。"""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):
        return {key: _normalize_fact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_fact(item) for item in value]
    return value


class KnowledgeBase(AssetModel):
    xiaolin: XiaoLinPatternsAsset
    facts: StudyAbroadFactsAsset
    persona_and_cases: PersonaAndCasesAsset
    style_and_redlines: StyleAndRedlinesAsset
    golden_benchmarks: GoldenBenchmarksAsset
    oral_style_bank: OralStyleBankAsset

    def get_all_oral_transition_phrases(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            phrase for slot in self.oral_style_bank.transition_slots for phrase in slot.phrases
        ))

    def get_country(self, country_code: str) -> CountryKnowledge | None:
        code = _lookup_key(country_code)
        return next((c for c in self.facts.countries if _lookup_key(c.country_code) == code), None)

    def list_country_codes(self) -> list[str]:
        return [country.country_code for country in self.facts.countries]

    def get_university(
        self, query: str, country_code: str | None = None,
    ) -> tuple[CountryKnowledge, UniversityProfile] | None:
        key = _lookup_key(query)
        for country in self.facts.countries:
            if country_code is not None and _lookup_key(country_code) != _lookup_key(country.country_code):
                continue
            for school in country.universities:
                names = (school.school_id, school.name_zh, school.name_en, *school.aliases)
                if any(_lookup_key(name) == key for name in names):
                    return country, school
        return None

    def get_official_research_targets(
        self, country_codes: list[str] | None = None, school_ids: list[str] | None = None,
    ) -> OfficialResearchTargets:
        """按账本顺序返回结果；单给院校时同时返回所属地区的政策来源。"""
        codes = None if country_codes is None else {_lookup_key(code) for code in country_codes}
        ids = None if school_ids is None else {_lookup_key(school) for school in school_ids}
        countries: list[str] = []
        domains: dict[str, None] = {}
        university_domains: dict[str, list[str]] = {}
        admissions_urls: dict[str, list[str]] = {}
        for country in self.facts.countries:
            if codes is not None and _lookup_key(country.country_code) not in codes:
                continue
            schools = [
                school for school in country.universities
                if ids is None or _lookup_key(school.school_id) in ids
            ]
            if codes is None and not schools:
                continue
            countries.append(country.country_code)
            domains.update(dict.fromkeys(source.domain for source in country.official_policy_sources))
            for school in schools:
                university_domains[school.school_id] = list(dict.fromkeys(school.official_domains))
                admissions_urls[school.school_id] = list(dict.fromkeys(school.admissions_urls))
        policy = self.facts.verification_policy
        return OfficialResearchTargets(
            country_codes=countries, policy_domains=list(domains),
            university_domains=university_domains, admissions_urls=admissions_urls,
            live_search_categories=list(dict.fromkeys(policy.live_search_categories)),
            conflict_resolution_rule=policy.conflict_resolution_rule,
        )

    def get_cases(
        self, country_code: str | None = None, case_type: str | None = None,
    ) -> list[RealStudentCase]:
        return [
            case for case in self.persona_and_cases.real_cases
            if (country_code is None or _lookup_key(case.country_code) == _lookup_key(country_code))
            and (case_type is None or _lookup_key(case.case_type) == _lookup_key(case_type))
        ]

    def get_contrarian_insights(self, country_code: str | None = None) -> list[ContrarianInsight]:
        if country_code is None:
            return list(self.facts.contrarian_insights)
        code = country_code.strip().upper()
        return [item for item in self.facts.contrarian_insights if code in item.country_codes]

    def resolve_fact_with_official_live(
        self, field_name: str, local_value: Any, live_official_value: Any | None,
        official_source_url: str | None = None, retrieved_at: str | None = None,
    ) -> ResolvedFactResult:
        if live_official_value is None:
            return ResolvedFactResult(
                field_name=field_name, effective_value=local_value, source_used="local_static_unverified",
                conflict_detected=False, local_needs_update=False, needs_live_verification=True,
                official_source_url=official_source_url, conflict_record=None,
            )
        conflict = _normalize_fact(local_value) != _normalize_fact(live_official_value)
        record = None
        if conflict:
            record = FactConflictRecord(
                field_name=field_name, local_value=local_value, official_live_value=live_official_value,
                official_source_url=official_source_url, retrieved_at=retrieved_at,
                resolution_rule=self.facts.verification_policy.conflict_resolution_rule,
            )
        return ResolvedFactResult(
            field_name=field_name, effective_value=live_official_value,
            source_used="official_live" if conflict else "official_live_confirmed",
            conflict_detected=conflict, local_needs_update=conflict, needs_live_verification=False,
            official_source_url=official_source_url, conflict_record=record,
        )


def load_knowledge_base(assets_dir: Path | None = None) -> KnowledgeBase:
    directory = DEFAULT_ASSETS_DIR if assets_dir is None else assets_dir

    def read_asset(filename: str, source_dir: Path = directory) -> Any:
        with (source_dir / filename).open(encoding="utf-8") as stream:
            return yaml.safe_load(stream)

    benchmark_name = "golden_benchmarks.yaml"
    benchmark_dir = directory if (directory / benchmark_name).exists() else DEFAULT_ASSETS_DIR
    oral_name = "oral_style_bank.yaml"
    oral_dir = directory if (directory / oral_name).exists() else DEFAULT_ASSETS_DIR
    return KnowledgeBase.model_validate({
        "xiaolin": read_asset("xiaolin_patterns.yaml"),
        "facts": read_asset("study_abroad_facts.yaml"),
        "persona_and_cases": read_asset("persona_and_cases.yaml"),
        "style_and_redlines": read_asset("style_and_redlines.yaml"),
        "golden_benchmarks": read_asset(benchmark_name, benchmark_dir),
        "oral_style_bank": read_asset(oral_name, oral_dir),
    })
