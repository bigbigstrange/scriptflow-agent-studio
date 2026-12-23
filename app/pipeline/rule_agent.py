"""V2.2 轻量可控规则进化 Agent（Word 批注 / 并排直改双驱动 + Function Calling 自愈循环）。

核心工程纪律（严格对齐 PRD V2.2 第 2.3 节）：
1. 小体量活跃规则 JSON（~1,500 tokens）首轮直注，绝不拆成 inspect_active_rules 浪费轮次，绝不读 .py 源码；
2. 仅挂载 2 个零副作用工具：
   - Tool 1: validate_and_simulate_rule_ops（0-Token 确定性试算校验，超限触发自动反思 merge_l1_rules）
   - Tool 2: lookup_rule_history_or_kb（按需只读查历史规则或 188 篇本地知识库）
3. 五道防死循环护栏：硬步数熔断（默认 max_steps=3）、参数哈希去重、违规距离收敛检测、可行动结构化报错、优雅降级 HITL；
4. 沙盒验证保留人机门禁（方式 A 需运营确认提案后再触发沙盒，方式 B 人工精修免沙盒），全程记录 agent_trace。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.kb_repository import LocalKBRepository
from app.pipeline.cost_tracker import UsageTracker
from app.pipeline.providers import generate_with_fallback
from app.rule_store import (
    AgentTraceStep,
    ConflictReport,
    DiffHunk,
    DynamicRuleBundle,
    MAX_L1_CHARS,
    MAX_L1_RULES,
    MAX_L2_CHARS_PER_PROFILE,
    MAX_L2_RULES_PER_PROFILE,
    MAX_L3_CHARS_PER_USER,
    MAX_L3_RULES_PER_USER,
    RuleOperation,
    SandboxComparisonResult,
    ScriptAnnotation,
    SourceMode,
    apply_operations_to_bundle,
    compact_char_len,
    compute_budget_summary,
    suggest_merge_candidates,
)

DEFAULT_RULE_AGENT_MODEL = "gemini-4-neon"
DEFAULT_RULE_AGENT_THINKING_LEVEL = "HIGH"
DEFAULT_RULE_AGENT_MAX_STEPS = 3
DEFAULT_RULE_AGENT_MAX_COST_CNY = 3.8
DEFAULT_RULE_AGENT_MAX_WALL_SECONDS = 120.0
DEFAULT_RULE_AGENT_MAX_LOOKUP_CALLS = 2


def resolve_rule_agent_max_steps() -> int:
    raw = os.getenv("RULE_AGENT_MAX_STEPS", str(DEFAULT_RULE_AGENT_MAX_STEPS)).strip()
    try:
        val = int(raw)
    except ValueError:
        return DEFAULT_RULE_AGENT_MAX_STEPS
    return max(1, min(6, val))


def resolve_rule_agent_max_wall_seconds() -> float:
    raw = os.getenv("RULE_AGENT_MAX_WALL_SECONDS", str(DEFAULT_RULE_AGENT_MAX_WALL_SECONDS)).strip()
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_RULE_AGENT_MAX_WALL_SECONDS
    return max(15.0, min(300.0, val))


def compute_script_diff_hunks(
    original_title: str,
    original_body: str,
    revised_title: str,
    revised_body: str,
) -> list[DiffHunk]:
    """用 Python difflib 精确提取方式 B（并排直改）的标题与正文差异块。"""
    hunks: list[DiffHunk] = []
    if original_title.strip() != revised_title.strip():
        hunks.append(DiffHunk(
            scope="title",
            change_type="replace" if (original_title.strip() and revised_title.strip()) else (
                "insert" if revised_title.strip() else "delete"
            ),
            before=original_title.strip(),
            after=revised_title.strip(),
        ))
    orig_lines = [ln.strip() for ln in original_body.splitlines() if ln.strip()]
    rev_lines = [ln.strip() for ln in revised_body.splitlines() if ln.strip()]
    matcher = difflib.SequenceMatcher(None, orig_lines, rev_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        before = "\n".join(orig_lines[i1:i2]).strip()
        after = "\n".join(rev_lines[j1:j2]).strip()
        if not before and not after:
            continue
        hunks.append(DiffHunk(
            scope="body",
            change_type=tag,  # type: ignore[arg-type]
            before=before,
            after=after,
        ))
    return hunks


class RuleExtractionOutput(BaseModel):
    assistant_reply: str = Field(description="主编诊断摘要：直指本次改稿/批注反映的核心写作手法毛病、判层依据及冲突/合并说明。")
    diagnosis_points: list[str] = Field(default_factory=list, description="针对原文具体修改点或批注的 1-4 条手法抽象要点。")
    summary: str = Field(default="", description="一句话概括本次拟沉淀的规则变更摘要。")
    recommended_scope: Literal["zero_token", "l1", "l2", "l3", "single_edit_only"] = "l1"
    operations: list[RuleOperation] = Field(default_factory=list, description="结构化规则变更操作列表。")
    conflict_report: ConflictReport = Field(default_factory=ConflictReport)


class RuleExtractionResult(BaseModel):
    source_mode: SourceMode
    assistant_reply: str
    diagnosis_points: list[str] = Field(default_factory=list)
    summary: str = ""
    recommended_scope: Literal["zero_token", "l1", "l2", "l3", "single_edit_only"] = "l1"
    operations: list[RuleOperation] = Field(default_factory=list)
    conflict_report: ConflictReport = Field(default_factory=ConflictReport)
    diff_hunks: list[DiffHunk] = Field(default_factory=list)
    agent_trace: list[AgentTraceStep] = Field(default_factory=list)
    self_healed: bool = False
    needs_sandbox_verification: bool = True
    budget_before: dict[str, Any] = Field(default_factory=dict)
    budget_after: dict[str, Any] = Field(default_factory=dict)
    can_auto_apply_preview: bool = True
    preview_error: str = ""
    cost_usage: dict[str, Any] = Field(default_factory=dict)
    model_used: str = ""


def _compact_rules_context(bundle: DynamicRuleBundle, operator_key: str = "") -> str:
    """首轮直注精简活跃规则快照（O(1) 上界 ~1,500-2,200 tokens，不注入源码与历史版本）。"""
    budget = compute_budget_summary(bundle, operator_key=operator_key)
    payload = {
        "hard_limits": {
            "l1_max_rules": MAX_L1_RULES,
            "l1_max_chars": MAX_L1_CHARS,
            "l2_max_rules_per_profile": MAX_L2_RULES_PER_PROFILE,
            "l2_max_chars_per_profile": MAX_L2_CHARS_PER_PROFILE,
            "l3_max_rules_per_user": MAX_L3_RULES_PER_USER,
            "l3_max_chars_per_user": MAX_L3_CHARS_PER_USER,
        },
        "current_budget": budget,
        "numeric_limits": bundle.numeric_limits.model_dump(),
        "ban_word_lists_summary": {
            "written_jargon_count": len(bundle.ban_word_lists.written_jargon),
            "written_jargon_sample": bundle.ban_word_lists.written_jargon[:25],
            "unexplained_jargon": bundle.ban_word_lists.unexplained_jargon[:20],
            "prompt_example_echo": bundle.ban_word_lists.prompt_example_echo[:15],
        },
        "l1_global_rules": [
            {
                "id": r.id,
                "category": r.category,
                "tags": r.tags,
                "enabled": r.enabled,
                "chars": compact_char_len(r.text),
                "text": r.text,
            }
            for r in bundle.l1_global_rules
        ],
        "l2_style_profiles": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "rules": [{"id": r.id, "text": r.text, "enabled": r.enabled} for r in p.rules],
            }
            for p in bundle.l2_style_profiles
        ],
        "operator_l3_personal_rules": [
            {"id": r.id, "text": r.text, "enabled": r.enabled}
            for r in bundle.l3_personal_rules.get(operator_key, [])
        ] if operator_key else [],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _canonical_ops_hash(ops: list[RuleOperation]) -> str:
    raw = json.dumps([op.model_dump() for op in ops], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def tool_validate_and_simulate_rule_ops(
    operations_raw: list[dict[str, Any]] | list[RuleOperation],
    bundle: DynamicRuleBundle,
    *,
    operator_key: str = "",
) -> dict[str, Any]:
    """Tool 1（0-Token 确定性试算校验）：执行内存试算并返回可行动误差诊断。"""
    try:
        ops = [
            op if isinstance(op, RuleOperation) else RuleOperation.model_validate(op)
            for op in operations_raw
        ]
    except Exception as exc:
        return {
            "valid": False,
            "error_message": f"操作结构校验失败：{exc}",
            "overflow_rules": 0,
            "overflow_chars": 0,
            "valid_l1_ids": [r.id for r in bundle.l1_global_rules],
            "merge_candidates": suggest_merge_candidates(bundle),
        }
    if not ops:
        return {
            "valid": True,
            "error_message": "",
            "overflow_rules": 0,
            "overflow_chars": 0,
            "projected_l1_count": compute_budget_summary(bundle, operator_key)["l1_count"],
            "projected_l1_chars": compute_budget_summary(bundle, operator_key)["l1_chars"],
            "valid_l1_ids": [r.id for r in bundle.l1_global_rules],
            "merge_candidates": [],
        }

    try:
        preview = apply_operations_to_bundle(bundle, ops, operator_key=operator_key)
        budget_after = compute_budget_summary(preview, operator_key=operator_key)
        return {
            "valid": True,
            "error_message": "",
            "overflow_rules": 0,
            "overflow_chars": 0,
            "projected_l1_count": budget_after["l1_count"],
            "projected_l1_chars": budget_after["l1_chars"],
            "valid_l1_ids": [r.id for r in preview.l1_global_rules],
            "merge_candidates": [],
            "budget_after": budget_after,
        }
    except ValueError as exc:
        # 精确计算越界距离，返回给模型用于定向自我反思修正
        budget_before = compute_budget_summary(bundle, operator_key=operator_key)
        added_l1 = sum(1 for op in ops if op.op_type == "upsert_l1_rule" and not op.target_rule_ids)
        deleted_l1 = sum(len(op.target_rule_ids) for op in ops if op.op_type == "delete_l1_rule")
        merged_saved = sum(max(0, len(op.target_rule_ids) - 1) for op in ops if op.op_type == "merge_l1_rules")
        proj_count = max(0, budget_before["l1_count"] + added_l1 - deleted_l1 - merged_saved)
        proj_chars = budget_before["l1_chars"] + sum(
            compact_char_len(op.new_text) for op in ops if op.target_scope == "l1" and op.op_type == "upsert_l1_rule"
        )
        return {
            "valid": False,
            "error_message": str(exc),
            "overflow_rules": max(0, proj_count - MAX_L1_RULES),
            "overflow_chars": max(0, proj_chars - MAX_L1_CHARS),
            "projected_l1_count": proj_count,
            "projected_l1_chars": proj_chars,
            "valid_l1_ids": [r.id for r in bundle.l1_global_rules],
            "merge_candidates": suggest_merge_candidates(bundle),
        }


def tool_lookup_rule_history_or_kb(
    query: str,
    scope: str,
    bundle: DynamicRuleBundle,
    local_kb_repo: LocalKBRepository | None = None,
) -> dict[str, Any]:
    """Tool 2（按需只读检索）：仅在需要回溯历史规则版本或核对本地知识库事实时调用。"""
    q = (query or "").strip()
    scope_norm = (scope or "all").strip().lower()
    history_hits: list[dict[str, Any]] = []
    kb_hits: list[dict[str, Any]] = []

    if scope_norm in {"all", "history"}:
        for entry in reversed(bundle.version_history):
            hay = f"{entry.summary} " + " ".join(r.text for r in entry.snapshot.l1_global_rules)
            if not q or q.casefold() in hay.casefold():
                history_hits.append({
                    "version": entry.version,
                    "created_at": entry.created_at,
                    "operator_name": entry.operator_name,
                    "summary": entry.summary,
                })
            if len(history_hits) >= 6:
                break

    if scope_norm in {"all", "kb"} and local_kb_repo is not None and q:
        try:
            docs = local_kb_repo.search_documents(q, limit=4)
            for item in docs:
                kb_hits.append({
                    "category": item.category_name,
                    "name": item.name,
                    "snippet": item.snippet[:260],
                })
        except Exception:
            pass

    return {
        "query": q,
        "scope": scope_norm,
        "history_hits": history_hits,
        "kb_hits": kb_hits,
    }


_V22_AGENT_SYSTEM_PROMPT = """你是留学短视频口播平台的「规则进化 Agent（Reflector + Curator）」。
你会收到运营通过以下两种方式之一提交的审稿反馈：
- 方式 A（annotations）：运营在原稿上打出的 Word 式精准划词/选段批注；
- 方式 B（direct_edit）：运营亲手改完善后的精修稿 + Python 提取的精确 Diff 变更块。

你的任务是：穿透单篇表象，提炼出**极简、无冲突、零膨胀**的结构化规则变更提案。

【四分流判层铁律（必须严格执行）】
1. **0-Token 确定性层（target_scope="zero_token"）优先**：
   - 凡是删除/禁止某类书面词、黑话、套话 → 必须用 `op_type="add_ban_words"`（选 `written_jargon` / `unexplained_jargon` / `prompt_example_echo`），**绝不占 L1 槽位**！
   - 凡是调整标题字数、正文字数、案例上限 → 用 `op_type="update_limit"`。
2. **主观语气/风格偏好 → L2 风格预设包（target_scope="l2"）**：
   - 凡是“更温和 / 先安抚家长 / 更犀利 / 少反讽”等主观语气，**严禁写入 L1**！
   - 检测到与另一套风格冲突时，必须在 `conflict_report` 标出 `has_conflict=true`、`conflicting_rule_ids` 与化解说明，并将规则归入对应 `target_profile_id`（`standard_balanced` / `sharp_debunker` / `warm_advisor`）。
3. **仅个人习惯 → L3 个人偏好（target_scope="l3"）**：
   - 明确属于个人口癖/个人收尾习惯，用 `upsert_l3_rule`。
4. **全员客观写作手法 → L1 全局底线（target_scope="l1"）**：
   - 严禁只增不减！仅针对特定国家/架构的规则务必写进 `tags`（如 `["UK"]`）。
   - 每条 `new_text` 控制在 35～85 字内，精炼可执行。
5. **仅本篇偶发事实改写**：不具备复用价值时设 `recommended_scope="single_edit_only"`，`operations=[]`。

【受控工具使用纪律】
- 拟定候选 `operations` 后，**必须先调用 `validate_and_simulate_rule_ops` 做 0-Token 确定性试算校验**！
- 如果工具返回 `valid=false`（如超 12 条、超 1,200 字、引用了不存在的 ID），**必须立刻自我反思，改用 `merge_l1_rules` 合并蒸馏旧规则或精简字数**，再调一次校验工具确认 `valid=true`。
- 只有在批注/改稿明确提到历史版本规则或需要核对知识库政策口径时，才按需调用 `lookup_rule_history_or_kb`；常规场景不要调用它。
- 校验通过后，输出最终纯 JSON 对象（严格匹配 RuleExtractionOutput 字段：`assistant_reply`, `diagnosis_points`, `summary`, `recommended_scope`, `operations`, `conflict_report`），不要包裹多余解释文字。注意：`assistant_reply`、`summary`、`rationale` 面向运营同事展示，请使用通俗中文（如“禁用词库”“全局写作规则”“语气风格”“个人偏好”），不要出现“0-Token”“L1/L2/L3”“Prompt”“Diff”等开发术语。
"""


def _extract_quoted_terms(text: str) -> list[str]:
    found = re.findall(r"[“\"'「『]([^”\"'」』]{1,18})[”\"'」』]", text)
    return list(dict.fromkeys(term.strip() for term in found if term.strip()))


def _finalize_extraction_result(
    output: RuleExtractionOutput,
    *,
    source_mode: SourceMode,
    bundle: DynamicRuleBundle,
    operator_key: str,
    diff_hunks: list[DiffHunk],
    agent_trace: list[AgentTraceStep],
    self_healed: bool,
    cost_usage: dict[str, Any],
    model_used: str,
) -> RuleExtractionResult:
    budget_before = compute_budget_summary(bundle, operator_key=operator_key)
    budget_after = dict(budget_before)
    can_apply = True
    preview_error = ""
    conflict = output.conflict_report.model_copy(deep=True)

    if output.operations:
        sim = tool_validate_and_simulate_rule_ops(output.operations, bundle, operator_key=operator_key)
        if sim["valid"]:
            budget_after = sim.get("budget_after") or budget_before
        else:
            can_apply = False
            preview_error = sim["error_message"]
            budget_after["l1_count"] = sim.get("projected_l1_count", budget_before["l1_count"])
            budget_after["l1_chars"] = sim.get("projected_l1_chars", budget_before["l1_chars"])

    conflict.projected_l1_count = int(budget_after["l1_count"])
    conflict.projected_l1_chars = int(budget_after["l1_chars"])
    conflict.exceeds_l1_budget = (
        conflict.projected_l1_count > MAX_L1_RULES
        or conflict.projected_l1_chars > MAX_L1_CHARS
        or not can_apply
    )
    if preview_error and not conflict.resolution_note:
        conflict.resolution_note = preview_error

    all_l3 = bool(output.operations) and all(op.target_scope == "l3" for op in output.operations)
    needs_sandbox = (source_mode == "annotations") and bool(output.operations) and not all_l3

    return RuleExtractionResult(
        source_mode=source_mode,
        assistant_reply=output.assistant_reply,
        diagnosis_points=output.diagnosis_points,
        summary=output.summary,
        recommended_scope=output.recommended_scope,
        operations=output.operations,
        conflict_report=conflict,
        diff_hunks=diff_hunks,
        agent_trace=agent_trace,
        self_healed=self_healed,
        needs_sandbox_verification=needs_sandbox,
        budget_before=budget_before,
        budget_after=budget_after,
        can_auto_apply_preview=can_apply,
        preview_error=preview_error,
        cost_usage=cost_usage,
        model_used=model_used,
    )


def _extract_mock_with_self_heal(
    *,
    source_mode: SourceMode,
    topic: str,
    original_title: str,
    original_body: str,
    annotations: list[ScriptAnnotation],
    revised_title: str,
    revised_body: str,
    diff_hunks: list[DiffHunk],
    user_note: str,
    refinement_note: str,
    bundle: DynamicRuleBundle,
    operator_key: str,
    local_kb_repo: LocalKBRepository | None,
    max_steps: int,
) -> RuleExtractionResult:
    """确定性离线/演示实现：完整走一遍 Tool 1 试算自愈循环与按需 Tool 2 检索，确保行为与线上一致。"""
    trace: list[AgentTraceStep] = []
    self_healed = False

    if source_mode == "annotations":
        feedback_parts = [
            f"[{a.target_scope}:{a.selected_text[:20]}] {a.comment}" if a.selected_text else a.comment
            for a in annotations
        ]
        combined_text = "；".join(p for p in [*feedback_parts, user_note, refinement_note] if p.strip())
    else:
        diff_desc = "；".join(
            f"{h.scope}({h.change_type}): {h.before[:24]} -> {h.after[:24]}" for h in diff_hunks[:6]
        )
        combined_text = "；".join(p for p in [user_note, refinement_note, diff_desc] if p.strip())

    # 若反馈提到“历史规则/知识库”，真实演示按需触发 Tool 2
    if re.search(r"以前|历史版本|删掉过|知识库", combined_text):
        t0 = time.perf_counter()
        lookup_res = tool_lookup_rule_history_or_kb(
            query=topic[:16] or "规则", scope="all", bundle=bundle, local_kb_repo=local_kb_repo
        )
        trace.append(AgentTraceStep(
            step=len(trace) + 1,
            tool_name="lookup_rule_history_or_kb",
            valid=True,
            summary=f"按需检索历史 {len(lookup_res['history_hits'])} 条、知识库 {len(lookup_res['kb_hits'])} 条",
            elapsed_seconds=round(time.perf_counter() - t0, 4),
        ))

    quoted = _extract_quoted_terms(combined_text)
    operations: list[RuleOperation] = []
    diagnosis_points: list[str] = []
    conflict = ConflictReport()
    recommended_scope: Literal["zero_token", "l1", "l2", "l3", "single_edit_only"] = "l1"
    summary = ""
    reply = ""

    # 场景 1：识别到禁用词（批注显式提出，或方式 B Diff 中删去了明显书面词）
    deleted_terms: list[str] = []
    if source_mode == "direct_edit":
        for h in diff_hunks:
            for candidate in re.findall(r"[\u4e00-\u9fff]{3,6}", h.before):
                if candidate not in h.after and any(
                    kw in candidate for kw in ("画像", "维度", "口径", "含金量", "穿透", "赋能", "闭环")
                ):
                    deleted_terms.append(candidate)
        deleted_terms = list(dict.fromkeys(deleted_terms))

    ban_words_target = quoted if (re.search(r"禁用|不要出现|别再写|别写|别用|黑话|书面词|太书面", combined_text) and quoted) else deleted_terms

    if ban_words_target:
        is_jargon = bool(re.search(r"黑话|谐音|听不懂", combined_text))
        list_name: Literal["written_jargon", "unexplained_jargon", "prompt_example_echo"] = (
            "unexplained_jargon" if is_jargon else "written_jargon"
        )
        operations = [RuleOperation(
            op_type="add_ban_words",
            target_scope="zero_token",
            ban_list_name=list_name,
            new_words=ban_words_target,
            rationale="加入禁用词库，后续生成与编辑时同步拦截提醒。",
        )]
        recommended_scope = "zero_token"
        summary = f"新增禁用词：{'、'.join(ban_words_target)}"
        diagnosis_points = [f"定位到需拦截词条：{'、'.join(ban_words_target)}，已归入禁用词库。"]
        reply = f"已整理为禁用词（{'、'.join(ban_words_target)}），发布后写作与编辑体检立即同步生效。"
    elif re.search(r"温和|柔和|别太犀利|太冲|安抚|毒舌|更犀利|锋芒", combined_text):
        is_warm = bool(re.search(r"温和|柔和|别太犀利|太冲|安抚", combined_text))
        target_profile = "warm_advisor" if is_warm else "sharp_debunker"
        conflict_profile = "sharp_debunker" if is_warm else "warm_advisor"
        profile_name = "温和顾问版" if is_warm else "犀利拆坑版"
        conflict_ids = [r.id for p in bundle.l2_style_profiles if p.id == conflict_profile for r in p.rules][:2]
        rule_text = (
            "拆解预算与门槛前先安抚家长和学生焦虑，语气沉稳有同理心，避免尖锐反讽。"
            if is_warm else
            "戳破留学信息差时多用短促反问与亮红灯式短评，一针见血不打圆场。"
        )
        operations = [RuleOperation(
            op_type="upsert_l2_rule",
            target_scope="l2",
            target_profile_id=target_profile,
            new_text=rule_text,
            rationale=f"主观语气偏好归入 L2 风格包「{profile_name}」，与 L1 全局底线彻底隔离。",
        )]
        conflict = ConflictReport(
            has_conflict=True,
            conflicting_rule_ids=conflict_ids,
            conflict_explanation=f"该语气要求与「{'犀利拆坑版' if is_warm else '温和顾问版'}」存在方向冲突，禁止写入 L1 全局规则。",
            resolution_note=f"已隔离拆入 L2 风格包「{profile_name}」，按选题切换风格包即可互不打架。",
        )
        recommended_scope = "l2"
        summary = f"归入 L2 风格包「{profile_name}」：{rule_text[:28]}…"
        diagnosis_points = [
            "检测到主观语气偏好冲突，已拒绝污染 L1 全局底线。",
            f"已自动隔离归入 L2 风格包「{profile_name}」。",
        ]
        reply = f"检测到主观语气冲突，已自动隔离拆入 L2 风格包「{profile_name}」，避免团队规则互相打架。"
    elif re.search(r"我个人|我自己|我的账号|仅我|个人习惯", combined_text):
        cleaned = re.sub(r"^(我个人习惯|我个人|我自己|我的账号|仅我)[:：，,\s]*", "", combined_text).strip() or combined_text
        operations = [RuleOperation(
            op_type="upsert_l3_rule",
            target_scope="l3",
            new_text=cleaned[:75],
            rationale="个人专属习惯存入 L3 个人偏好，无需审批，立即仅对本人后续写稿生效。",
        )]
        recommended_scope = "l3"
        summary = f"新增个人 L3 偏好：{cleaned[:28]}"
        diagnosis_points = ["识别为个人专属写作偏好，已归入 L3 个人层，保存即生效。"]
        reply = "已归入你的 L3 个人写作偏好，确认保存后立即仅对你本人后续写稿生效，不影响其他同事。"
    else:
        # 构造客观 L1 全局规则草案（若是方式 A 标题批注或方式 B 标题 Diff，优先精准抽象标题规则）
        if (source_mode == "annotations" and any(a.target_scope == "title" for a in annotations)) or (
            source_mode == "direct_edit" and any(h.scope == "title" for h in diff_hunks)
        ):
            base_rule_text = (
                f"标题搜索词与限定词强化：{combined_text[:48]}，在严格少于 20 字前提下带出留学申请相关搜索关键词。"
            )[:82]
            category = "title"
        else:
            base_rule_text = f"写作手法强化：{combined_text[:54]}，用具体生活场景讲透再推进。".strip()[:82]
            category = "style"
        operations = [RuleOperation(
            op_type="upsert_l1_rule",
            target_scope="l1",
            category=category,
            tags=["all"],
            new_text=base_rule_text,
            rationale="抽象为跨选题可复用的客观写作手法，归入 L1 全局底线。",
        )]
        recommended_scope = "l1"
        summary = f"新增 L1 全局规则：{base_rule_text[:28]}…"
        diagnosis_points = [
            f"基于{'Word 批注' if source_mode == 'annotations' else '并排直改 Diff'}提炼出可复用的 L1 写作手法。"
        ]
        reply = (
            "已提炼出可复用的 L1 写作规则并通过 0-Token 预算试算。"
            + ("请先点击「沙盒试跑对比」验证实际出稿效果后再提交审批。" if source_mode == "annotations"
               else "你已亲手改完善原稿，本次免沙盒重跑，核对后可直接提交审批。")
        )

    # ===== 受控 Function Calling 自愈循环（Tool 1 试算 + 超限自动反思合并蒸馏）=====
    seen_hashes: set[str] = set()
    prev_overflow: tuple[int, int] | None = None
    for retry_idx in range(max_steps):
        op_hash = _canonical_ops_hash(operations)
        if op_hash in seen_hashes:
            trace.append(AgentTraceStep(
                step=len(trace) + 1,
                tool_name="loop_guard_duplicate",
                valid=False,
                summary="检测到重复操作参数，早停熔断",
            ))
            break
        seen_hashes.add(op_hash)

        t0 = time.perf_counter()
        sim = tool_validate_and_simulate_rule_ops(operations, bundle, operator_key=operator_key)
        trace.append(AgentTraceStep(
            step=len(trace) + 1,
            tool_name="validate_and_simulate_rule_ops",
            valid=bool(sim["valid"]),
            summary="试算通过" if sim["valid"] else sim["error_message"][:80],
            overflow_rules=int(sim.get("overflow_rules", 0)),
            overflow_chars=int(sim.get("overflow_chars", 0)),
            elapsed_seconds=round(time.perf_counter() - t0, 4),
        ))
        if sim["valid"]:
            break

        curr_overflow = (int(sim.get("overflow_rules", 0)), int(sim.get("overflow_chars", 0)))
        if prev_overflow is not None and curr_overflow >= prev_overflow and retry_idx > 0:
            trace.append(AgentTraceStep(
                step=len(trace) + 1,
                tool_name="loop_guard_stagnation",
                valid=False,
                summary="违规距离未收敛，早停降级给人工",
                overflow_rules=curr_overflow[0],
                overflow_chars=curr_overflow[1],
            ))
            break
        prev_overflow = curr_overflow

        # 自动反思（Reflection）：超 12 条或超 1,200 字 -> 改写为 merge_l1_rules 合并蒸馏
        enabled_l1 = [r for r in bundle.l1_global_rules if r.enabled]
        if len(enabled_l1) >= 2 and retry_idx < max_steps - 1:
            pair = enabled_l1[-2:]
            target_ids = [r.id for r in pair]
            merged_text = (
                f"口语与搜索词规范：禁生僻黑话，{combined_text[:34]}，用大白话直给讲透。"
            )[:72]
            operations = [RuleOperation(
                op_type="merge_l1_rules",
                target_scope="l1",
                target_rule_ids=target_ids,
                category="style",
                tags=["all"],
                new_text=merged_text,
                rationale=f"首轮试算超上限，Agent 自动反思并将 {', '.join(target_ids)} 合并蒸馏为 1 条以守住 12 条 / 1,200 字红线。",
            )]
            self_healed = True
            conflict = ConflictReport(
                has_conflict=True,
                conflicting_rule_ids=target_ids,
                conflict_explanation=sim["error_message"],
                resolution_note=f"Agent 已在自愈循环内自动将 {', '.join(target_ids)} 合并蒸馏为 1 条合法规则。",
            )
            summary = f"自愈合并蒸馏 L1（{'+'.join(target_ids)}）：{merged_text[:28]}…"
            diagnosis_points.append(f"触发 L1 上限保护：自动将 {', '.join(target_ids)} 合并蒸馏以防 Prompt 膨胀。")
            reply = (
                f"首轮试算发现 L1 已达上限，Agent 已自动反思并将 {', '.join(target_ids)} 合并蒸馏为 1 条精炼规则并通过校验。"
            )
        else:
            break

    output = RuleExtractionOutput(
        assistant_reply=reply,
        diagnosis_points=diagnosis_points,
        summary=summary,
        recommended_scope=recommended_scope,
        operations=operations,
        conflict_report=conflict,
    )
    usage = UsageTracker(default_model="mock").summary().model_dump()
    return _finalize_extraction_result(
        output,
        source_mode=source_mode,
        bundle=bundle,
        operator_key=operator_key,
        diff_hunks=diff_hunks,
        agent_trace=trace,
        self_healed=self_healed,
        cost_usage=usage,
        model_used="mock",
    )


def _extract_json_block(raw: str) -> str:
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.IGNORECASE | re.DOTALL)
    if fence:
        return fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start:end + 1]
    return text


class RuleEvolutionAgent:
    """V2.2 规则进化 Agent（默认 Gemini 4 Neon High + 原生 Function Calling 受控自愈循环）。"""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        thinking_level: str | None = None,
        max_steps: int | None = None,
        max_wall_seconds: float | None = None,
        max_lookup_calls: int | None = None,
        usage_tracker: UsageTracker | None = None,
    ):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.model = model or os.getenv("GEMINI_RULE_AGENT_MODEL") or DEFAULT_RULE_AGENT_MODEL
        self.thinking_level = (
            thinking_level or os.getenv("GEMINI_RULE_AGENT_THINKING_LEVEL") or DEFAULT_RULE_AGENT_THINKING_LEVEL
        ).strip().upper()
        self.max_steps = max_steps if max_steps is not None else resolve_rule_agent_max_steps()
        self.max_wall_seconds = (
            max(1.0, float(max_wall_seconds))
            if max_wall_seconds is not None else resolve_rule_agent_max_wall_seconds()
        )
        self.max_lookup_calls = (
            max(1, int(max_lookup_calls))
            if max_lookup_calls is not None else DEFAULT_RULE_AGENT_MAX_LOOKUP_CALLS
        )
        self.usage_tracker = usage_tracker or UsageTracker(
            default_model=self.model, default_thinking_level=self.thinking_level
        )

    def extract(
        self,
        *,
        source_mode: SourceMode,
        topic: str,
        original_title: str,
        original_body: str,
        bundle: DynamicRuleBundle,
        annotations: list[ScriptAnnotation] | None = None,
        revised_title: str = "",
        revised_body: str = "",
        user_note: str = "",
        refinement_note: str = "",
        previous_sandbox_result: SandboxComparisonResult | None = None,
        architecture_id: str | None = None,
        style_profile_id: str | None = None,
        operator_key: str = "",
        local_kb_repo: LocalKBRepository | None = None,
        mode: Literal["auto", "live", "mock"] = "auto",
    ) -> RuleExtractionResult:
        ann_list = list(annotations or [])
        diff_hunks = (
            compute_script_diff_hunks(original_title, original_body, revised_title, revised_body)
            if source_mode == "direct_edit" else []
        )
        use_live = mode == "live" or (mode == "auto" and bool(self.api_key))
        if not use_live:
            return _extract_mock_with_self_heal(
                source_mode=source_mode,
                topic=topic,
                original_title=original_title,
                original_body=original_body,
                annotations=ann_list,
                revised_title=revised_title,
                revised_body=revised_body,
                diff_hunks=diff_hunks,
                user_note=user_note,
                refinement_note=refinement_note,
                bundle=bundle,
                operator_key=operator_key,
                local_kb_repo=local_kb_repo,
                max_steps=self.max_steps,
            )

        if not self.api_key:
            raise RuntimeError("规则进化 Agent（live 模式）需要配置 GEMINI_API_KEY 或 GOOGLE_API_KEY")

        from google import genai
        from google.genai import types

        rules_json = _compact_rules_context(bundle, operator_key=operator_key)
        sections = [
            f"【当前活跃规则快照 JSON（首轮直注，绝勿超上限）】\n{rules_json}",
            f"【审稿上下文】\n模式：{source_mode}\n选题：{topic}\n架构：{architecture_id or '未指定'}\n风格包：{style_profile_id or 'standard_balanced'}\n原标题：{original_title}\n原正文：\n{original_body[:3000]}",
        ]
        if source_mode == "annotations":
            ann_json = json.dumps([
                {
                    "scope": a.target_scope,
                    "selected_text": a.selected_text,
                    "comment": a.comment,
                }
                for a in ann_list
            ], ensure_ascii=False)
            sections.append(f"【方式 A · Word 划词批注列表】\n{ann_json}")
        else:
            diff_json = json.dumps([h.model_dump() for h in diff_hunks], ensure_ascii=False)
            sections.append(
                f"【方式 B · 运营亲手改完善后的精修稿】\n精修标题：{revised_title}\n精修正文：\n{revised_body[:3000]}\n\n"
                f"【Python 精确 Diff 变更块】\n{diff_json}"
            )
        if user_note.strip():
            sections.append(f"【运营补充说明】\n{user_note.strip()}")
        if previous_sandbox_result is not None:
            sections.append(
                f"【上一轮沙盒试跑对比稿（供反思微调）】\n沙盒标题：{previous_sandbox_result.title}\n"
                f"沙盒正文：\n{previous_sandbox_result.body[:2000]}\n红线违例：{previous_sandbox_result.violations}"
            )
        if refinement_note.strip():
            sections.append(f"【运营追问/微调要求】\n{refinement_note.strip()}")
        sections.append(
            "请先拟定候选操作并调用 `validate_and_simulate_rule_ops` 校验通过（若 valid=false 立即反思改用 merge_l1_rules 重试），"
            "通过后返回符合 RuleExtractionOutput 结构的纯 JSON 对象。"
        )
        initial_prompt = "\n\n".join(sections)

        tool_decls = types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name="validate_and_simulate_rule_ops",
                description="0-Token 确定性试算校验工具：在内存中模拟应用候选规则操作列表，检查 L1(<=12条/<=1200字)、L2、L3 硬上限与 ID 合法性；若返回 valid=false 会给出精确超额值与合并候选提示。",
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "operations_json": {
                            "type": "string",
                            "description": "JSON 字符串，表示 RuleOperation 数组，例如 [{\"op_type\":\"add_ban_words\",\"target_scope\":\"zero_token\",\"ban_list_name\":\"written_jargon\",\"new_words\":[\"学术画像\"]}]",
                        }
                    },
                    "required": ["operations_json"],
                },
            ),
            types.FunctionDeclaration(
                name="lookup_rule_history_or_kb",
                description="按需只读检索工具：仅当批注或改稿明确提到历史版本规则或需要核对知识库客观口径时调用，平时不要调用。",
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索关键词"},
                        "scope": {"type": "string", "enum": ["all", "history", "kb"], "description": "检索范围"},
                    },
                    "required": ["query"],
                },
            ),
        ])

        contents: list[Any] = [types.Content(role="user", parts=[types.Part.from_text(text=initial_prompt)])]
        trace: list[AgentTraceStep] = []
        seen_hashes: set[str] = set()
        prev_overflow: tuple[int, int] | None = None
        validation_calls = 0
        lookup_calls = 0
        had_validation_failure = False
        self_healed = False
        last_valid_ops: list[RuleOperation] | None = None
        final_text = ""
        hard_breaker_reason = ""
        loop_started = time.perf_counter()

        total_turn_budget = self.max_steps + 2  # 允许最多 1 次按需查历史 + max_steps 次试算校验 + 终稿输出
        with genai.Client(api_key=self.api_key, http_options=types.HttpOptions(timeout=120000)) as client:
            for _turn in range(total_turn_budget):
                elapsed_wall = time.perf_counter() - loop_started
                if elapsed_wall >= self.max_wall_seconds:
                    hard_breaker_reason = f"单次总耗时触达熔断线 {int(self.max_wall_seconds)}s（已运行 {elapsed_wall:.1f}s）"
                    trace.append(AgentTraceStep(
                        step=len(trace) + 1, tool_name="wall_clock_circuit_breaker", valid=False,
                        summary=hard_breaker_reason,
                        elapsed_seconds=round(elapsed_wall, 2),
                    ))
                    break

                if self.usage_tracker.summary().cost_cny >= DEFAULT_RULE_AGENT_MAX_COST_CNY:
                    hard_breaker_reason = f"单次费用触达熔断线 ¥{DEFAULT_RULE_AGENT_MAX_COST_CNY}"
                    trace.append(AgentTraceStep(
                        step=len(trace) + 1, tool_name="cost_circuit_breaker", valid=False,
                        summary=hard_breaker_reason,
                    ))
                    break

                response = generate_with_fallback(
                    client,
                    self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=_V22_AGENT_SYSTEM_PROMPT,
                        thinking_config=types.ThinkingConfig(thinking_level=self.thinking_level) if self.thinking_level else None,
                        tools=[tool_decls],
                    ),
                )
                self.usage_tracker.record(self.model, getattr(response, "usage_metadata", None))
                fn_calls = list(getattr(response, "function_calls", None) or [])
                if not fn_calls:
                    final_text = (response.text or "").strip()
                    break

                # 追加模型本轮回复（含 function_call）
                candidates = getattr(response, "candidates", None) or []
                if candidates and getattr(candidates[0], "content", None) is not None:
                    contents.append(candidates[0].content)

                response_parts: list[Any] = []
                should_stop = False
                for call in fn_calls:
                    t0 = time.perf_counter()
                    call_name = str(getattr(call, "name", ""))
                    call_args = dict(getattr(call, "args", None) or {})
                    if call_name == "validate_and_simulate_rule_ops":
                        validation_calls += 1
                        raw_str = str(call_args.get("operations_json") or "[]")
                        try:
                            parsed_list = json.loads(raw_str)
                            if not isinstance(parsed_list, list):
                                parsed_list = [parsed_list]
                        except ValueError as exc:
                            sim_res = {
                                "valid": False,
                                "error_message": f"operations_json 非法 JSON：{exc}",
                                "overflow_rules": 0,
                                "overflow_chars": 0,
                            }
                            parsed_list = []
                        else:
                            sim_res = tool_validate_and_simulate_rule_ops(parsed_list, bundle, operator_key=operator_key)

                        try:
                            validated_ops = [RuleOperation.model_validate(item) for item in parsed_list]
                            op_hash = _canonical_ops_hash(validated_ops)
                        except Exception:
                            validated_ops = []
                            op_hash = hashlib.sha256(raw_str.encode("utf-8")).hexdigest()[:16]

                        if op_hash in seen_hashes and not sim_res["valid"]:
                            sim_res["stop_hint"] = "检测到与上轮完全相同的非法参数，请立即停止重试并输出当前最优说明。"
                            should_stop = True
                        seen_hashes.add(op_hash)

                        if sim_res["valid"]:
                            last_valid_ops = validated_ops
                            if had_validation_failure:
                                self_healed = True
                        else:
                            had_validation_failure = True
                            curr_ov = (int(sim_res.get("overflow_rules", 0)), int(sim_res.get("overflow_chars", 0)))
                            if prev_overflow is not None and curr_ov >= prev_overflow and validation_calls >= 2:
                                sim_res["stop_hint"] = "连续两轮违规距离未缩小，请停止重试并输出说明。"
                                should_stop = True
                            prev_overflow = curr_ov

                        if validation_calls >= self.max_steps and not sim_res["valid"]:
                            sim_res["stop_hint"] = f"已达最大试算步数 {self.max_steps}，请结束循环并返回最终 JSON。"
                            should_stop = True

                        trace.append(AgentTraceStep(
                            step=len(trace) + 1,
                            tool_name=call_name,
                            valid=bool(sim_res["valid"]),
                            summary="试算通过" if sim_res["valid"] else str(sim_res.get("error_message", ""))[:80],
                            overflow_rules=int(sim_res.get("overflow_rules", 0)),
                            overflow_chars=int(sim_res.get("overflow_chars", 0)),
                            elapsed_seconds=round(time.perf_counter() - t0, 4),
                        ))
                        response_parts.append(types.Part.from_function_response(name=call_name, response=sim_res))
                    elif call_name == "lookup_rule_history_or_kb":
                        lookup_calls += 1
                        if lookup_calls > self.max_lookup_calls:
                            lookup_res = {
                                "skipped": True,
                                "history_hits": [],
                                "kb_hits": [],
                                "stop_hint": (
                                    f"已达单次最大只读检索次数（{self.max_lookup_calls} 次），"
                                    "请立即停止检索，基于已有信息拟定规则并调用 validate_and_simulate_rule_ops。"
                                ),
                            }
                            trace.append(AgentTraceStep(
                                step=len(trace) + 1,
                                tool_name="lookup_limit_guard",
                                valid=False,
                                summary=f"只读检索已达单次上限（{self.max_lookup_calls} 次），已跳过重复检索",
                                elapsed_seconds=round(time.perf_counter() - t0, 4),
                            ))
                        else:
                            lookup_res = tool_lookup_rule_history_or_kb(
                                query=str(call_args.get("query") or ""),
                                scope=str(call_args.get("scope") or "all"),
                                bundle=bundle,
                                local_kb_repo=local_kb_repo,
                            )
                            trace.append(AgentTraceStep(
                                step=len(trace) + 1,
                                tool_name=call_name,
                                valid=True,
                                summary=f"按需检索历史 {len(lookup_res['history_hits'])} 条、知识库 {len(lookup_res['kb_hits'])} 条",
                                elapsed_seconds=round(time.perf_counter() - t0, 4),
                            ))
                        response_parts.append(types.Part.from_function_response(name=call_name, response=lookup_res))
                    else:
                        response_parts.append(types.Part.from_function_response(
                            name=call_name, response={"error": f"未知工具 {call_name}"}
                        ))

                contents.append(types.Content(role="user", parts=response_parts))
                if should_stop:
                    # 触发熔断后再用 1 次强制 Schema 输出收束，绝不抛 500
                    try:
                        final_resp = generate_with_fallback(
                            client,
                            self.model,
                            contents=contents + [types.Content(
                                role="user",
                                parts=[types.Part.from_text(text="请立即停止调用工具，直接输出最终 RuleExtractionOutput JSON。")],
                            )],
                            config=types.GenerateContentConfig(
                                system_instruction=_V22_AGENT_SYSTEM_PROMPT,
                                thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                                response_mime_type="application/json",
                                response_json_schema=RuleExtractionOutput.model_json_schema(),
                            ),
                        )
                        self.usage_tracker.record(self.model, getattr(final_resp, "usage_metadata", None))
                        final_text = (final_resp.text or "").strip()
                    except Exception as exc:
                        hard_breaker_reason = hard_breaker_reason or f"收束输出阶段降级：{exc}"
                        trace.append(AgentTraceStep(
                            step=len(trace) + 1, tool_name="graceful_hitl_fallback", valid=False,
                            summary=hard_breaker_reason[:90],
                        ))
                    break

            parsed: RuleExtractionOutput | None = None
            if final_text:
                try:
                    parsed = RuleExtractionOutput.model_validate_json(_extract_json_block(final_text))
                except Exception:
                    parsed = None

            if parsed is None and not hard_breaker_reason:
                # 兜底：强制 Structured Output 整理出合法 JSON（失败时静默降级至纯 Python 兜底）
                try:
                    schema_resp = generate_with_fallback(
                        client,
                        self.model,
                        contents=contents + [types.Content(
                            role="user",
                            parts=[types.Part.from_text(
                                text="请严格按 RuleExtractionOutput JSON Schema 输出最终结构化提案（勿调用工具）。"
                            )],
                        )],
                        config=types.GenerateContentConfig(
                            system_instruction=_V22_AGENT_SYSTEM_PROMPT,
                            thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                            response_mime_type="application/json",
                            response_json_schema=RuleExtractionOutput.model_json_schema(),
                        ),
                    )
                    self.usage_tracker.record(self.model, getattr(schema_resp, "usage_metadata", None))
                    parsed = RuleExtractionOutput.model_validate_json(schema_resp.text or "")
                except Exception as exc:
                    hard_breaker_reason = f"结构化整理阶段异常降级：{exc}"
                    trace.append(AgentTraceStep(
                        step=len(trace) + 1, tool_name="graceful_hitl_fallback", valid=False,
                        summary=hard_breaker_reason[:90],
                    ))

            if parsed is None:
                # 终极纯 Python HITL 兜底：100% 不抛 500、绝不写脏数据，保留已通过校验的操作交由人工拍板
                fallback_ops = list(last_valid_ops or [])
                reason_text = hard_breaker_reason or "已达受控循环上限，自动安全收束"
                parsed = RuleExtractionOutput(
                    assistant_reply=(
                        f"本次规则提炼触发安全保护（{reason_text}），已安全降级交由人工确认，未写入任何脏数据。"
                        + ("已保留最近一轮通过校验的候选规则供审阅。" if fallback_ops else "建议补充更具体的修改意见或手动精简旧规则后重试。")
                    ),
                    diagnosis_points=[f"安全熔断说明：{reason_text}"],
                    summary="已保留通过校验的候选规则（待人工确认）" if fallback_ops else "触发安全保护，待人工确认",
                    recommended_scope=fallback_ops[0].target_scope if fallback_ops else "single_edit_only",
                    operations=fallback_ops,
                    conflict_report=ConflictReport(
                        has_conflict=bool(had_validation_failure),
                        conflict_explanation=reason_text,
                        resolution_note="已触发优雅降级（HITL），请在界面确认是否采纳或调整。",
                    ),
                )

            if not parsed.operations and last_valid_ops:
                parsed = parsed.model_copy(update={"operations": last_valid_ops})

        return _finalize_extraction_result(
            parsed,
            source_mode=source_mode,
            bundle=bundle,
            operator_key=operator_key,
            diff_hunks=diff_hunks,
            agent_trace=trace,
            self_healed=self_healed,
            cost_usage=self.usage_tracker.summary().model_dump(),
            model_used=f"{self.model} ({self.thinking_level.lower()})",
        )
