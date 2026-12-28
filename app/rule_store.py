"""动态写稿规则库与提案队列存储（V2.2：四分流隔离 + 0-Token 词表 + 硬上限 + 版本回滚）。"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.pipeline.writing_rules import (
    INTERACTIVE_QUESTION_RULE,
    MAX_BODY_CHARS,
    MAX_REAL_CASES_PER_SCRIPT,
    MAX_TITLE_CHARS_EXCLUSIVE,
    MIN_BODY_CHARS,
    PROMPT_EXAMPLE_ECHO_BAN_PHRASES,
    UNEXPLAINED_JARGON_BAN_PHRASES,
    WRITTEN_JARGON_BAN_PHRASES,
)

MAX_L1_RULES = 12
MAX_L1_CHARS = 1200
MAX_L2_RULES_PER_PROFILE = 5
MAX_L2_CHARS_PER_PROFILE = 400
MAX_L3_RULES_PER_USER = 3
MAX_L3_CHARS_PER_USER = 240
MAX_BAN_WORDS_PER_LIST = 300
MAX_VERSION_HISTORY = 50


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def compact_char_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
        for attempt in range(5):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        temp.unlink(missing_ok=True)


class NumericLimits(BaseModel):
    max_title_chars_exclusive: int = Field(default=MAX_TITLE_CHARS_EXCLUSIVE, ge=8, le=40)
    min_body_chars: int = Field(default=MIN_BODY_CHARS, ge=300, le=900)
    max_body_chars: int = Field(default=MAX_BODY_CHARS, ge=500, le=1500)
    max_real_cases: int = Field(default=MAX_REAL_CASES_PER_SCRIPT, ge=0, le=5)


class BanWordLists(BaseModel):
    written_jargon: list[str] = Field(default_factory=lambda: list(WRITTEN_JARGON_BAN_PHRASES))
    unexplained_jargon: list[str] = Field(default_factory=lambda: list(UNEXPLAINED_JARGON_BAN_PHRASES))
    prompt_example_echo: list[str] = Field(default_factory=lambda: list(PROMPT_EXAMPLE_ECHO_BAN_PHRASES))


class L1GlobalRule(BaseModel):
    id: str
    category: str = "style"
    text: str = Field(min_length=2)
    tags: list[str] = Field(default_factory=lambda: ["all"])
    enabled: bool = True
    updated_at: str = Field(default_factory=_now_iso)


class L2StyleRule(BaseModel):
    id: str
    text: str = Field(min_length=2)
    enabled: bool = True


class L2StyleProfile(BaseModel):
    id: str
    name: str
    description: str = ""
    style_pack_id: str = "xiaolin"
    tenant_id: str = "default"
    rules: list[L2StyleRule] = Field(default_factory=list)


class L3PersonalRule(BaseModel):
    id: str
    text: str = Field(min_length=2)
    enabled: bool = True
    updated_at: str = Field(default_factory=_now_iso)


class MemberRuleSpace(BaseModel):
    """单个成员完全隔离的专属规则空间（成员间互不可见，仅本人写稿生效，管理员可全局查看与管理）。"""
    operator_key: str
    display_name: str = ""
    rules: list[L1GlobalRule] = Field(default_factory=list)
    ban_word_lists: BanWordLists = Field(
        default_factory=lambda: BanWordLists(
            written_jargon=[],
            unexplained_jargon=[],
            prompt_example_echo=[],
        )
    )
    updated_at: str = Field(default_factory=_now_iso)


class RuleSnapshot(BaseModel):
    numeric_limits: NumericLimits
    ban_word_lists: BanWordLists
    l1_global_rules: list[L1GlobalRule]
    l2_style_profiles: list[L2StyleProfile]


class RuleVersionEntry(BaseModel):
    version: int
    created_at: str = Field(default_factory=_now_iso)
    operator_name: str = "系统"
    summary: str = ""
    snapshot: RuleSnapshot


class DynamicRuleBundle(BaseModel):
    active_version: int = 1
    updated_at: str = Field(default_factory=_now_iso)
    updated_by: str = "系统初始化"
    numeric_limits: NumericLimits = Field(default_factory=NumericLimits)
    ban_word_lists: BanWordLists = Field(default_factory=BanWordLists)
    l1_global_rules: list[L1GlobalRule] = Field(default_factory=list)
    l2_style_profiles: list[L2StyleProfile] = Field(default_factory=list)
    l3_personal_rules: dict[str, list[L3PersonalRule]] = Field(default_factory=dict)
    member_rule_spaces: dict[str, MemberRuleSpace] = Field(default_factory=dict)
    version_history: list[RuleVersionEntry] = Field(default_factory=list)


RuleOpType = Literal[
    "add_ban_words",
    "remove_ban_words",
    "update_limit",
    "upsert_l1_rule",
    "merge_l1_rules",
    "delete_l1_rule",
    "upsert_l2_rule",
    "delete_l2_rule",
    "upsert_l3_rule",
    "delete_l3_rule",
]
RuleScope = Literal["zero_token", "l1", "l2", "l3"]
BanListName = Literal["written_jargon", "unexplained_jargon", "prompt_example_echo"]
LimitKeyName = Literal["max_title_chars_exclusive", "min_body_chars", "max_body_chars", "max_real_cases"]
SourceMode = Literal["annotations", "direct_edit"]


class ScriptAnnotation(BaseModel):
    """方式 A：Word 式划词/段落批注。"""
    id: str = Field(default_factory=lambda: f"ann_{uuid4().hex[:8]}")
    target_scope: Literal["title", "body"] = "body"
    start_offset: int = 0
    end_offset: int = 0
    selected_text: str = ""
    comment: str = Field(min_length=1)
    author_name: str = ""
    created_at: str = Field(default_factory=_now_iso)


class DiffHunk(BaseModel):
    """方式 B：并排直改自动抽取的结构化差异块。"""
    scope: Literal["title", "body"]
    change_type: Literal["replace", "delete", "insert"]
    before: str = ""
    after: str = ""


class AgentTraceStep(BaseModel):
    """V2.2 受控 Function Calling 循环每步可观测轨迹。"""
    step: int
    tool_name: str
    valid: bool | None = None
    summary: str = ""
    overflow_rules: int = 0
    overflow_chars: int = 0
    elapsed_seconds: float = 0.0


class RuleOperation(BaseModel):
    op_type: RuleOpType
    target_scope: RuleScope
    ban_list_name: BanListName | None = None
    limit_key: LimitKeyName | None = None
    target_profile_id: str | None = None
    target_rule_ids: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=lambda: ["all"])
    category: str = "style"
    new_text: str = ""
    new_words: list[str] = Field(default_factory=list)
    new_limit_value: int | None = None
    rationale: str = ""


class ConflictReport(BaseModel):
    has_conflict: bool = False
    conflicting_rule_ids: list[str] = Field(default_factory=list)
    conflict_explanation: str = ""
    resolution_note: str = ""
    projected_l1_count: int = 0
    projected_l1_chars: int = 0
    exceeds_l1_budget: bool = False


class SandboxComparisonResult(BaseModel):
    title: str
    body: str
    critic_passed: bool
    critic_score: int
    veto_count: int
    warning_count: int
    violations: list[str] = Field(default_factory=list)
    cost_cny: float = 0.0
    cost_usage: dict[str, Any] = Field(default_factory=dict)


ProposalStatus = Literal["draft", "pending_approval", "approved", "rejected"]


class RuleProposal(BaseModel):
    proposal_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    status: ProposalStatus = "pending_approval"
    source_mode: SourceMode = "annotations"
    proposer_name: str = ""
    proposer_username: str = ""
    proposer_key: str = ""
    created_at: str = Field(default_factory=_now_iso)
    updated_at: str = Field(default_factory=_now_iso)
    reviewed_by: str = ""
    review_note: str = ""
    source_topic: str = ""
    style_pack_id: str = "xiaolin"
    tenant_id: str = "default"
    original_title: str = ""
    original_body: str = ""
    annotations: list[ScriptAnnotation] = Field(default_factory=list)
    revised_title: str = ""
    revised_body: str = ""
    diff_hunks: list[DiffHunk] = Field(default_factory=list)
    user_note: str = ""
    summary: str = ""
    operations: list[RuleOperation] = Field(default_factory=list)
    conflict_report: ConflictReport = Field(default_factory=ConflictReport)
    agent_trace: list[AgentTraceStep] = Field(default_factory=list)
    sandbox_result: SandboxComparisonResult | None = None


DEFAULT_L1_GLOBAL_RULES: list[dict[str, Any]] = [
    {
        "id": "L1-01",
        "category": "density",
        "text": "直给绝不绕弯：开头 3 句抛完矛盾与判断后，第 2 段直接上第一个硬事实，严禁回头复述开头；每个观点只讲 1 遍，结尾前严禁另起总结段复读前文。",
        "tags": ["all"],
    },
    {
        "id": "L1-02",
        "category": "tone",
        "text": "活人聊天去书面腔：把抽象书面词直接翻成大白话，自然穿插 3-5 处不同功能槽口头衔接词（同一词全篇最多 1 次），结合短问停顿揭答案。",
        "tags": ["all"],
    },
    {
        "id": "L1-03",
        "category": "cases",
        "text": "案例真实克制：最多引用规定上限内最贴题的真实学生案例，严禁编造不在案例库里的虚构个案（无匹配时用“假设有两位同学”举例），严禁报菜名连念学校全称。",
        "tags": ["all"],
    },
    {
        "id": "L1-04",
        "category": "density",
        "text": "高密度防复读：同一观点讲透即推进，严禁两段原地复读；比喻全篇最多 1 个且用 1-2 句直接点透，严禁先解释 5 句再用比喻重演。",
        "tags": ["all"],
    },
    {
        "id": "L1-05",
        "category": "cohesion",
        "text": "单段单线不横跳：每段只守一个核心画面和一条顺畅因果线，绝不在同段连续切换 3-4 个跳跃意象；数据够直观时不硬凑比喻。",
        "tags": ["all"],
    },
    {
        "id": "L1-06",
        "category": "cohesion",
        "text": "段间首尾咬合：严禁空降新话题或只靠“说到这儿/反过来”硬切；每段首句必须明确接住上段末尾的关键词、痛点或悬念再推进。",
        "tags": ["all"],
    },
    {
        "id": "L1-07",
        "category": "accuracy",
        "text": "严禁硬塞跑题素材与念出内部口径：只用与本段有直接因果关系的事实；纯申硕不无端念“美本看SAT”，纯美本不无端念“申硕看GRE”。",
        "tags": ["all"],
    },
    {
        "id": "L1-08",
        "category": "interaction",
        "text": f"互动与自然流收尾：{INTERACTIVE_QUESTION_RULE}",
        "tags": ["all"],
    },
    {
        "id": "L1-09",
        "category": "opening",
        "text": "开头破题与人设多样化：严禁每篇套用“别再以为……”+开头硬塞“我做高端留学规划9年”；按题材切换咨询室场景/结果倒叙/反问/数字暴击，经验自然融入对话或案例。",
        "tags": ["all"],
    },
    {
        "id": "L1-10",
        "category": "jargon",
        "text": "专业知识通俗化与禁黑话：金融、政策、签证与留学术语或缩写（如中间价、宽限期、弹性有效期、STEM/OPT、社区大学、全聚德）严禁照念；能用大白话直接替换就替掉，必须保留的名词当场用半句生活类比讲透，确保家长零门槛听懂。",
        "tags": ["all"],
    },
]

DEFAULT_L2_STYLE_PROFILES: list[dict[str, Any]] = [
    {
        "id": "standard_balanced",
        "name": "标准均衡版",
        "description": "犀利短评与资深顾问笃定语气自然交替，适合大多数留学选题",
        "rules": [
            {
                "id": "S0-01",
                "text": "戳破误区时干脆给判断，讲清破局解法时回到资深顾问笃定温和的聊天口吻，有张有弛。",
                "enabled": True,
            }
        ],
    },
    {
        "id": "sharp_debunker",
        "name": "犀利拆坑版",
        "description": "戳破误区干脆有锋芒，多用短促反问与亮红灯式短评，适合避坑与反常识选题",
        "rules": [
            {
                "id": "S1-01",
                "text": "戳破常见信息差和误区时多用短促反问与亮红灯式短评（如“真不是这样”“招生官一眼就能看穿”），直截了当不绕弯。",
                "enabled": True,
            },
            {
                "id": "S1-02",
                "text": "拆解踩坑后果时直接给真实代价对比，让听众立刻警醒，不打圆场、不堆砌客套缓冲语。",
                "enabled": True,
            },
        ],
    },
    {
        "id": "warm_advisor",
        "name": "温和顾问版",
        "description": "娓娓道来算清账本，语气沉稳有同理心，适合预算规划与家长决策选题",
        "rules": [
            {
                "id": "S2-01",
                "text": "面对预算、择校与时间焦虑时先稳住情绪再逐笔拆账，语气沉稳有同理心，少用尖锐反讽或居高临下的评判。",
                "enabled": True,
            },
            {
                "id": "S2-02",
                "text": "多结合家庭真实决策视角与生活花钱体感讲利弊，让家长和学生听完觉得踏实可执行。",
                "enabled": True,
            },
        ],
    },
]


def _make_snapshot(bundle: DynamicRuleBundle) -> RuleSnapshot:
    return RuleSnapshot(
        numeric_limits=bundle.numeric_limits.model_copy(deep=True),
        ban_word_lists=bundle.ban_word_lists.model_copy(deep=True),
        l1_global_rules=[r.model_copy(deep=True) for r in bundle.l1_global_rules],
        l2_style_profiles=[p.model_copy(deep=True) for p in bundle.l2_style_profiles],
    )


def build_default_rule_bundle() -> DynamicRuleBundle:
    now = _now_iso()
    l1_rules = [L1GlobalRule(**item, enabled=True, updated_at=now) for item in DEFAULT_L1_GLOBAL_RULES]
    l2_profiles = [L2StyleProfile.model_validate(item) for item in DEFAULT_L2_STYLE_PROFILES]
    bundle = DynamicRuleBundle(
        active_version=1,
        updated_at=now,
        updated_by="系统初始化",
        numeric_limits=NumericLimits(),
        ban_word_lists=BanWordLists(),
        l1_global_rules=l1_rules,
        l2_style_profiles=l2_profiles,
        l3_personal_rules={},
        version_history=[],
    )
    bundle.version_history.append(
        RuleVersionEntry(
            version=1,
            created_at=now,
            operator_name="系统初始化",
            summary="初始默认写稿规则与语气风格",
            snapshot=_make_snapshot(bundle),
        )
    )
    return bundle


def compute_budget_summary(bundle: DynamicRuleBundle, operator_key: str = "") -> dict[str, Any]:
    enabled_l1 = [r for r in bundle.l1_global_rules if r.enabled]
    l1_count = len(enabled_l1)
    l1_chars = sum(compact_char_len(r.text) for r in enabled_l1)
    total_ban_words = (
        len(bundle.ban_word_lists.written_jargon)
        + len(bundle.ban_word_lists.unexplained_jargon)
        + len(bundle.ban_word_lists.prompt_example_echo)
    )
    personal = [r for r in bundle.l3_personal_rules.get(operator_key, []) if r.enabled] if operator_key else []
    l3_chars = sum(compact_char_len(r.text) for r in personal)
    return {
        "active_version": bundle.active_version,
        "l1_count": l1_count,
        "l1_total_stored": len(bundle.l1_global_rules),
        "l1_max_count": MAX_L1_RULES,
        "l1_chars": l1_chars,
        "l1_max_chars": MAX_L1_CHARS,
        "zero_token_ban_words_count": total_ban_words,
        "l2_profiles_count": len(bundle.l2_style_profiles),
        "l3_count": len(personal),
        "l3_max_count": MAX_L3_RULES_PER_USER,
        "l3_chars": l3_chars,
        "l3_max_chars": MAX_L3_CHARS_PER_USER,
    }


def suggest_merge_candidates(bundle: DynamicRuleBundle) -> list[str]:
    """为 Tool 1 的可行动错误诊断挑选最适合合并精简的旧 L1 规则候选。"""
    enabled = [r for r in bundle.l1_global_rules if r.enabled]
    by_cat: dict[str, list[L1GlobalRule]] = {}
    for rule in enabled:
        by_cat.setdefault(rule.category, []).append(rule)
    hints: list[str] = []
    for cat, group in by_cat.items():
        if len(group) >= 2:
            ids = " + ".join(r.id for r in group[:2])
            hints.append(f"同类别({cat})可合并：{ids}")
    ranked = sorted(enabled, key=lambda r: compact_char_len(r.text), reverse=True)[:2]
    for rule in ranked:
        hints.append(f"较长规则可精简：{rule.id}（{compact_char_len(rule.text)}字，{rule.text[:24]}…）")
    return list(dict.fromkeys(hints))[:4]


def validate_bundle_limits(bundle: DynamicRuleBundle) -> None:
    enabled_l1 = [r for r in bundle.l1_global_rules if r.enabled]
    if len(enabled_l1) > MAX_L1_RULES:
        raise ValueError(
            f"L1 全局规则已达上限（当前 {len(enabled_l1)} 条 > 上限 {MAX_L1_RULES} 条），请使用 merge_l1_rules 合并蒸馏旧规则。"
        )
    l1_chars = sum(compact_char_len(r.text) for r in enabled_l1)
    if l1_chars > MAX_L1_CHARS:
        raise ValueError(
            f"L1 全局规则总字数超上限（当前 {l1_chars} 字 > 上限 {MAX_L1_CHARS} 字，超 {l1_chars - MAX_L1_CHARS} 字），请精简措辞或合并旧规则。"
        )
    if bundle.numeric_limits.min_body_chars >= bundle.numeric_limits.max_body_chars:
        raise ValueError("正文最短字数必须小于正文最长字数。")
    for list_name in ("written_jargon", "unexplained_jargon", "prompt_example_echo"):
        words = getattr(bundle.ban_word_lists, list_name)
        if len(words) > MAX_BAN_WORDS_PER_LIST:
            raise ValueError(f"禁用词表 {list_name} 超出上限 {MAX_BAN_WORDS_PER_LIST} 词。")
    for profile in bundle.l2_style_profiles:
        enabled_rules = [r for r in profile.rules if r.enabled]
        if len(enabled_rules) > MAX_L2_RULES_PER_PROFILE:
            raise ValueError(
                f"风格包「{profile.name}」规则数超上限（{len(enabled_rules)} > {MAX_L2_RULES_PER_PROFILE} 条），请合并精简。"
            )
        p_chars = sum(compact_char_len(r.text) for r in enabled_rules)
        if p_chars > MAX_L2_CHARS_PER_PROFILE:
            raise ValueError(
                f"风格包「{profile.name}」规则总字数超上限（{p_chars} > {MAX_L2_CHARS_PER_PROFILE} 字），请精简措辞。"
            )
    for rules in bundle.l3_personal_rules.values():
        enabled_l3 = [r for r in rules if r.enabled]
        if len(enabled_l3) > MAX_L3_RULES_PER_USER:
            raise ValueError(
                f"个人偏好规则超上限（最多 {MAX_L3_RULES_PER_USER} 条），请先替换或删除已有偏好。"
            )
        u_chars = sum(compact_char_len(r.text) for r in enabled_l3)
        if u_chars > MAX_L3_CHARS_PER_USER:
            raise ValueError(
                f"个人偏好规则总字数超上限（{u_chars} > {MAX_L3_CHARS_PER_USER} 字），请精简。"
            )


def _next_rule_id(prefix: str, existing_ids: set[str]) -> str:
    idx = 1
    while f"{prefix}-{idx:02d}" in existing_ids:
        idx += 1
    return f"{prefix}-{idx:02d}"


def _clean_tags(tags: list[str] | None) -> list[str]:
    cleaned = [t.strip() for t in (tags or []) if t and t.strip()]
    return list(dict.fromkeys(cleaned)) or ["all"]


def apply_operations_to_bundle(
    bundle: DynamicRuleBundle,
    operations: list[RuleOperation],
    *,
    operator_key: str = "",
) -> DynamicRuleBundle:
    """纯函数：在内存深拷贝上应用结构化规则变更并强校验所有硬上限与合法 ID。"""
    next_bundle = bundle.model_copy(deep=True)
    now = _now_iso()

    for op in operations:
        if op.op_type == "add_ban_words":
            list_name = op.ban_list_name or "written_jargon"
            current = list(getattr(next_bundle.ban_word_lists, list_name))
            for word in op.new_words:
                cleaned = word.strip()
                if cleaned and cleaned not in current:
                    current.append(cleaned)
            setattr(next_bundle.ban_word_lists, list_name, current)

        elif op.op_type == "remove_ban_words":
            list_name = op.ban_list_name or "written_jargon"
            to_remove = {w.strip() for w in op.new_words if w.strip()}
            current = [w for w in getattr(next_bundle.ban_word_lists, list_name) if w not in to_remove]
            setattr(next_bundle.ban_word_lists, list_name, current)

        elif op.op_type == "update_limit":
            if not op.limit_key or op.new_limit_value is None:
                raise ValueError("update_limit 缺少 limit_key 或 new_limit_value。")
            next_bundle.numeric_limits = NumericLimits.model_validate({
                **next_bundle.numeric_limits.model_dump(),
                op.limit_key: int(op.new_limit_value),
            })

        elif op.op_type == "upsert_l1_rule":
            text = op.new_text.strip()
            if not text:
                raise ValueError("upsert_l1_rule 缺少 new_text。")
            tags = _clean_tags(op.tags)
            target_id = op.target_rule_ids[0] if op.target_rule_ids else ""
            existing = next((r for r in next_bundle.l1_global_rules if r.id == target_id), None) if target_id else None
            if existing is not None:
                existing.text = text
                existing.tags = tags
                existing.category = op.category or existing.category
                existing.enabled = True
                existing.updated_at = now
            else:
                new_id = target_id or _next_rule_id("L1", {r.id for r in next_bundle.l1_global_rules})
                next_bundle.l1_global_rules.append(
                    L1GlobalRule(
                        id=new_id,
                        category=op.category or "style",
                        text=text,
                        tags=tags,
                        enabled=True,
                        updated_at=now,
                    )
                )

        elif op.op_type == "merge_l1_rules":
            text = op.new_text.strip()
            if not text:
                raise ValueError("merge_l1_rules 缺少合并后的 new_text。")
            if not op.target_rule_ids:
                raise ValueError("merge_l1_rules 必须指定被合并的旧规则 ID（target_rule_ids）。")
            existing_ids = {r.id for r in next_bundle.l1_global_rules}
            missing = [rid for rid in op.target_rule_ids if rid not in existing_ids]
            if missing:
                raise ValueError(
                    f"merge_l1_rules 引用了不存在的 L1 规则 ID：{', '.join(missing)}。合法 ID：{', '.join(sorted(existing_ids))}"
                )
            target_set = set(op.target_rule_ids)
            kept: list[L1GlobalRule] = []
            merged_tags: list[str] = []
            inserted = False
            primary_id = op.target_rule_ids[0]
            for rule in next_bundle.l1_global_rules:
                if rule.id in target_set:
                    merged_tags.extend(rule.tags)
                    if not inserted:
                        final_tags = _clean_tags(op.tags if op.tags and op.tags != ["all"] else (merged_tags or ["all"]))
                        kept.append(
                            L1GlobalRule(
                                id=primary_id,
                                category=op.category or rule.category,
                                text=text,
                                tags=final_tags,
                                enabled=True,
                                updated_at=now,
                            )
                        )
                        inserted = True
                else:
                    kept.append(rule)
            next_bundle.l1_global_rules = kept

        elif op.op_type == "delete_l1_rule":
            target_set = set(op.target_rule_ids)
            next_bundle.l1_global_rules = [r for r in next_bundle.l1_global_rules if r.id not in target_set]

        elif op.op_type == "upsert_l2_rule":
            profile_id = (op.target_profile_id or "").strip()
            text = op.new_text.strip()
            if not profile_id or not text:
                raise ValueError("upsert_l2_rule 必须指定 target_profile_id 和 new_text。")
            profile = next((p for p in next_bundle.l2_style_profiles if p.id == profile_id), None)
            if profile is None:
                valid_pids = ", ".join(p.id for p in next_bundle.l2_style_profiles)
                raise ValueError(f"找不到风格包 {profile_id!r}，可选：{valid_pids}。")
            target_id = op.target_rule_ids[0] if op.target_rule_ids else ""
            existing = next((r for r in profile.rules if r.id == target_id), None) if target_id else None
            if existing is not None:
                existing.text = text
                existing.enabled = True
            else:
                new_id = target_id or _next_rule_id(f"S-{profile_id[:3].upper()}", {r.id for r in profile.rules})
                profile.rules.append(L2StyleRule(id=new_id, text=text, enabled=True))

        elif op.op_type == "delete_l2_rule":
            profile_id = (op.target_profile_id or "").strip()
            profile = next((p for p in next_bundle.l2_style_profiles if p.id == profile_id), None)
            if profile is not None:
                target_set = set(op.target_rule_ids)
                profile.rules = [r for r in profile.rules if r.id not in target_set]

        elif op.op_type == "upsert_l3_rule":
            user_key = operator_key.strip() or "default"
            text = op.new_text.strip()
            if not text:
                raise ValueError("upsert_l3_rule 缺少 new_text。")
            rules = list(next_bundle.l3_personal_rules.get(user_key, []))
            target_id = op.target_rule_ids[0] if op.target_rule_ids else ""
            existing = next((r for r in rules if r.id == target_id), None) if target_id else None
            if existing is not None:
                existing.text = text
                existing.enabled = True
                existing.updated_at = now
            else:
                new_id = target_id or _next_rule_id("P", {r.id for r in rules})
                rules.append(L3PersonalRule(id=new_id, text=text, enabled=True, updated_at=now))
            next_bundle.l3_personal_rules[user_key] = rules

        elif op.op_type == "delete_l3_rule":
            user_key = operator_key.strip() or "default"
            target_set = set(op.target_rule_ids)
            rules = [r for r in next_bundle.l3_personal_rules.get(user_key, []) if r.id not in target_set]
            next_bundle.l3_personal_rules[user_key] = rules

    validate_bundle_limits(next_bundle)
    return next_bundle


class DynamicRuleStore:
    """线程安全、mtime_ns 免重启热加载、版本化动态写稿规则库。"""

    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.getenv("SCRIPTGEN_RULES_PATH") or ".local_data/dynamic_rules.json")
        self._lock = RLock()
        self._cached_mtime_ns: int | None = None
        self._cached_bundle: DynamicRuleBundle | None = None

    def _read_or_init_locked(self) -> DynamicRuleBundle:
        if not self.path.exists():
            bundle = build_default_rule_bundle()
            _atomic_write_json(self.path, bundle.model_dump())
            stat = self.path.stat()
            self._cached_mtime_ns = stat.st_mtime_ns
            self._cached_bundle = bundle
            return bundle.model_copy(deep=True)
        stat = self.path.stat()
        if self._cached_bundle is not None and self._cached_mtime_ns == stat.st_mtime_ns:
            return self._cached_bundle.model_copy(deep=True)
        text = self.path.read_text(encoding="utf-8-sig").strip()
        if not text:
            bundle = build_default_rule_bundle()
            _atomic_write_json(self.path, bundle.model_dump())
            stat = self.path.stat()
            self._cached_mtime_ns = stat.st_mtime_ns
            self._cached_bundle = bundle
            return bundle.model_copy(deep=True)
        bundle = DynamicRuleBundle.model_validate(json.loads(text))
        self._cached_mtime_ns = stat.st_mtime_ns
        self._cached_bundle = bundle
        return bundle.model_copy(deep=True)

    def _write_locked(self, bundle: DynamicRuleBundle) -> DynamicRuleBundle:
        _atomic_write_json(self.path, bundle.model_dump())
        stat = self.path.stat()
        self._cached_mtime_ns = stat.st_mtime_ns
        self._cached_bundle = bundle.model_copy(deep=True)
        return bundle.model_copy(deep=True)

    def load(self) -> DynamicRuleBundle:
        with self._lock:
            return self._read_or_init_locked()

    def get_budget_summary(self, operator_key: str = "") -> dict[str, Any]:
        return compute_budget_summary(self.load(), operator_key=operator_key)

    def preview_operations(self, operations: list[RuleOperation], operator_key: str = "") -> DynamicRuleBundle:
        return apply_operations_to_bundle(self.load(), operations, operator_key=operator_key)

    def apply_and_publish(
        self,
        operations: list[RuleOperation],
        operator_name: str,
        summary: str = "",
        operator_key: str = "",
    ) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            updated = apply_operations_to_bundle(current, operations, operator_key=operator_key)
            now = _now_iso()
            next_version = current.active_version + 1
            updated.active_version = next_version
            updated.updated_at = now
            updated.updated_by = operator_name or "管理员"
            updated.version_history = list(current.version_history)
            updated.version_history.append(
                RuleVersionEntry(
                    version=next_version,
                    created_at=now,
                    operator_name=operator_name or "管理员",
                    summary=summary.strip() or f"发布规则变更（{len(operations)} 项操作）",
                    snapshot=_make_snapshot(updated),
                )
            )
            if len(updated.version_history) > MAX_VERSION_HISTORY:
                updated.version_history = updated.version_history[-MAX_VERSION_HISTORY:]
            return self._write_locked(updated)

    def save_personal_rules(self, operator_key: str, operations: list[RuleOperation]) -> DynamicRuleBundle:
        for op in operations:
            if op.target_scope != "l3" or op.op_type not in {"upsert_l3_rule", "delete_l3_rule"}:
                raise ValueError("个人偏好接口仅允许修改 L3 个人规则。")
        with self._lock:
            current = self._read_or_init_locked()
            updated = apply_operations_to_bundle(current, operations, operator_key=operator_key)
            return self._write_locked(updated)

    def toggle_l1_rule(self, rule_id: str, enabled: bool, operator_name: str) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            target = next((r for r in current.l1_global_rules if r.id == rule_id), None)
            if target is None:
                raise KeyError(f"找不到 L1 规则 {rule_id}")
            target.enabled = enabled
            target.updated_at = _now_iso()
            validate_bundle_limits(current)
            now = _now_iso()
            next_version = current.active_version + 1
            current.active_version = next_version
            current.updated_at = now
            current.updated_by = operator_name or "管理员"
            current.version_history.append(
                RuleVersionEntry(
                    version=next_version,
                    created_at=now,
                    operator_name=operator_name or "管理员",
                    summary=f"{'启用' if enabled else '停用'}全局规则 {rule_id}",
                    snapshot=_make_snapshot(current),
                )
            )
            return self._write_locked(current)

    def delete_l1_rule(self, rule_id: str, operator_name: str) -> DynamicRuleBundle:
        return self.apply_and_publish(
            [RuleOperation(op_type="delete_l1_rule", target_scope="l1", target_rule_ids=[rule_id])],
            operator_name=operator_name,
            summary=f"删除全局规则 {rule_id}",
        )

    def remove_ban_word(self, list_name: BanListName, word: str, operator_name: str) -> DynamicRuleBundle:
        return self.apply_and_publish(
            [RuleOperation(op_type="remove_ban_words", target_scope="zero_token", ban_list_name=list_name, new_words=[word])],
            operator_name=operator_name,
            summary=f"从禁用词库移除“{word}”",
        )

    def rollback(self, target_version: int, operator_name: str) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            entry = next((v for v in current.version_history if v.version == target_version), None)
            if entry is None:
                raise KeyError(f"找不到版本号 v{target_version}")
            now = _now_iso()
            next_version = current.active_version + 1
            snap = entry.snapshot.model_copy(deep=True)
            restored = DynamicRuleBundle(
                active_version=next_version,
                updated_at=now,
                updated_by=operator_name or "管理员",
                numeric_limits=snap.numeric_limits,
                ban_word_lists=snap.ban_word_lists,
                l1_global_rules=snap.l1_global_rules,
                l2_style_profiles=snap.l2_style_profiles,
                l3_personal_rules=current.l3_personal_rules,
                member_rule_spaces=current.member_rule_spaces,
                version_history=list(current.version_history),
            )
            restored.version_history.append(
                RuleVersionEntry(
                    version=next_version,
                    created_at=now,
                    operator_name=operator_name or "管理员",
                    summary=f"一键回滚至历史版本 v{target_version}",
                    snapshot=_make_snapshot(restored),
                )
            )
            if len(restored.version_history) > MAX_VERSION_HISTORY:
                restored.version_history = restored.version_history[-MAX_VERSION_HISTORY:]
            return self._write_locked(restored)

    def get_member_space(self, operator_key: str, display_name: str = "") -> MemberRuleSpace:
        current = self.load()
        existing = current.member_rule_spaces.get(operator_key)
        if existing is not None:
            return existing.model_copy(deep=True)
        return MemberRuleSpace(operator_key=operator_key, display_name=display_name or operator_key)

    def list_member_spaces(self) -> list[MemberRuleSpace]:
        current = self.load()
        spaces = [space.model_copy(deep=True) for space in current.member_rule_spaces.values()]
        spaces.sort(key=lambda s: s.updated_at, reverse=True)
        return spaces

    def apply_member_operations(
        self,
        operator_key: str,
        display_name: str,
        operations: list[RuleOperation],
    ) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            updated = apply_operations_to_member_space(current, operator_key, display_name, operations)
            return self._write_locked(updated)

    def toggle_member_rule(self, operator_key: str, rule_id: str, enabled: bool) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            space = current.member_rule_spaces.get(operator_key)
            if space is None:
                raise KeyError(f"找不到成员规则空间：{operator_key}")
            target = next((r for r in space.rules if r.id == rule_id), None)
            if target is None:
                raise KeyError(f"找不到规则 {rule_id}")
            target.enabled = enabled
            target.updated_at = _now_iso()
            space.updated_at = _now_iso()
            _validate_member_space_limits(space)
            return self._write_locked(current)

    def delete_member_rule(self, operator_key: str, rule_id: str) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            space = current.member_rule_spaces.get(operator_key)
            if space is None:
                raise KeyError(f"找不到成员规则空间：{operator_key}")
            before = len(space.rules)
            space.rules = [r for r in space.rules if r.id != rule_id]
            if len(space.rules) == before:
                raise KeyError(f"找不到规则 {rule_id}")
            space.updated_at = _now_iso()
            return self._write_locked(current)

    def remove_member_ban_word(self, operator_key: str, list_name: BanListName, word: str) -> DynamicRuleBundle:
        with self._lock:
            current = self._read_or_init_locked()
            space = current.member_rule_spaces.get(operator_key)
            if space is None:
                raise KeyError(f"找不到成员规则空间：{operator_key}")
            items = [w for w in getattr(space.ban_word_lists, list_name) if w != word.strip()]
            setattr(space.ban_word_lists, list_name, items)
            space.updated_at = _now_iso()
            return self._write_locked(current)

    def promote_member_rule_to_global(
        self,
        operator_key: str,
        rule_id: str,
        admin_name: str,
    ) -> DynamicRuleBundle:
        """管理员将成员沉淀的优秀规则提升同步为全站 L1 全局规则。"""
        current = self.load()
        space = current.member_rule_spaces.get(operator_key)
        if space is None:
            raise KeyError(f"找不到成员规则空间：{operator_key}")
        target = next((r for r in space.rules if r.id == rule_id), None)
        if target is None:
            raise KeyError(f"找不到规则 {rule_id}")
        op = RuleOperation(
            op_type="upsert_l1_rule",
            target_scope="l1",
            tags=list(target.tags or ["all"]),
            category=target.category or "style",
            new_text=target.text,
            rationale=f"管理员从成员 {space.display_name or operator_key} 的隔离规则提升为全站基线",
        )
        return self.apply_and_publish(
            [op],
            operator_name=admin_name or "管理员",
            summary=f"从成员「{space.display_name or operator_key}」提升全局规则：{target.text[:30]}",
        )


def _validate_member_space_limits(space: MemberRuleSpace) -> None:
    enabled_rules = [r for r in space.rules if r.enabled]
    if len(enabled_rules) > MAX_L1_RULES:
        raise ValueError(
            f"个人规则启用条数已达 {len(enabled_rules)} 条，超过上限 {MAX_L1_RULES} 条，请先合并或删除旧规则。"
        )
    total_chars = sum(len(r.text.strip()) for r in enabled_rules)
    if total_chars > MAX_L1_CHARS:
        raise ValueError(
            f"个人规则总字数已达 {total_chars} 字，超过上限 {MAX_L1_CHARS} 字，请先精简或合并旧规则。"
        )


def compute_member_space_budget(space: MemberRuleSpace) -> dict[str, Any]:
    enabled_rules = [r for r in space.rules if r.enabled]
    total_chars = sum(len(r.text.strip()) for r in enabled_rules)
    total_ban = (
        len(space.ban_word_lists.written_jargon)
        + len(space.ban_word_lists.unexplained_jargon)
        + len(space.ban_word_lists.prompt_example_echo)
    )
    return {
        "rule_count": len(enabled_rules),
        "max_rule_count": MAX_L1_RULES,
        "rule_chars": total_chars,
        "max_rule_chars": MAX_L1_CHARS,
        "ban_words_count": total_ban,
    }


def build_member_scoped_bundle(
    bundle: DynamicRuleBundle,
    operator_key: str,
    display_name: str = "",
) -> DynamicRuleBundle:
    """为普通成员构建完全隔离的虚拟规则视图：仅含本人规则与个人词表，绝不暴露管理员全局规则或他人规则。"""
    space = bundle.member_rule_spaces.get(operator_key) or MemberRuleSpace(
        operator_key=operator_key,
        display_name=display_name or operator_key,
    )
    return DynamicRuleBundle(
        active_version=bundle.active_version,
        updated_at=space.updated_at,
        updated_by=space.display_name or display_name or operator_key,
        numeric_limits=bundle.numeric_limits.model_copy(deep=True),
        ban_word_lists=space.ban_word_lists.model_copy(deep=True),
        l1_global_rules=[r.model_copy(deep=True) for r in space.rules],
        l2_style_profiles=[
            L2StyleProfile(id=p.id, name=p.name, description=p.description, rules=[])
            for p in bundle.l2_style_profiles
        ],
        l3_personal_rules={operator_key: list(bundle.l3_personal_rules.get(operator_key, []))},
        member_rule_spaces={},
        version_history=[],
    )


def apply_operations_to_member_space(
    bundle: DynamicRuleBundle,
    operator_key: str,
    display_name: str,
    operations: list[RuleOperation],
) -> DynamicRuleBundle:
    """将普通成员的规则操作安全落入该成员自己的隔离空间（绝不改动全站 L1 / L2 / 他人规则）。"""
    next_bundle = bundle.model_copy(deep=True)
    now = _now_iso()
    space = next_bundle.member_rule_spaces.get(operator_key)
    if space is None:
        space = MemberRuleSpace(
            operator_key=operator_key,
            display_name=display_name or operator_key,
            updated_at=now,
        )
        next_bundle.member_rule_spaces[operator_key] = space
    elif display_name:
        space.display_name = display_name

    for op in operations:
        if op.op_type == "add_ban_words":
            list_name = op.ban_list_name or "written_jargon"
            current_words = list(getattr(space.ban_word_lists, list_name))
            for word in op.new_words:
                cleaned = word.strip()
                if cleaned and cleaned not in current_words:
                    current_words.append(cleaned)
            setattr(space.ban_word_lists, list_name, current_words)

        elif op.op_type == "remove_ban_words":
            list_name = op.ban_list_name or "written_jargon"
            to_remove = {w.strip() for w in op.new_words if w.strip()}
            current_words = [w for w in getattr(space.ban_word_lists, list_name) if w not in to_remove]
            setattr(space.ban_word_lists, list_name, current_words)

        elif op.op_type in {"upsert_l1_rule", "upsert_l2_rule", "upsert_l3_rule"}:
            text = op.new_text.strip()
            if not text:
                raise ValueError("规则内容不能为空。")
            tags = _clean_tags(op.tags)
            target_id = op.target_rule_ids[0] if op.target_rule_ids else ""
            existing = next((r for r in space.rules if r.id == target_id), None) if target_id else None
            if existing is not None:
                existing.text = text
                existing.tags = tags
                existing.category = op.category or existing.category
                existing.enabled = True
                existing.updated_at = now
            else:
                new_id = target_id if (target_id and not any(r.id == target_id for r in space.rules)) else _next_rule_id(
                    "M", {r.id for r in space.rules}
                )
                space.rules.append(
                    L1GlobalRule(
                        id=new_id,
                        category=op.category or "style",
                        text=text,
                        tags=tags,
                        enabled=True,
                        updated_at=now,
                    )
                )

        elif op.op_type == "merge_l1_rules":
            text = op.new_text.strip()
            if not text:
                raise ValueError("合并后的规则内容不能为空。")
            existing_ids = {r.id for r in space.rules}
            target_set = set(op.target_rule_ids)
            if not target_set or not target_set.issubset(existing_ids):
                new_id = _next_rule_id("M", existing_ids)
                space.rules.append(
                    L1GlobalRule(id=new_id, category=op.category or "style", text=text, tags=_clean_tags(op.tags), enabled=True, updated_at=now)
                )
            else:
                kept: list[L1GlobalRule] = []
                merged_tags: list[str] = []
                inserted = False
                primary_id = op.target_rule_ids[0]
                for rule in space.rules:
                    if rule.id in target_set:
                        merged_tags.extend(rule.tags)
                        if not inserted:
                            final_tags = _clean_tags(op.tags if op.tags and op.tags != ["all"] else (merged_tags or ["all"]))
                            kept.append(L1GlobalRule(id=primary_id, category=op.category or rule.category, text=text, tags=final_tags, enabled=True, updated_at=now))
                            inserted = True
                    else:
                        kept.append(rule)
                space.rules = kept

        elif op.op_type in {"delete_l1_rule", "delete_l2_rule", "delete_l3_rule"}:
            target_set = set(op.target_rule_ids)
            space.rules = [r for r in space.rules if r.id not in target_set]

        elif op.op_type == "update_limit":
            # 普通成员不允许修改全站数值硬红线，自动转为一条个人写作偏好规则
            if op.new_text.strip():
                new_id = _next_rule_id("M", {r.id for r in space.rules})
                space.rules.append(
                    L1GlobalRule(id=new_id, category="style", text=op.new_text.strip(), tags=["all"], enabled=True, updated_at=now)
                )

    space.updated_at = now
    _validate_member_space_limits(space)
    return next_bundle


class RuleProposalStore:
    """线程安全的规则提案队列存储（.local_data/rule_proposals.json）。"""

    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.getenv("SCRIPTGEN_PROPOSALS_PATH") or ".local_data/rule_proposals.json")
        self._lock = RLock()

    def _read_locked(self) -> list[RuleProposal]:
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8-sig").strip()
        if not text:
            return []
        return [RuleProposal.model_validate(item) for item in json.loads(text)]

    def _write_locked(self, items: list[RuleProposal]) -> None:
        _atomic_write_json(self.path, [item.model_dump() for item in items])

    def create(self, proposal: RuleProposal) -> RuleProposal:
        with self._lock:
            items = self._read_locked()
            items.insert(0, proposal)
            self._write_locked(items[:300])
            return proposal

    def list(self, status: ProposalStatus | None = None) -> list[RuleProposal]:
        with self._lock:
            items = self._read_locked()
            if status:
                items = [item for item in items if item.status == status]
            return items

    def get(self, proposal_id: str) -> RuleProposal | None:
        with self._lock:
            return next((item for item in self._read_locked() if item.proposal_id == proposal_id), None)

    def update_status(
        self,
        proposal_id: str,
        status: ProposalStatus,
        *,
        reviewed_by: str = "",
        review_note: str = "",
    ) -> RuleProposal:
        with self._lock:
            items = self._read_locked()
            target = next((item for item in items if item.proposal_id == proposal_id), None)
            if target is None:
                raise KeyError(f"找不到提案 {proposal_id}")
            target.status = status
            target.reviewed_by = reviewed_by
            target.review_note = review_note
            target.updated_at = _now_iso()
            self._write_locked(items)
            return target
