"""V1.4 口播写作硬规则（Python 单一事实源）：供写稿 Prompt 注入与 Critic/前端同步校验。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.rule_store import DynamicRuleBundle
    from app.style_packs import StylePack

MAX_TITLE_CHARS_EXCLUSIVE: int = 20
MAX_REAL_CASES_PER_SCRIPT: int = 2
MAX_BODY_CHARS: int = 850
MIN_BODY_CHARS: int = 650
FULL_DRAFT_CHECK_THRESHOLD: int = 520
WRITTEN_JARGON_BAN_PHRASES: tuple[str, ...] = (
    "学术含金量", "立体评估", "学术画像", "打分尺度", "投入产出账", "表面波动",
    "政策口径", "成本压力", "内卷赛道", "暂豁免", "成绩单结构", "基础档位",
    "量化筛选", "定量分析背景", "后劲不足", "硬核高分", "直接硬撞",
)

UNIVERSAL_WRITTEN_JARGON_BAN_PHRASES: tuple[str, ...] = (
    "政策红利", "硬指标", "技术门槛", "核心痛点", "底层逻辑", "投入产出账",
    "政策口径", "成本压力", "表面波动", "立体评估", "内卷赛道", "降维打击",
    "情况一", "情况二", "情况三", "第一点", "第二点", "第三点",
    "先看这一条", "综上所述", "值得注意的是", "不仅如此", "总而言之",
    "赋能", "格局", "抓手", "闭环", "显著提升", "综合来看",
)

UNEXPLAINED_JARGON_BAN_PHRASES: tuple[str, ...] = ("全聚德",)
PROMPT_EXAMPLE_ECHO_BAN_PHRASES: tuple[str, ...] = (
    "心里咯噔一下",
    "你现在翻开成绩单看一眼",
    "你现在翻开自己成绩单看一眼",
)

INTERACTIVE_QUESTION_RULE: str = (
    "按本篇场景现造互动提问，严禁原字照抄示例句；"
    "后半段给解法时严禁平淡连念操作清单，结合第二人称代入场景与正反对比维持活人感；"
    "结尾严守自然流模式（纯自然流零私信零推销以观点金句收刀，轻钩子模式仅末句顺嘴带评论或私信互动，严禁硬广推销服务）。"
)


def build_v14_python_writing_rules() -> list[str]:
    """返回固化在 Python 中的 V1.4 全套口播写作规则。"""
    return [
        f"字数硬红线：正文严格控制在 720–820 字左右（硬上限不超过 {MAX_BODY_CHARS} 字），低于 {MIN_BODY_CHARS} 字易缩成干瘪提纲。全文 4–5 个自然段，绝不拉长凑字。",
        "直给绝不绕弯：开头 3 句抛完矛盾与判断后，第 2 段直接上第一个硬事实/原因，严禁回头换词复述开头；每个观点只讲 1 遍、讲透就切下一层，结尾前严禁另起一段把前面讲过的要点再复述总结一遍（干掉“总—分—总”作文腔）。",
        "活人聊天去书面腔：全程像真人顾问面对面大白话聊天，把抽象词直接翻成人话（如“成本压力→学校多掏钱”“学术含金量→分数到底硬不硬”“暂豁免→读书期间能合法打工”），"
        "自然穿插 3–5 处不同功能槽的口头衔接词（如讲实在的、很多同学不知道、这里要划重点），同一衔接词全篇最多用 1 次。结合小Lin节奏微动作，比如抛个短问题，停一拍再揭答案。"
        f"严禁出现“{'、'.join(WRITTEN_JARGON_BAN_PHRASES)}”等书面分析词。",
        f"标题硬红线：所有稿件标题（含标点）必须严格少于 {MAX_TITLE_CHARS_EXCLUSIVE} 字（最多 {MAX_TITLE_CHARS_EXCLUSIVE - 1} 字），一眼扫完直击痛点或反差。",
        "专业知识通俗化与禁圈内黑话（小Lin铁律）：遇到金融、政策、签证、留学专业词或英文缩写（如中间价、宽限期、弹性有效期、学分抵免、STEM、OPT、社区大学、全聚德），严禁生硬照念；能换成大白话就直接替掉，必须保留的关键名词须当场用半句生活类比讲透，确保没出过国的家长零门槛听懂。",
        f"案例硬上限与真实性红线：整篇口播最多引用 1～{MAX_REAL_CASES_PER_SCRIPT} 个最贴题的真实学生案例，严禁塞第 3 个，严禁临时编造不在真实案例库里的“去年有个XX同学”虚构个案（若未提供匹配案例，只能用“假设有两位同学/打个比方”举例）；严禁报菜名式连念一大串学校全称。",
        "高密度防复读：同一观点讲透就推进，严禁原地复读两段；比喻全篇最多 1 个且必须 1～2 句直接替代表达，严禁先解释 5 句再另起一段用比喻重演。",
        "单段单线不横跳：每段只守一个核心画面和一条顺畅因果线，绝不在同一段内连续切换 3～4 个跳跃意象；数据直观就不硬插比喻打断思路。",
        "段间首尾咬合、钩链衔接：严禁空降新话题或只靠“说到这儿/反过来”硬切段落；每段首句必须明确接住上一段末尾的关键词、痛点或悬念再推进。",
        "严禁硬塞跑题知识库数据与念出内部口径规则：仅选用与当前段落有直接因果关系的事实；纯申硕稿不无端念“美本看SAT”，纯美本稿不无端念“申硕看GRE”。",
        f"互动提问防照抄铁律：{INTERACTIVE_QUESTION_RULE}",
        "开头破题与人设多样化：严禁每篇套用“别再以为……”+前 4 句硬塞“我做高端留学规划9年”模板；按题材切换咨询室场景/结果倒叙/反问/数字暴击，经验自然融进对话或案例。",
    ]


def _tag_matches(tags: list[str], country_codes: list[str], architecture_id: str | None) -> bool:
    normalized = {t.strip().casefold() for t in tags if t and t.strip()}
    if not normalized or "all" in normalized:
        return True
    active_tags = {c.strip().casefold() for c in country_codes if c and c.strip()}
    if architecture_id:
        active_tags.add(architecture_id.strip().casefold())
    return bool(normalized & active_tags)


def build_universal_writing_rules() -> list[str]:
    """返回适用于全行业通用口播的 V3.1 级去 AI 口语化铁律（零留学硬编码，对齐留学活人感标准）。"""
    return [
        "【专业术语大白话翻译铁律（最核心）】遇到行业术语、政府政策条文、技术参数、金融税务名词或英文缩写（如渗透率、免征/减半征收、三部门公告、新国标、减税目录、百公里电耗、技术门槛、政策红利等），严禁照念新闻通稿或说明书原词！能直接翻成日常大白话就替掉（例如“政策红利退坡”→“优惠变少了”，“渗透率近一半”→“马路上新卖的车里差不多一半都是电车”，“按5%实际税率减半征收”→“以前不交税，今年买20万的车得掏1万块税钱”）；实在绕不开的专业词，必须紧跟一句“记不住没关系，你就看…… / 啥意思？说白了就是……”当场讲透，确保完全不懂行的普通人一听就懂！",
        "【干掉 AI 说明书与假口癖堆砌】严禁写成“情况一、情况二”“第一、第二、第三”“先看这一条……接着看……最后看……”的说明书/PPT 清单！用真人聊天的自然分流替代（例如“你要是手里没旧车……；反过来要是家里刚好有老车要换……”）。全篇口头衔接词最多自然穿插 2–3 处，绝不允许每段开头都机械套一句“说句大实话 / 这事儿还没完 / 你可能想问 / 有一点容易看漏 / 落到你身上就一件事 / 咱们算笔账”，同一衔接词全篇最多用 1 次。",
        "【真人说话的呼吸感与长短句起伏】严禁每一句都工整对齐成 16–20 字的“AI 节拍器体”！要有长短句错落和情绪起伏：敢用 4–8 字的短促提问或感叹（如“啥意思？”“听着挺划算对吧？”“可麻烦马上就来了！”“真不是这样！”），再接一句顺口的聊天大白话；像和朋友面对面坐在沙发上唠明白一件事，而不是朗读 AI 总结稿。",
        "【直给不绕弯 + 段间首尾咬合】开头 3 句抛完反差与明确判断后，第 2 段直接上第一个硬核事实，严禁回头复述开头；每段只守一个核心画面和一条顺畅因果线，每段首句必须自然接住上一段末尾的关键词或悬念，严禁各讲各的；结尾前严禁另起一段把前面讲过的要点再复述总结一遍。",
        f"【禁用书面分析词】严禁出现“{'、'.join(UNIVERSAL_WRITTEN_JARGON_BAN_PHRASES[:18])}”等书面通稿词或 AI 列表词。",
        "【真实性铁律】严禁捏造未提供的真实个人案例、虚构头衔或夸大保底承诺；缺少具体案例时用“打个比方 / 我身边不少人就吃过这个亏”自然代入具体生活画面。",
        f"【互动提问与收口铁律】{INTERACTIVE_QUESTION_RULE}",
    ]


def select_prompt_rules(
    rule_bundle: DynamicRuleBundle | None,
    *,
    country_codes: list[str] | None = None,
    architecture_id: str | None = None,
    style_profile_id: str | None = None,
    operator_key: str = "",
    domain_mode: str = "study_abroad",
) -> dict[str, Any]:
    """按行业领域、国家/架构标签、选中 L2 风格包与个人 L3 偏好精准筛选注入写稿 Prompt 的规则。"""
    if domain_mode != "study_abroad":
        l3_lines: list[str] = []
        if rule_bundle is not None and operator_key:
            member_space = rule_bundle.member_rule_spaces.get(operator_key)
            if member_space is not None:
                for m_rule in member_space.rules:
                    if m_rule.enabled:
                        cleaned = m_rule.text.strip()
                        if cleaned and cleaned not in l3_lines:
                            l3_lines.append(cleaned)
        return {
            "l1_lines": build_universal_writing_rules(),
            "style_profile_name": "",
            "l2_lines": [],
            "l3_lines": l3_lines,
            "numeric_summary": "",
        }
    if rule_bundle is None:
        return {
            "l1_lines": build_v14_python_writing_rules(),
            "style_profile_name": "",
            "l2_lines": [],
            "l3_lines": [],
            "numeric_summary": "",
        }
    limits = rule_bundle.numeric_limits
    bans = rule_bundle.ban_word_lists
    sample_written = "、".join(bans.written_jargon[:18])
    sample_jargon = "、".join(bans.unexplained_jargon[:8])
    numeric_summary = (
        f"字数与标题红线：标题严格少于 {limits.max_title_chars_exclusive} 字（最多 {limits.max_title_chars_exclusive - 1} 字）；"
        f"正文 {limits.min_body_chars}-{limits.max_body_chars} 字（硬上限 {limits.max_body_chars} 字，4-5 个自然段）；"
        f"真实学生案例最多 {limits.max_real_cases} 个。"
        + (f"严禁使用书面词（如：{sample_written}等）" if sample_written else "")
        + (f"及未解释圈内黑话（如：{sample_jargon}）。" if sample_jargon else "。")
    )
    countries = list(country_codes or [])
    l1_lines = [numeric_summary] + [
        rule.text.strip()
        for rule in rule_bundle.l1_global_rules
        if rule.enabled and _tag_matches(rule.tags, countries, architecture_id)
    ]

    chosen_profile = None
    if style_profile_id:
        chosen_profile = next((p for p in rule_bundle.l2_style_profiles if p.id == style_profile_id), None)
    if chosen_profile is None and rule_bundle.l2_style_profiles:
        chosen_profile = next(
            (p for p in rule_bundle.l2_style_profiles if p.id == "standard_balanced"),
            rule_bundle.l2_style_profiles[0],
        )
    l2_lines = [r.text.strip() for r in chosen_profile.rules if r.enabled] if chosen_profile else []
    l3_rules = rule_bundle.l3_personal_rules.get(operator_key, []) if operator_key else []
    l3_lines = [r.text.strip() for r in l3_rules if r.enabled]
    member_space = rule_bundle.member_rule_spaces.get(operator_key) if operator_key else None
    if member_space is not None:
        for m_rule in member_space.rules:
            if m_rule.enabled and _tag_matches(m_rule.tags, countries, architecture_id):
                cleaned = m_rule.text.strip()
                if cleaned and cleaned not in l3_lines:
                    l3_lines.append(cleaned)
        m_ban = [
            *member_space.ban_word_lists.written_jargon,
            *member_space.ban_word_lists.unexplained_jargon,
            *member_space.ban_word_lists.prompt_example_echo,
        ]
        if m_ban:
            l3_lines.append("个人禁用词（严禁出现）：" + "、".join(dict.fromkeys(m_ban[:20])) + "。")
    return {
        "l1_lines": l1_lines,
        "style_profile_name": chosen_profile.name if chosen_profile else "",
        "l2_lines": l2_lines,
        "l3_lines": l3_lines,
        "numeric_summary": numeric_summary,
    }


def _compact_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def check_python_writing_rules(
    title: str,
    body: str,
    referenced_case_ids: list[str] | None = None,
    oral_transition_slots: list[tuple[str, list[str]]] | None = None,
    rule_bundle: DynamicRuleBundle | None = None,
    style_pack: StylePack | None = None,
    domain_mode: str = "study_abroad",
) -> list[tuple[str, str, str, str]]:
    """对标题与正文执行 Python 级确定性规则检查，返回 (code, message, evidence, fix) 列表。"""
    use_pack_limits = style_pack is not None and not style_pack.is_default
    if use_pack_limits and style_pack is not None:
        lp = style_pack.manifest.length_policy
        max_title = lp.max_title_chars + 1
        min_body = lp.min_chars
        max_body = lp.max_chars
        full_draft_threshold = max(140, int(min_body * 0.7))
    else:
        max_title = (
            rule_bundle.numeric_limits.max_title_chars_exclusive
            if rule_bundle is not None else MAX_TITLE_CHARS_EXCLUSIVE
        )
        min_body = rule_bundle.numeric_limits.min_body_chars if rule_bundle is not None else MIN_BODY_CHARS
        max_body = rule_bundle.numeric_limits.max_body_chars if rule_bundle is not None else MAX_BODY_CHARS
        full_draft_threshold = FULL_DRAFT_CHECK_THRESHOLD
    max_cases = rule_bundle.numeric_limits.max_real_cases if rule_bundle is not None else MAX_REAL_CASES_PER_SCRIPT
    written_ban = (
        tuple(dict.fromkeys([
            *(rule_bundle.ban_word_lists.written_jargon if rule_bundle is not None else WRITTEN_JARGON_BAN_PHRASES),
            *UNIVERSAL_WRITTEN_JARGON_BAN_PHRASES,
        ]))
        if domain_mode != "study_abroad"
        else (
            tuple(rule_bundle.ban_word_lists.written_jargon)
            if rule_bundle is not None else WRITTEN_JARGON_BAN_PHRASES
        )
    )
    jargon_ban = (
        tuple(rule_bundle.ban_word_lists.unexplained_jargon)
        if rule_bundle is not None else UNEXPLAINED_JARGON_BAN_PHRASES
    )
    echo_ban = (
        tuple(rule_bundle.ban_word_lists.prompt_example_echo)
        if rule_bundle is not None else PROMPT_EXAMPLE_ECHO_BAN_PHRASES
    )

    issues: list[tuple[str, str, str, str]] = []
    title_len = _compact_len(title)
    if title_len >= max_title:
        issues.append((
            "TITLE_TOO_LONG_WARNING",
            f"标题共 {title_len} 字，须严格少于 {max_title} 字（不超过 {max_title - 1} 字）。",
            title.strip(),
            f"把标题精简到 {max_title - 1} 字以内，保留最核心的反差或痛点。",
        ))

    body_len = _compact_len(body)
    if body_len > max_body:
        issues.append((
            "BODY_TOO_LONG_WARNING",
            f"正文共 {body_len} 字，超过硬上限 {max_body} 字。",
            f"{body_len} 字",
            f"删去重复观点和结尾复述，将正文收紧至 {min_body}–{max_body} 字。",
        ))

    if full_draft_threshold <= body_len < min_body:
        issues.append((
            "BODY_TOO_SHORT_WARNING",
            f"正文共 {body_len} 字，低于 {min_body} 字。",
            f"{body_len} 字",
            "展开最关键的判断，讲清原因和具体做法。",
        ))

    if oral_transition_slots is not None:
        hit_slots: set[str] = set()
        repeated: list[str] = []
        for name, phrases in oral_transition_slots:
            for phrase in phrases:
                count = body.count(phrase) if phrase else 0
                if count:
                    hit_slots.add(name)
                if count >= 2 and phrase not in repeated:
                    repeated.append(phrase)
        if body_len >= full_draft_threshold and len(hit_slots) < 2:
            issues.append((
                "ORAL_TRANSITION_TOO_FEW_WARNING",
                "正文口头衔接偏少。",
                f"命中 {len(hit_slots)} 个功能槽",
                "在转折、解释或提醒处选用不同功能的衔接词。",
            ))
        if repeated:
            issues.append((
                "ORAL_TRANSITION_REPEATED_WARNING",
                "正文重复使用同一口头禅。",
                "、".join(repeated),
                "同一衔接词全篇最多用 1 次。",
            ))

    combined = f"{title}\n{body}"
    written_hits = [term for term in written_ban if term and term in combined]
    if written_hits:
        issues.append((
            "WRITTEN_JARGON_WARNING",
            "标题或正文含有书面分析词。",
            "、".join(written_hits),
            "用面对面聊天时会说的话讲清具体意思。",
        ))

    if domain_mode == "study_abroad":
        jargon_hits = [term for term in jargon_ban if term and term in combined]
        if jargon_hits:
            issues.append((
                "UNEXPLAINED_JARGON_WARNING",
                "命中家长不易听懂的圈内谐音黑话。",
                "、".join(jargon_hits),
                "删去生僻圈内黑话，改为大白话（如“全被拒了”）。",
            ))

        echo_hits = [term for term in echo_ban if term and term in body]
        if echo_hits:
            issues.append((
                "PROMPT_EXAMPLE_ECHO_WARNING",
                "疑似直接照抄了规则示例中的互动提问句式。",
                "、".join(echo_hits),
                "按本篇选题场景现造互动提问，严禁原字照抄示例句。",
            ))

    unique_cases = list(dict.fromkeys(referenced_case_ids or []))
    if len(unique_cases) > max_cases:
        issues.append((
            "TOO_MANY_CASES_WARNING",
            f"单篇引用了 {len(unique_cases)} 个真实案例，超过上限 {max_cases} 个。",
            "、".join(unique_cases),
            f"精选最贴题的 1～{max_cases} 个案例讲透，删去多余案例避免啰嗦。",
        ))

    return issues
