"""依据阶段一知识资产检查文稿的五条出厂红线。"""

import re
from collections.abc import Iterable
from typing import Literal

from app.assets_loader import KnowledgeBase, RedlineRule, load_knowledge_base
from app.pipeline.critic_models import (
    CriticReport, RedlineScorecard, RedlineViolation, ScriptDraftInput,
    ScriptMetrics, SemanticJudgment,
)
from app.pipeline.writing_rules import check_python_writing_rules
from app.style_packs import StylePack

__all__ = ["ScriptCritic", "evaluate_script"]

_ROLE_TAG_RE = re.compile(r"\[(?:学生|家长|顾问|顾问旁白|客户|面试官|HR|角色[A-Z0-9一二三]?)\]")

_ENDS = "。！？!?；;\n"
_SENTENCES = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]*")
_GREETING = re.compile(r"^(大家好|欢迎来到|今天我们来聊|今天给大家分享|哈喽|hello(?![a-z])|hi(?![a-z])|同学们好)", re.I)
_HOOK = re.compile(
    r"[\d%％¥￥$£€？！!?]|元|镑|美元|欧元|港币|人民币|以为|居然|竟然|其实|别|坑|智商税|"
    r"暴涨|暴跌|差|翻倍|劝退|缩水|亏|贵|难|为什么|到底|真相|反常识|vs|不是|而是|却", re.I,
)
_CONCLUSION = re.compile(
    r"说白了|一句话|核心|本质|真相|结论|其实|原因|关键|不是|而是|直接|拆解|算|账|红线|门槛|"
    r"窗口|利好|受益|避坑|坑|为什么|怎么|逻辑|规则|差距|翻倍|缩水|涨|跌|[？?]"
)
_METAPHORS = (
    "就像 好比 相当于 打个比方 比作 看成 奶茶店 餐厅 老王 班主任 挑女婿 斗地主 入场券 "
    "筛子 过山车 现金奶牛 提款机 压舱石 跳板 剪刀差 起跑线 防火墙 指南针"
).split()
_REVERSALS = "但是 可 没想到 结果 反转 其实 恰恰相反 别急 先别 你以为 实际上 泼冷水 谁能想到 好景不长".split()
_EMOTIONS = (
    "焦虑 慌 扎心 惨 坑 劝退 拒 危机 缩水 赤字 淘汰 暴跌 贵".split(),
    _REVERSALS,
    "说白了 破案 明白 原来 看懂 核心 逻辑 算一笔账 划重点".split(),
    "机会 窗口 破局 避开 稳 解法 路线 建议 利好 受益 提前".split(),
)
_EXTRA_CONNECTORS = "综上所述 值得注意的是 不仅如此 此外 总而言之 赋能 格局".split()
_FOUNDATION = re.compile(r"(推荐|建议|首选|适合去|可以直接读).{0,8}预科")
_NEGATED = re.compile(r"别|不要|不建议|避免|警惕|智商税|坑|反对|除了")
_PROMOTION = re.compile(r"免费申请.{0,8}ipad|送.{0,6}ipad|218份offer", re.I)
_MAGNET_PROMISE = re.compile(
    r"(?:(?:整理好了|汇总好了|准备好了|免费领|评论区领|评论区回复.{0,12}发).{0,24}(?:总表|对比表|对照表|打分表|清单|资料包|攻略表|模板))"
    r"|(?:(?:把|一份).{0,24}(?:总表|对比表|对照表|打分表|清单|资料包|攻略表|模板).{0,8}(?:整理好了|汇总好了|准备好了|发给你|送给你))"
)
_PURE_ORGANIC_CTA_LEAK = re.compile(
    r"(?:私信(?:发我|问我|告诉我|找我|聊|评估|咨询|领)|"
    r"(?:发我|私信我).{0,12}(?:背景|均分|预算|专业|成绩|院校|情况)|"
    r"评论区(?:留一下|留言|报一下|发一下|扣|问我|聊聊)|"
    r"帮你(?:做一次|做个)?(?:背景评估|定校诊断|文书把关|划掉坑|排掉风险|把把关|算清楚))"
)


def _compact(text: str) -> str:
    return "".join(text.split())


def _sentences(text: str) -> list[str]:
    # 保留句末标点，让位于前三句末尾的问号也能作为结论信号。
    return [s.strip() for s in _SENTENCES.findall(text) if s.rstrip(_ENDS).strip()]


def _hits(text: str, terms: Iterable[str], *, compact: bool = False) -> list[str]:
    def normalize(value: str) -> str:
        return (_compact(value) if compact else value).casefold()

    normalized = normalize(text)
    return [term for term in dict.fromkeys(terms) if normalize(term) in normalized]


class _Check:
    def __init__(self, rule: RedlineRule):
        self.rule = rule
        self.violations: list[RedlineViolation] = []

    def add(self, code: str, message: str, evidence: str, fix: str,
            severity: Literal["WARNING"] | None = None) -> None:
        self.violations.append(RedlineViolation(
            redline_id=self.rule.id, severity=severity or self.rule.severity, code=code,
            message=message, evidence=evidence, fix_suggestion=fix,
        ))

    def scorecard(self) -> RedlineScorecard:
        vetoes = sum(v.severity == "VETO" for v in self.violations)
        warnings = len(self.violations) - vetoes
        return RedlineScorecard(
            redline_id=self.rule.id, name=self.rule.name, passed=vetoes == 0,
            score=max(0, 100 - 35 * vetoes - 10 * warnings), violations=self.violations,
        )


def _check_hook(check: _Check, body: str, opening: str, judgment: SemanticJudgment | None) -> None:
    if greeting := _GREETING.match(body.lstrip()):
        check.add("WEAK_OPENING_GREETING", "口播以寒暄开场。", greeting.group(),
                  "删去开场寒暄，首句直接点出听众面临的问题。")
    if not _HOOK.search(opening):
        check.add("OPENING_NO_CONTRAST_OR_NUMBER", "开头钩子信号偏弱（参考提示）。", opening,
                  "可考虑把具体数字、疑问或反差放到前 25 字。", "WARNING")
    if judgment and judgment.hook_score < 60:
        check.add("SEMANTIC_HOOK_WEAK", "语义评判的开头得分低于 60。", str(judgment.hook_score),
                  "重写首句，让听众立刻听出问题与自己的关系。")


def _check_conclusion(check: _Check, first: list[str], count: int, judgment: SemanticJudgment | None) -> None:
    evidence = " ".join(first)
    if judgment and not judgment.conclusion_within_first_3_sentences:
        check.add("CONCLUSION_TOO_LATE", "语义评判发现结论出现过晚。", evidence,
                  "将核心判断移至前三句。")
    if count < 2 or not _CONCLUSION.search(evidence):
        check.add("CONCLUSION_MISSING_IN_FIRST_3_SENTENCES", "前三句核心判断信号偏弱（参考提示）。", evidence,
                  "可考虑在开篇前三句交代核心判断。", "WARNING")


def _check_emotion(check: _Check, sentences: list[str], metrics: ScriptMetrics,
                   judgment: SemanticJudgment | None) -> None:
    if judgment:
        metaphors = judgment.metaphor_count
        turns = judgment.emotional_turn_count
    else:
        metaphors = len(metrics.metaphor_markers_found)
        markers = set(metrics.emotional_turn_markers_found)
        buckets = sum(bool(markers.intersection(bucket)) for bucket in _EMOTIONS)
        reversal_sentences = sum(any(word in s for word in _REVERSALS) for s in sentences)
        turns = max(buckets - 1, reversal_sentences)
    limits = check.rule.numeric_thresholds
    min_metaphors = limits.get("min_core_metaphors", 0)
    min_turns = limits.get("min_emotional_turns", 2)
    if min_metaphors > 0 and metaphors < min_metaphors:
        check.add("NO_EVERYDAY_METAPHOR", "生活化比喻偏少（非阻塞提示）。", str(metaphors),
                  "如概念较抽象，可自然补 1 个贴近生活的例子；若案例本身已够直观则无需硬凑。", "WARNING")
    if turns < min_turns:
        check.add("INSUFFICIENT_EMOTIONAL_TURNS", "情绪转折词偏少（参考提示）。", str(turns),
                  f"可按语境安排至少 {min_turns} 次观点反差或情绪转折。",
                  None if judgment else "WARNING")


def _check_style(check: _Check, draft: ScriptDraftInput, metrics: ScriptMetrics,
                 replacements: dict[str, list[str]], stage_ban_phrases: list[str],
                 oral_transition_slots: list[tuple[str, list[str]]] | None = None,
                 rule_bundle=None, style_pack: StylePack | None = None,
                 domain_mode: str = "study_abroad",
                 extra_forbidden_terms: list[str] | None = None) -> None:
    text = draft.body
    combined = f"{draft.title}\n{draft.body}"
    if style_pack is not None and style_pack.manifest.forbidden_identity_terms:
        identity_hits = _hits(combined, style_pack.manifest.forbidden_identity_terms)
        if identity_hits:
            check.add(
                "STYLE_PACK_IDENTITY_LEAK",
                f"命中对标风格包「{style_pack.display_name}」的原博主防串台禁词。",
                "、".join(identity_hits),
                "立刻删去原博主姓名、自称或专属梗，100% 使用当前 IP 与业务表达。",
            )
    if extra_forbidden_terms:
        custom_hits = _hits(combined, extra_forbidden_terms)
        if custom_hits:
            check.add(
                "IP_FORBIDDEN_TERM_HIT",
                "命中当前 IP 设定的个人避讳词。",
                "、".join(custom_hits),
                "删去或替换掉当前 IP 设定的避讳词。",
            )
    if style_pack is not None:
        if style_pack.manifest.format_type == "solo_teleprompter":
            role_tags = _ROLE_TAG_RE.findall(text)
            if role_tags:
                check.add(
                    "MULTI_ROLE_TAG_IN_SOLO_SCRIPT",
                    "当前风格包为纯单人口播提词器形态，但正文中残留了多人角色标签。",
                    "、".join(dict.fromkeys(role_tags)),
                    "去掉角色标签，改为单人第一人称口播自然转述。",
                    "WARNING",
                )
        elif style_pack.manifest.format_type == "multi_role_script":
            if not _ROLE_TAG_RE.search(text):
                check.add(
                    "MISSING_ROLE_TAGS_IN_MULTI_ROLE_SCRIPT",
                    "当前风格包为多角色台本形态，但正文中缺少角色标签。",
                    "未检出角色标签",
                    "按台本规范补充 [学生]/[顾问] 等角色标签换行排版。",
                    "WARNING",
                )
    if metrics.ai_banned_hits:
        suggestions = [choice for key, choices in replacements.items()
                       if any(hit in key.split("/") for hit in metrics.ai_banned_hits)
                       for choice in choices]
        if not suggestions:
            suggestions = [choices[0] for choices in replacements.values() if choices]
        fix = "删去书面连接词。"
        if suggestions:
            fix += "可按语境改用" + "、".join(dict.fromkeys(suggestions)) + "。"
        check.add("AI_WRITTEN_CONNECTOR_HIT", "命中书面 AI 禁词。",
                  "、".join(metrics.ai_banned_hits), fix)
    stage_hits = _hits(text, stage_ban_phrases, compact=True)
    if stage_hits:
        check.add("AI_STAGE_DIRECTION_HIT", "命中 AI 报幕词或框架术语。",
                  "、".join(stage_hits), "删去报幕词与书面框架术语，直接用日常口语讲事实和案例。")
    if domain_mode == "study_abroad" and metrics.old_script_hits:
        check.add("OLD_SCRIPT_PHRASE_HIT", "命中旧稿隔离话术。", "、".join(metrics.old_script_hits),
                  "删去旧稿称呼或关注引导，用本篇主题直接收束。")
    use_pack_limits = style_pack is not None and not style_pack.is_default
    max_chars = (
        style_pack.manifest.length_policy.max_chars
        if use_pack_limits and style_pack is not None
        else check.rule.numeric_thresholds.get("recommended_max_total_chars", 1000)
    )
    if metrics.total_chars > max_chars:
        target_hint = (
            f"{style_pack.manifest.length_policy.target_min_chars}–{style_pack.manifest.length_policy.target_max_chars}"
            if use_pack_limits and style_pack is not None else "550–850"
        )
        check.add("SCRIPT_TOO_LONG_WARNING", f"口播正文共 {metrics.total_chars} 字，超过建议上限 {max_chars} 字。",
                  f"{metrics.total_chars}字", f"删去重复铺垫和多余过渡，把正文压到 {target_hint} 字左右。", "WARNING")
    evidence = f"{metrics.long_sentence_count}/{metrics.sentence_count}"
    limit = (
        style_pack.manifest.length_policy.max_sentence_chars
        if use_pack_limits and style_pack is not None
        else check.rule.numeric_thresholds.get("recommended_max_sentence_characters", 28)
    )
    fix = f"自然口语可按逗号停顿；如朗读拗口，可酌情把超长句拆到 {limit} 字左右。"
    if metrics.long_sentence_ratio > 0.35:
        check.add("LONG_SENTENCE_WARNING", "较长句占比超过 35%（仅参考，按逗号停顿朗读顺口即可）。", evidence, fix, "WARNING")
    elif metrics.long_sentence_ratio > 0.15:
        check.add("LONG_SENTENCE_WARNING", "较长句占比超过 15%（仅参考）。", evidence, fix, "WARNING")
    for code, msg, ev, suggestion in check_python_writing_rules(
        draft.title, draft.body, draft.referenced_case_ids,
        oral_transition_slots=oral_transition_slots, rule_bundle=rule_bundle,
        style_pack=style_pack, domain_mode=domain_mode,
    ):
        check.add(code, msg, ev, suggestion, "WARNING")


def _check_facts(check: _Check, draft: ScriptDraftInput, text: str, metrics: ScriptMetrics,
                 kb: KnowledgeBase, *, traffic_mode: str | None = None,
                 domain_mode: str = "study_abroad") -> None:
    compliance = kb.style_and_redlines.xiaohongshu_compliance
    if metrics.xhs_hard_ban_hits:
        check.add("XHS_HARD_BAN_WORD_HIT", "标题或正文命中公域禁词。",
                  "、".join(metrics.xhs_hard_ban_hits), "删去硬广承诺与导流措辞。")
    homophones = _hits(text, compliance.comment_homophone_reference)
    if homophones:
        check.add("COMMENT_HOMOPHONE_IN_BODY", "公域文稿使用了评论区谐音词。", "、".join(homophones),
                  "删去标题和正文中的评论区谐音引导。")
    compact = _compact(text)
    policy = kb.facts.verification_policy
    for result in draft.resolved_facts:
        record = result.conflict_record
        if result.conflict_detected and record is not None:
            local, live = str(record.local_value), str(result.effective_value)
            if _compact(local) in compact and _compact(live) not in compact:
                check.add("STALE_LOCAL_FACT_USED_DESPITE_OFFICIAL_CONFLICT", "仍在使用已过期的本地事实。",
                          f"{result.field_name}：{local}（{policy.conflict_resolution_rule}）",
                          f"将{result.field_name}的本地值「{local}」改为官网最新值「{live}」。")
        if result.needs_live_verification:
            check.add("UNVERIFIED_LOCAL_FACT_WARNING", "本地事实待官网核验。", result.field_name,
                      f"发布前在官网核验{result.field_name}。", "WARNING")
    if domain_mode == "study_abroad":
        cases = {case.case_id for case in kb.persona_and_cases.real_cases}
        magnets = {item.magnet_id for item in kb.style_and_redlines.lead_magnet_catalog}
        deliverable_magnets = {
            item.magnet_id for item in kb.style_and_redlines.lead_magnet_catalog if item.has_deliverable_file
        }
        for case_id in dict.fromkeys(draft.referenced_case_ids):
            if case_id not in cases:
                check.add("UNVERIFIED_CASE_ID", "案例编号不在真实案例库中。", case_id,
                          f"核对案例 {case_id}，改用案例库中可核实的案例或删去引用。")
        for magnet_id in dict.fromkeys(draft.referenced_magnet_ids):
            if magnet_id not in magnets:
                check.add("UNVERIFIED_MAGNET_ID", "资料编号不在工具表中。", magnet_id,
                          f"核对资料 {magnet_id}，改用目录中已有的资料或删去引用。")
        if match := _MAGNET_PROMISE.search(draft.body):
            if not (draft.referenced_magnet_ids and set(draft.referenced_magnet_ids) <= deliverable_magnets):
                check.add(
                    "UNAVAILABLE_LEAD_MAGNET_PROMISE",
                    "正文承诺送出资料表或清单，但当前未配置已交付现货文件。",
                    match.group(),
                    "删去未落地的资料包承诺，改为结合公司真实服务（背景评估、定校诊断或文书把关）引导私信留资。",
                )
        for sentence in _sentences(text):
            if _FOUNDATION.search(sentence) and not _NEGATED.search(sentence):
                check.add("STANCE_CONTRADICTION", "商业预科推荐与账号立场冲突。", sentence,
                          kb.persona_and_cases.persona.stance_consistency.commercial_foundation_programs)
            if _PROMOTION.search(sentence):
                check.add("STANCE_CONTRADICTION", "促销话术与账号立场冲突。", sentence,
                          kb.persona_and_cases.persona.stance_consistency.free_ipad_promo_policy)
    if traffic_mode == "pure_organic":
        tail_chunk = draft.body[-140:] if len(draft.body) > 140 else draft.body
        if cta_match := _PURE_ORGANIC_CTA_LEAK.search(tail_chunk):
            check.add(
                "PURE_ORGANIC_HOOK_LEAK",
                "当前为「纯自然流（无钩子）」模式，但结尾残留了私信/评论区引流或业务推销话术。",
                cta_match.group(),
                "删去结尾的私信/评论引导与服务推销，改用一句贴题观点定音、情绪留白或反转金句自然收尾。",
            )


class ScriptCritic:
    def __init__(self, kb: KnowledgeBase | None = None, rule_bundle=None, style_pack: StylePack | None = None):
        self.kb = load_knowledge_base() if kb is None else kb
        self.rule_bundle = rule_bundle
        self.style_pack = style_pack

    def evaluate(self, draft: ScriptDraftInput, semantic_judgment: SemanticJudgment | None = None,
                 rule_bundle=None, style_pack: StylePack | None = None,
                 traffic_mode: str | None = None,
                 domain_mode: str = "study_abroad",
                 extra_forbidden_terms: list[str] | None = None) -> CriticReport:
        active_bundle = rule_bundle if rule_bundle is not None else self.rule_bundle
        active_pack = style_pack if style_pack is not None else self.style_pack
        style = self.kb.style_and_redlines
        dictionary = self.kb.xiaolin.de_ai_oral_dictionary
        checks = {rule.id: _Check(rule) for rule in style.four_plus_one_redlines}
        hook = checks["hook_strength"]
        conclusion = checks["conclusion_early"]
        conciseness = checks["anti_ai_and_conciseness"]
        sentences = _sentences(draft.body)
        contents = [s.rstrip(_ENDS).strip() for s in sentences]
        lengths = [len(_compact(s)) for s in contents]
        limit = (
            active_pack.manifest.length_policy.max_sentence_chars
            if active_pack is not None and not active_pack.is_default
            else conciseness.rule.numeric_thresholds.get("recommended_max_sentence_characters", 28)
        )
        long_count = sum(length > limit for length in lengths)
        opening_limit = hook.rule.numeric_thresholds.get("opening_characters", 25)
        first_limit = conclusion.rule.numeric_thresholds.get("max_sentences", 3)
        text = f"{draft.title}\n{draft.body}"
        body_compact = _compact(draft.body)
        metrics = ScriptMetrics(
            total_chars=len(body_compact), sentence_count=len(sentences),
            opening_25_chars=body_compact[:opening_limit], first_3_sentences=contents[:first_limit],
            avg_sentence_chars=sum(lengths) / len(lengths) if lengths else 0,
            max_sentence_chars=max(lengths, default=0), long_sentence_count=long_count,
            long_sentence_ratio=long_count / len(lengths) if lengths else 0,
            ai_banned_hits=_hits(text, [*dictionary.banned_written_connectors, *_EXTRA_CONNECTORS]),
            old_script_hits=_hits(text, style.xiaohongshu_compliance.old_script_ban_phrases),
            xhs_hard_ban_hits=_hits(text, style.xiaohongshu_compliance.hard_ban_words, compact=True),
            metaphor_markers_found=_hits(draft.body, _METAPHORS),
            emotional_turn_markers_found=_hits(draft.body, (w for bucket in _EMOTIONS for w in bucket)),
        )
        _check_hook(hook, draft.body, metrics.opening_25_chars, semantic_judgment)
        _check_conclusion(conclusion, sentences[:first_limit], len(sentences), semantic_judgment)
        _check_emotion(checks["emotion_and_metaphor"], sentences, metrics, semantic_judgment)
        active_slots = (
            [(slot.name, list(slot.phrases)) for slot in active_pack.oral_bank.transition_slots]
            if active_pack is not None and active_pack.oral_bank.transition_slots
            else [(slot.name, list(slot.phrases)) for slot in self.kb.oral_style_bank.transition_slots]
        )
        _check_style(conciseness, draft, metrics, dictionary.connector_replacements,
                     style.ai_stage_direction_ban_phrases,
                     active_slots,
                     rule_bundle=active_bundle, style_pack=active_pack,
                     domain_mode=domain_mode, extra_forbidden_terms=extra_forbidden_terms)
        _check_facts(checks["fact_grounding_and_compliance"], draft, text, metrics, self.kb,
                     traffic_mode=traffic_mode, domain_mode=domain_mode)

        cards = [check.scorecard() for check in checks.values()]
        violations = [violation for card in cards for violation in card.violations]
        vetoes = sum(v.severity == "VETO" for v in violations)
        return CriticReport(
            passed=vetoes == 0, overall_score=sum(card.score for card in cards) // len(cards),
            veto_count=vetoes, warning_count=len(violations) - vetoes, metrics=metrics,
            scorecards=cards, violations=violations,
            rewrite_instructions=list(dict.fromkeys(v.fix_suggestion for v in violations)),
        )


def evaluate_script(draft: ScriptDraftInput, kb: KnowledgeBase | None = None,
                    semantic_judgment: SemanticJudgment | None = None, rule_bundle=None,
                    style_pack: StylePack | None = None, traffic_mode: str | None = None,
                    domain_mode: str = "study_abroad",
                    extra_forbidden_terms: list[str] | None = None) -> CriticReport:
    return ScriptCritic(kb, rule_bundle=rule_bundle, style_pack=style_pack).evaluate(
        draft, semantic_judgment, traffic_mode=traffic_mode,
        domain_mode=domain_mode, extra_forbidden_terms=extra_forbidden_terms,
    )
