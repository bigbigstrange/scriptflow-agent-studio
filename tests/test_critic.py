import pytest

from app.assets_loader import load_knowledge_base
from app.pipeline.critic import evaluate_script
from app.pipeline.critic_models import ScriptDraftInput, SemanticJudgment


@pytest.fixture(scope="module")
def kb():
    return load_knowledge_base()


@pytest.fixture
def draft(kb):
    return ScriptDraftInput(
        title="英国官宣925镑留学生税",
        body="英国2028年收925镑留学生税，苏格兰反而赢麻了？说白了，这笔税只打英格兰。"
             "你以为全英国都涨价？曼大一年多掏1300万镑。好比连锁餐厅只给部分门店加收服务费。"
             "别急，这事儿还有反转！26Fall抢窗口或看爱丁堡，机会反而更大！",
        referenced_case_ids=[kb.persona_and_cases.real_cases[0].case_id],
        referenced_magnet_ids=[kb.style_and_redlines.lead_magnet_catalog[0].magnet_id],
    )


def veto_codes(report):
    return {v.code for v in report.violations if v.severity == "VETO"}


def test_high_quality_xiaolin_script_passes_all_five_redlines(kb, draft):
    report = evaluate_script(draft, kb)
    assert report.passed and report.overall_score == 100
    assert report.veto_count == report.warning_count == 0
    assert [card.redline_id for card in report.scorecards] == [
        rule.id for rule in kb.style_and_redlines.four_plus_one_redlines
    ]
    assert len(report.scorecards) == 5
    assert all(card.passed and card.score == 100 for card in report.scorecards)
    assert report.metrics.sentence_count == 7
    assert report.metrics.opening_25_chars == draft.body[:25]
    assert len(report.metrics.first_3_sentences) == 3


def test_weak_greeting_opening_triggers_hook_veto(kb, draft):
    draft.body = "HeLLo，" + draft.body
    report = evaluate_script(draft, kb)
    assert veto_codes(report) == {"WEAK_OPENING_GREETING"}
    assert not report.passed and report.overall_score == 93


def test_flat_opening_without_contrast_or_number_triggers_advisory_warning(kb, draft):
    draft.body = "今天一起看看英国学校的情况。" * 3 + draft.body
    report = evaluate_script(draft, kb)
    assert report.passed
    assert "OPENING_NO_CONTRAST_OR_NUMBER" in {v.code for v in report.violations if v.severity == "WARNING"}


def test_conclusion_missing_in_first_3_sentences_triggers_advisory_warning(kb, draft):
    draft.body = "英国有4所学校。学校规模不同。校园也很漂亮。" + draft.body
    assert "CONCLUSION_MISSING_IN_FIRST_3_SENTENCES" in {
        v.code for v in evaluate_script(draft, kb).violations if v.severity == "WARNING"
    }
    draft.body = "为什么看这4所学校？"
    assert "CONCLUSION_MISSING_IN_FIRST_3_SENTENCES" in {
        v.code for v in evaluate_script(draft, kb).violations if v.severity == "WARNING"
    }
    draft.body = "英国有4所学校?校园也很漂亮。\n" + draft.body
    assert "CONCLUSION_MISSING_IN_FIRST_3_SENTENCES" not in {
        v.code for v in evaluate_script(draft, kb).violations
    }


def test_missing_metaphor_and_flat_emotion_triggers_advisory_warning(kb, draft):
    draft.body = "这3所学校怎么选？每所学校都有图书馆。"
    report = evaluate_script(draft, kb)
    # 新版：正则关键词情绪转折不足降级为 WARNING 参考，不阻塞通过。
    assert report.passed
    assert "INSUFFICIENT_EMOTIONAL_TURNS" in {v.code for v in report.violations if v.severity == "WARNING"}
    card = next(c for c in report.scorecards if c.redline_id == "emotion_and_metaphor")
    assert card.score == 90 and card.passed


def test_stage_direction_undelivered_magnet_and_long_script_checks(kb, draft):
    stage_draft = draft.model_copy(update={"body": draft.body + "先把案发现场摆出来。案子破到这儿。"})
    stage_report = evaluate_script(stage_draft, kb)
    assert "AI_STAGE_DIRECTION_HIT" in veto_codes(stage_report)

    magnet_draft = draft.model_copy(update={"body": draft.body + "我把英国QS100高校底线总表整理好了，评论区领。"})
    magnet_report = evaluate_script(magnet_draft, kb)
    assert "UNAVAILABLE_LEAD_MAGNET_PROMISE" in veto_codes(magnet_report)

    long_draft = draft.model_copy(update={"body": draft.body + ("英国选校要看专业录取率。" * 95)})
    long_report = evaluate_script(long_draft, kb)
    assert long_report.passed
    assert "SCRIPT_TOO_LONG_WARNING" in {v.code for v in long_report.violations if v.severity == "WARNING"}


def test_ai_written_connectors_trigger_veto_with_oral_suggestions(kb, draft):
    draft.body += "综上所述，值得注意的是学费。"
    report = evaluate_script(draft, kb)
    assert veto_codes(report) == {"AI_WRITTEN_CONNECTOR_HIT"}
    violation, = report.violations
    for term in ("综上所述", "值得注意的是"):
        assert term in report.metrics.ai_banned_hits
        choices = kb.xiaolin.de_ai_oral_dictionary.connector_replacements[term]
        assert any(choice in violation.fix_suggestion for choice in choices)
    assert report.rewrite_instructions == [violation.fix_suggestion]


@pytest.mark.parametrize("phrase", ["Bonjour", "笨猪", "关注李博士获得更多留学干货"])
def test_old_script_ban_phrases_trigger_veto(kb, draft, phrase):
    draft.title += phrase.swapcase()
    report = evaluate_script(draft, kb)
    assert veto_codes(report) == {"OLD_SCRIPT_PHRASE_HIT"}
    assert phrase in report.metrics.old_script_hits


def test_long_sentence_ratio_high_is_advisory_warning_not_veto(kb, draft):
    rules = {r.id: r for r in kb.style_and_redlines.four_plus_one_redlines}
    limit = rules["anti_ai_and_conciseness"].numeric_thresholds["recommended_max_sentence_characters"]
    long_sentence = "学" * (limit + 1) + "。"
    original = draft.body
    draft.body = original + long_sentence * 4
    high = evaluate_script(draft, kb)
    assert high.metrics.long_sentence_count == 4 and high.metrics.long_sentence_ratio == 4 / 11
    assert high.passed and veto_codes(high) == set()
    assert high.violations[0].code == "LONG_SENTENCE_WARNING"
    draft.body = original + long_sentence * 2
    warning = evaluate_script(draft, kb)
    assert warning.passed and warning.warning_count == 1
    assert warning.violations[0].code == "LONG_SENTENCE_WARNING"


def test_xhs_hard_ban_words_and_comment_homophones_trigger_veto(kb, draft):
    draft.title += "加 我 微 信、全包"
    draft.body += "申请费 40w。厚台丝我。"
    report = evaluate_script(draft, kb)
    assert veto_codes(report) == {"XHS_HARD_BAN_WORD_HIT", "COMMENT_HOMOPHONE_IN_BODY"}
    assert {"加我微信", "全包", "申请费40W"} <= set(report.metrics.xhs_hard_ban_hits)


def test_official_live_overrides_local_vetoes_stale_value_and_passes_live_value(kb, draft):
    result = kb.resolve_fact_with_official_live("申请费", "80 英镑", "95 英镑")
    assert result.conflict_detected
    draft.resolved_facts = [result]
    draft.title = "申请费80英镑"
    stale = evaluate_script(draft, kb)
    assert not stale.passed
    assert veto_codes(stale) == {"STALE_LOCAL_FACT_USED_DESPITE_OFFICIAL_CONFLICT"}
    assert "95 英镑" in stale.rewrite_instructions[0]
    draft.title = "申请费95英镑"
    live = evaluate_script(draft, kb)
    assert live.passed and live.veto_count == live.warning_count == 0


def test_unverified_local_fact_produces_warning_without_veto(kb, draft):
    draft.resolved_facts = [kb.resolve_fact_with_official_live("留学生税", "925镑", None)]
    report = evaluate_script(draft, kb)
    assert report.passed and report.veto_count == 0 and report.warning_count == 1
    assert report.violations[0].code == "UNVERIFIED_LOCAL_FACT_WARNING"
    assert report.violations[0].severity == "WARNING"
    assert report.overall_score == 98


def test_unverified_case_id_and_magnet_id_trigger_veto(kb, draft):
    draft.referenced_case_ids.append("不存在的案例")
    draft.referenced_magnet_ids.append("不存在的资料")
    report = evaluate_script(draft, kb)
    assert veto_codes(report) == {"UNVERIFIED_CASE_ID", "UNVERIFIED_MAGNET_ID"}


@pytest.mark.parametrize("text", ["推荐商业预科。", "免费申请送iPaD。", "218份Offer。"])
def test_stance_contradiction_foundation_and_free_ipad_triggers_veto(kb, draft, text):
    draft.title = "不建议读商业预科。"
    assert evaluate_script(draft, kb).passed
    draft.body += text
    assert "STANCE_CONTRADICTION" in veto_codes(evaluate_script(draft, kb))


def test_semantic_judgment_override_integrates_cleanly(kb, draft):
    judgment = SemanticJudgment(
        hook_score=59, conclusion_within_first_3_sentences=False,
        metaphor_count=0, emotional_turn_count=0,
    )
    assert veto_codes(evaluate_script(draft, kb, judgment)) == {
        "SEMANTIC_HOOK_WEAK", "CONCLUSION_TOO_LATE",
        "INSUFFICIENT_EMOTIONAL_TURNS",
    }
    draft.body = "这3所学校怎么选？每所学校都有图书馆。"
    judgment = SemanticJudgment(
        hook_score=60, conclusion_within_first_3_sentences=True,
        metaphor_count=1, emotional_turn_count=2,
    )
    assert evaluate_script(draft, kb, judgment).passed
    draft.body = "大家好。" + draft.body
    assert veto_codes(evaluate_script(draft, kb, judgment)) == {"WEAK_OPENING_GREETING"}


@pytest.mark.parametrize("phrase", ["量化筛选", "定量分析背景", "后劲不足", "硬核高分", "直接硬撞"])
def test_written_jargon_is_advisory(kb, draft, phrase):
    draft.body += phrase
    report = evaluate_script(draft, kb)
    assert report.passed
    assert "WRITTEN_JARGON_WARNING" in {v.code for v in report.violations if v.severity == "WARNING"}


def test_short_draft_and_oral_transitions_are_advisory(kb, draft):
    draft.body = "英国申请先看核心课成绩。" * 47
    report = evaluate_script(draft, kb)
    assert report.passed
    expected = {"BODY_TOO_SHORT_WARNING", "ORAL_TRANSITION_TOO_FEW_WARNING"}
    warnings = {v.code for v in report.violations if v.severity == "WARNING"}
    assert expected <= warnings
    assert "ORAL_TRANSITION_REPEATED_WARNING" not in warnings

    draft.body += "讲实在的，这门课很关键。讲实在的，先修课不能漏。"
    report = evaluate_script(draft, kb)
    assert report.passed
    assert expected | {"ORAL_TRANSITION_REPEATED_WARNING"} <= {
        v.code for v in report.violations if v.severity == "WARNING"
    }
