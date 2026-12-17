"""阶段一口播流水线的离线契约与闭环测试。"""

import pytest

from app.assets_loader import load_knowledge_base
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.models import LiveOfficialEvidence, TopicRequest
from app.pipeline.providers import DeterministicMockScriptProvider, build_polish_prompt, build_writer_system_prompt
from app.pipeline.researcher import LiveOfficialResearcher, MockLiveSearchBackend


@pytest.fixture(scope="module")
def kb():
    return load_knowledge_base()


@pytest.fixture
def topic():
    return TopicRequest(topic="港大BGLIS学费值不值")


@pytest.fixture
def admission():
    return LiveOfficialEvidence(
        title="BGLIS tuition", url="https://www.hkubs.hku.hk", domain="hku.hk",
        category="university_official_admissions", snippet="本期学费468000",
        retrieved_at="2026-12-10", extracted_facts={"tuition": "468000"},
    )


def engine(kb, evidence=(), flaws=(), max_rounds=3):
    return ScriptPipelineEngine(
        kb=kb, researcher=LiveOfficialResearcher(kb, MockLiveSearchBackend(list(evidence))),
        provider=DeterministicMockScriptProvider(list(flaws)), max_polish_rounds=max_rounds,
    )


@pytest.mark.parametrize(("text", "countries", "schools"), [
    ("英国UCL", ["UK"], ["ucl"]),
    ("港大+南洋理工", ["HK", "SG"], ["hku", "ntu"]),
    ("澳洲墨尔本大学", ["AU"], ["unimelb"]),
    ("nuclear physics", [], []),
])
def test_auto_detect_countries_and_schools_from_topic(kb, text, countries, schools):
    researcher = LiveOfficialResearcher(kb)
    assert researcher.detect_countries_and_schools(TopicRequest(topic=text)) == (countries, schools)
    explicit = TopicRequest(topic="英国ucl", target_countries=["HK"], target_schools=["港大", "HKU"])
    assert researcher.detect_countries_and_schools(explicit) == (["HK", "UK"], ["hku", "ucl"])


def test_researcher_queries_all_three_live_categories_with_official_domains(kb, topic):
    backend = MockLiveSearchBackend()
    bundle = LiveOfficialResearcher(kb, backend).research(topic)
    admissions, policy, news = backend.recorded_calls
    assert admissions["category"] == "university_official_admissions"
    assert admissions["allowed_domains"] == ["hku.hk"]
    assert policy["category"] == "government_immigration_and_education_policy"
    assert set(policy["allowed_domains"]) == {"edb.gov.hk", "ugc.edu.hk", "immd.gov.hk"}
    assert news["category"] == "study_abroad_breaking_news" and news["allowed_domains"] is None
    assert bundle.live_search_succeeded


def test_researcher_enforces_official_live_overrides_local_conflict(kb, topic, admission):
    policy = admission.model_copy(update={
        "category": "government_immigration_and_education_policy",
        "url": "https://edb.gov.hk", "domain": "edb.gov.hk",
        "extracted_facts": {"tuition": "470000", "year": "2027"},
    })
    news = admission.model_copy(update={"category": "study_abroad_breaking_news",
                                       "extracted_facts": {"tuition": "420000"}})
    researcher = LiveOfficialResearcher(kb, MockLiveSearchBackend([news, admission, policy]))
    bundle = researcher.research(topic, {"tuition": "400000"})
    conflict, = bundle.conflicts_found
    assert (conflict.local_value, conflict.official_live_value) == ("400000", "470000")
    assert conflict.resolution_rule == "official_live_overrides_local"
    assert (conflict.official_source_url, conflict.retrieved_at) == (policy.url, policy.retrieved_at)
    facts = {f.field_name: f for f in bundle.resolved_facts}
    assert facts["tuition"].conflict_record == conflict
    assert facts["tuition"].effective_value == "470000"
    assert facts["year"].source_used == "official_live_confirmed"


def test_researcher_graceful_fallback_when_live_search_fails(kb, topic):
    backend = MockLiveSearchBackend(raise_error=ConnectionError("offline"))
    bundle = LiveOfficialResearcher(kb, backend).research(topic)
    assert not bundle.live_search_succeeded and not bundle.live_evidences
    assert len(backend.recorded_calls) == len(bundle.research_notes) == 3
    assert all("offline" in note for note in bundle.research_notes)
    assert bundle.resolved_facts and all(f.needs_live_verification for f in bundle.resolved_facts)


def test_two_phase_human_hook_selection_gate(kb, topic):
    pipeline = engine(kb)
    research, router = pipeline.prepare_hooks(topic)
    assert [h.option_id for h in router.hook_options] == ["A", "B", "C"]
    selected = router.hook_options[1]
    result = pipeline.generate_from_hook(topic, research, router, "B")
    assert result.outline.selected_hook == selected
    assert result.final_draft.body.splitlines()[:3] == [
        selected.opening_3s_text, selected.bridge_sentence, selected.core_conclusion_sentence,
    ]
    with pytest.raises(ValueError):
        pipeline.generate_from_hook(topic, research, router, "D")


def test_end_to_end_pipeline_passes_all_five_critic_redlines(kb, topic, admission):
    # Model a complete verification of the local baseline to exercise a warning-free run.
    confirmed = {p.policy_id: p.summary for p in kb.get_country("HK").national_policies}
    policy = admission.model_copy(update={
        "category": "government_immigration_and_education_policy",
        "domain": "edb.gov.hk", "url": "https://edb.gov.hk", "extracted_facts": confirmed,
    })
    result = engine(kb, [admission, policy]).run(topic)
    report = result.critic_report
    assert result.selected_hook_option_id == "A" and result.revision_rounds == 0
    assert len(report.scorecards) == 5 and all(c.passed for c in report.scorecards)
    assert report.passed and report.veto_count == 0 and report.overall_score == 100
    assert report.metrics.max_sentence_chars <= 24
    assert result.final_draft.resolved_facts == result.research.resolved_facts
    assert "468000" in result.final_draft.body
    assert set(result.final_draft.referenced_case_ids) <= set(result.research.matched_case_ids)
    assert result.final_draft.referenced_magnet_ids == ["MAGNET-04"]


def test_critic_polisher_loop_auto_repairs_ai_connector_and_old_phrase(kb, topic):
    result = engine(kb, flaws=["ai_connector", "old_script_phrase"]).run(topic)
    first, last = result.revision_history
    assert {"AI_WRITTEN_CONNECTOR_HIT", "OLD_SCRIPT_PHRASE_HIT"} <= {
        v.code for v in first.violations if v.severity == "VETO"
    }
    assert not first.passed and last.passed and result.revision_rounds == 1
    assert "综上所述" not in result.final_draft.body and "Bonjour" not in result.final_draft.body


def test_critic_polisher_loop_auto_repairs_stale_local_fact_conflict(kb, topic, admission):
    result = engine(kb, [admission], ["stale_local_fact"]).run(
        topic, hook_selector=lambda router: "C", local_fact_overrides={"tuition": "400000"},
    )
    first, last = result.revision_history
    assert "STALE_LOCAL_FACT_USED_DESPITE_OFFICIAL_CONFLICT" in {v.code for v in first.violations}
    assert result.revision_rounds == 1 and not first.passed and last.passed
    assert "400000" not in result.final_draft.body and "468000" in result.final_draft.body
    assert result.final_draft.resolved_facts == result.research.resolved_facts
    assert result.selected_hook_option_id == "C"


def test_critic_polisher_loop_auto_repairs_xhs_ban_word(kb, topic):
    result = engine(kb, flaws=["xhs_ban_word"]).run(topic)
    first, last = result.revision_history
    assert "XHS_HARD_BAN_WORD_HIT" in {v.code for v in first.violations}
    assert not first.passed and last.passed and result.revision_rounds == 1
    assert "加我微信" not in result.final_draft.body


@pytest.mark.parametrize("cap", [0, 2])
def test_max_polish_rounds_cap_prevents_infinite_loop(kb, topic, cap):
    result = engine(kb, flaws=["persistent_flaw"], max_rounds=cap).run(topic)
    assert result.revision_rounds == cap and len(result.revision_history) == cap + 1
    assert all(not r.passed for r in result.revision_history)
    assert not result.critic_report.passed and "综上所述。" in result.final_draft.body


def test_preferred_architecture_override_and_lead_magnet_toggle(kb):
    request = TopicRequest(topic="英国UCL", preferred_architecture="detective_flashback", include_lead_magnet=False)
    result = engine(kb).run(request)
    assert result.router.architecture_id == result.outline.architecture_id == request.preferred_architecture
    arch = next(a for a in kb.xiaolin.architectures if a.id == request.preferred_architecture)
    assert [s.stage_name for s in result.outline.sections] == arch.stages
    assert result.router.recommended_magnet_id is result.research.recommended_magnet_id is None
    assert not result.final_draft.referenced_magnet_ids


def test_writer_and_polish_prompt_builders_enforce_rules(kb, topic, admission):
    pipeline = engine(kb, [admission], ["ai_connector", "stale_local_fact"], max_rounds=0)
    result = pipeline.run(topic, local_fact_overrides={"tuition": "400000"})
    system = build_writer_system_prompt(kb, result.research)
    for term in ("小Lin说", "5架构", "呼吸阀", "去AI词表", "official_live_overrides_local",
                 "468000", "400000", "浙大保送", "NTU全奖硕", "Vandy全奖博", "9年经验",
                 "Bonjour", "笨猪", "免费送iPad", "推荐商业预科", "4+1", "小红书违禁词"):
        assert term in system
    polish = build_polish_prompt(result.final_draft, result.critic_report, result.research)
    for violation in result.critic_report.violations:
        assert violation.evidence in polish and violation.severity in polish and violation.code in polish
    assert all(instruction in polish for instruction in result.critic_report.rewrite_instructions)
    assert "468000" in polish and admission.url in polish


def test_writer_prompt_includes_rhythm_valves_and_rotates_oral_style_bank(kb, topic):
    import json

    from app.pipeline.providers import _compact_xiaolin_context, _select_oral_style_block

    architecture_id = kb.xiaolin.architectures[0].id
    context = json.loads(_compact_xiaolin_context(kb, architecture_id))
    assert context["rhythm_valves"] == [
        {"name": valve.name, "mechanism": valve.mechanism} for valve in kb.xiaolin.rhythm_valves[:4]
    ]

    researcher = LiveOfficialResearcher(kb, MockLiveSearchBackend())
    candidates = []
    for request in (topic, TopicRequest(topic="英国申请先修课怎么选")):
        research = researcher.research(request)
        block = _select_oral_style_block(kb, research.topic)
        assert block in build_writer_system_prompt(kb, research, architecture_id)
        sample = json.loads(block.split("\n", 1)[1])
        assert len(sample["written_to_oral_pairs"]) == 4
        assert all(pair["before"] and pair["after"] for pair in sample["written_to_oral_pairs"])
        assert len(sample["xiaolin_cadence_moves"]) == 3
        slots = sample["transition_slots"]
        assert len(slots) == 6
        assert all(len(set(slot["phrases"])) == 2 for slot in slots)
        candidates.append(slots)
    assert candidates[0] != candidates[1]
