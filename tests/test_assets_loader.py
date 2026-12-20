import pytest
from pydantic import ValidationError

from app.assets_loader import (
    DEFAULT_ASSETS_DIR,
    KnowledgeBase,
    OfficialVerificationPolicy,
    PersonaAndCasesAsset,
    StudyAbroadFactsAsset,
    StyleAndRedlinesAsset,
    XiaoLinPatternsAsset,
    load_knowledge_base,
)


@pytest.fixture(scope="module")
def kb() -> KnowledgeBase:
    return load_knowledge_base(DEFAULT_ASSETS_DIR)


def test_load_all_four_assets_cleanly(kb: KnowledgeBase) -> None:
    assert isinstance(kb.xiaolin, XiaoLinPatternsAsset)
    assert isinstance(kb.facts, StudyAbroadFactsAsset)
    assert isinstance(kb.persona_and_cases, PersonaAndCasesAsset)
    assert isinstance(kb.style_and_redlines, StyleAndRedlinesAsset)
    assert kb.facts.meta.organization_hierarchy == "country -> university"


def test_xiaolin_patterns_completeness(kb: KnowledgeBase) -> None:
    patterns = kb.xiaolin
    assert patterns.meta.sole_writing_methodology is True
    assert len(patterns.hooks) == 7
    assert len(patterns.bridges) == 6
    assert {item.id for item in patterns.architectures} == {
        "evolution_blocks", "detective_flashback", "ideal_model_plus_friction",
        "onion_four_layers", "multi_entity_comparison",
    }
    assert len(patterns.rhythm_valves) == 7
    assert len(patterns.metaphor_pools) == 4
    assert "综上所述" in patterns.de_ai_oral_dictionary.connector_replacements


def test_country_to_university_hierarchy(kb: KnowledgeBase) -> None:
    assert kb.list_country_codes() == ["UK", "HK", "SG", "AU", "NZ", "US", "MO", "CA", "EU_CH_ASIA"]
    schools = [school for country in kb.facts.countries for school in country.universities]
    assert len(schools) == len({school.school_id for school in schools}) == 61
    assert all(school.official_domains and school.admissions_urls for school in schools)
    for school_id, code, names in [
        ("ucl", "UK", ["UCL", "伦敦大学学院", "university college london", "伦大学院"]),
        ("hku", "HK", ["hku", "港大", "The University of Hong Kong"]),
        ("ntu", "SG", ["NTU", "南洋理工", "Nanyang Technological University"]),
        ("unimelb", "AU", ["unimelb", "墨尔本大学", "the university of melbourne"]),
    ]:
        for name in names:
            hit = kb.get_university(name, code.lower())
            assert hit is not None
            assert (hit[0].country_code, hit[1].school_id) == (code, school_id)
    assert kb.get_university("港大", "UK") is None
    assert kb.get_country("unknown") is None


def test_official_verified_key_policies_present(kb: KnowledgeBase) -> None:
    policies = {
        p.policy_id: p for country in kb.facts.countries for p in country.national_policies
    }
    ukri = policies["ukri_budget"]
    assert ukri.verified_official and "四年合计386亿英镑" in ukri.summary
    assert "首年92亿英镑" in ukri.summary
    levy = policies["uk_levy"]
    assert levy.effective_date == "2028-08-01" and "£925/人/年" in levy.key_numbers
    md115 = policies["au_md115"]
    assert md115.verified_official and "NOSC" in md115.summary
    assert md115.key_numbers == ["<80%", "80-115%", ">115%"]
    nz = policies["nz_work_hours"]
    assert nz.effective_date == "2025-11-03" and "25小时/周" in nz.key_numbers
    hit = kb.get_university("港大")
    assert hit is not None
    assert any("BGLIS" in rule and "HK$468,000/年" in rule for rule in hit[1].special_rules)


def test_official_live_overrides_local_on_conflict(kb: KnowledgeBase) -> None:
    url = "https://www.hkubs.hku.hk"
    result = kb.resolve_fact_with_official_live("tuition", "400000", "468000", url, "2026-12-10")
    assert result.effective_value == "468000"
    assert result.source_used == "official_live" and result.official_source_url == url
    assert result.conflict_detected and result.local_needs_update
    assert not result.needs_live_verification
    assert result.conflict_record is not None
    assert result.conflict_record.model_dump() == {
        "field_name": "tuition", "local_value": "400000", "official_live_value": "468000",
        "official_source_url": url, "retrieved_at": "2026-12-10",
        "resolution_rule": "official_live_overrides_local",
    }


def test_official_live_confirmed_when_equal(kb: KnowledgeBase) -> None:
    live = "HK$ 468,000"
    result = kb.resolve_fact_with_official_live("tuition", "  HK$  468,000 ", live)
    assert result.effective_value == live and result.source_used == "official_live_confirmed"
    assert not result.conflict_detected and not result.local_needs_update
    assert not result.needs_live_verification and result.conflict_record is None


def test_fallback_to_local_marks_needs_live_verification(kb: KnowledgeBase) -> None:
    result = kb.resolve_fact_with_official_live("tuition", "468000", None)
    assert result.effective_value == "468000" and result.source_used == "local_static_unverified"
    assert result.needs_live_verification and result.conflict_record is None
    assert not result.conflict_detected and not result.local_needs_update


def test_get_official_research_targets_aggregates_domains(kb: KnowledgeBase) -> None:
    targets = kb.get_official_research_targets(["uk", "AU", "UK"], ["ucl", "unimelb", "UCL"])
    assert targets.country_codes == ["UK", "AU"]
    assert targets.policy_domains[:3] == ["gov.uk", "ucas.com", "ukri.org"]
    assert "homeaffairs.gov.au" in targets.policy_domains
    assert len(targets.policy_domains) == len(set(targets.policy_domains))
    assert targets.university_domains == {"ucl": ["ucl.ac.uk"], "unimelb": ["unimelb.edu.au"]}
    assert targets.admissions_urls == {
        "ucl": ["https://www.ucl.ac.uk/prospective-students"],
        "unimelb": ["https://study.unimelb.edu.au"],
    }
    assert targets.conflict_resolution_rule == "official_live_overrides_local"
    assert targets.live_search_categories == [
        "university_official_admissions", "government_immigration_and_education_policy",
        "study_abroad_breaking_news",
    ]
    assert kb.get_official_research_targets(school_ids=["hku"]).country_codes == ["HK"]
    assert len(kb.get_official_research_targets().university_domains) == 61


def test_persona_style_isolation_and_twelve_real_cases(kb: KnowledgeBase) -> None:
    asset = kb.persona_and_cases
    assert asset.meta.style_isolation_enforced and asset.persona.years_experience == 9
    public_profile = asset.persona.model_dump_json(exclude={"writing_isolation_rules", "stance_consistency"})
    assert all(term not in public_profile for term in ["Bonjour", "笨猪", "218", "iPad", "关注李博士"])
    assert [case.case_id for case in asset.real_cases] == [f"CASE-{i:02}" for i in range(1, 13)]
    assert all(case.verified_real for case in asset.real_cases)
    assert len(asset.real_audience_pain_quotes) == 6
    assert asset.real_audience_pain_quotes[1].raw_quotes == ["本科临床医学出国有什么途径？"]
    assert [case.case_id for case in kb.get_cases("hk")] == ["CASE-07", "CASE-10"]
    assert [case.case_id for case in kb.get_cases("UK", "选校定位模型")] == ["CASE-12"]


def test_redlines_compliance_and_contrarian_insights(kb: KnowledgeBase) -> None:
    style = kb.style_and_redlines
    rules = {rule.id: rule for rule in style.four_plus_one_redlines}
    assert set(rules) == {
        "hook_strength", "conclusion_early", "emotion_and_metaphor",
        "anti_ai_and_conciseness", "fact_grounding_and_compliance",
    }
    assert all(r.severity == "VETO" for r in rules.values())
    assert "official_live_overrides_local" in rules["fact_grounding_and_compliance"].pass_criteria
    assert {"加我微信", "全包", "免中介费送iPad"} <= set(style.xiaohongshu_compliance.hard_ban_words)
    assert [item.magnet_id for item in style.lead_magnet_catalog] == [
        f"MAGNET-{i:02}" for i in range(1, 7)
    ]
    assert all(item.status == "ready_to_package" for item in style.lead_magnet_catalog)
    assert len(kb.get_contrarian_insights()) == 22
    assert {item.insight_id for item in kb.get_contrarian_insights("sg")} == {"08", "16"}


@pytest.mark.parametrize("override", [
    {"require_live_official_fetch": False},
    {"require_live_official_fetch": 1},
    {"conflict_resolution_rule": "local_overrides_official"},
])
def test_invalid_verification_policy_rejected(kb: KnowledgeBase, override: dict[str, object]) -> None:
    policy = kb.facts.verification_policy.model_dump()
    with pytest.raises(ValidationError):
        OfficialVerificationPolicy.model_validate(policy | override)


def test_oral_style_bank_loaded_with_six_slots_and_required_phrases() -> None:
    kb = load_knowledge_base()
    bank = kb.oral_style_bank
    assert len(bank.transition_slots) == 6
    assert len(bank.xiaolin_cadence_moves) == 5
    assert len(bank.written_to_oral_pairs) >= 6
    assert {"讲实在的", "很多同学不知道", "这里要划重点"} <= set(kb.get_all_oral_transition_phrases())
