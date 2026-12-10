from __future__ import annotations

from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


StepAction = Literal["create_file", "modify_file", "delete_file", "run_command"]


class PlanStep(BaseModel):
    step_no: int = Field(..., ge=1, description="从 1 开始连续递增的步骤编号")
    action: StepAction = Field(..., description="受控原子动作枚举")
    target: str = Field(
        ...,
        min_length=1,
        description="相对仓库根目录的文件路径（run_command 时填工作目录或命令作用域，如 '.'）",
    )
    anchor: str | None = Field(
        default=None,
        description="modify_file 时必填：函数/类名或至少 2-3 行精确上下文代码片段，禁止仅写行号；create_file 可为 null",
    )
    instruction: str = Field(
        ...,
        min_length=5,
        description="精确且无歧义的执行指令，禁止发散；create_file 必须写明导出符号/字段契约",
    )
    verification: str = Field(
        ...,
        min_length=2,
        description="本步完成后必须执行的验收命令或断言（如 pytest / python -c 断言）",
    )
    fail_condition: str = Field(
        ...,
        min_length=3,
        description="失败停机条件；一旦命中立刻停止并上报 DEVIATION",
    )

    @model_validator(mode="after")
    def validate_anchor_for_modify(self) -> "PlanStep":
        if self.action == "modify_file" and (not self.anchor or not self.anchor.strip()):
            raise ValueError("action='modify_file' 时 anchor 不能为空，必须绑定到符号或精确上下文片段")
        return self


class TaskPlan(BaseModel):
    task_id: str = Field(..., min_length=2, description="唯一任务编号，例如 TASK-001")
    overall_goal: str = Field(..., min_length=5, description="一句话目标，不允许执行器扩展")
    constraints: list[str] = Field(
        default_factory=list,
        description="必须遵守的硬性约束（不许修改的文件、沿用的结构等）",
    )
    steps: list[PlanStep] = Field(..., min_length=1, max_length=12, description="按顺序执行的原子步骤（建议 3-6 步）")
    definition_of_done: str = Field(..., min_length=5, description="全局完成定义，全部验收通过才算完成")
    forbidden_actions: list[str] = Field(
        default_factory=lambda: ["新增计划外功能", "修改未列入 target 的文件", "重构无关模块"],
        description="严禁执行的操作清单",
    )

    @model_validator(mode="after")
    def validate_step_numbers(self) -> "TaskPlan":
        expected = list(range(1, len(self.steps) + 1))
        actual = [s.step_no for s in self.steps]
        if actual != expected:
            raise ValueError(f"steps.step_no 必须从 1 连续递增，预期 {expected}，实际 {actual}")
        return self

    def allowed_file_targets(self) -> set[str]:
        """Return normalized repo-relative paths that this plan is allowed to touch."""
        targets: set[str] = set()
        for step in self.steps:
            if step.action in ("create_file", "modify_file", "delete_file"):
                normalized = step.target.replace("\\", "/")
                while normalized.startswith("./"):
                    normalized = normalized[2:]
                targets.add(normalized)
        return targets

    def has_high_risk_actions(self) -> list[str]:
        """Detect destructive actions that require explicit human confirmation."""
        warnings: list[str] = []
        for step in self.steps:
            if step.action == "delete_file":
                warnings.append(f"Step {step.step_no}: 删除文件 {step.target}")
            lower_instr = f"{step.instruction} {step.verification}".lower()
            for kw in ("drop table", "rm -rf", "remove-item", "reset --hard", "migrate"):
                if kw in lower_instr:
                    warnings.append(f"Step {step.step_no}: 包含高危关键词 '{kw}'")
        return warnings


class PlannerResponse(BaseModel):
    """Top-level response from Gemini Planner (supports need_more_context loop)."""

    status: Literal["plan", "need_more_context"] = Field(
        ...,
        description="上下文足够时返回 'plan'；缺失关键信息时返回 'need_more_context' 严禁脑补",
    )
    plan: TaskPlan | None = Field(default=None, description="当 status='plan' 时必填")
    requested_files: list[str] = Field(
        default_factory=list,
        description="当 status='need_more_context' 时，列出需要桥接脚本补读的相对文件路径",
    )
    missing_info_questions: list[str] = Field(
        default_factory=list,
        description="当 status='need_more_context' 且不是缺文件而是缺业务决策时，列出具体问题",
    )
    rationale: str = Field(..., min_length=2, description="规划理由或缺失上下文说明")

    @model_validator(mode="after")
    def validate_status_payload(self) -> "PlannerResponse":
        if self.status == "plan" and self.plan is None:
            raise ValueError("status='plan' 时必须提供 plan")
        if self.status == "need_more_context" and not (self.requested_files or self.missing_info_questions):
            raise ValueError("status='need_more_context' 时必须至少提供 requested_files 或 missing_info_questions")
        return self


class PreCheckReport(BaseModel):
    """Layer 1 alignment: Gemini self-review before handing plan to Codex."""

    approved: bool = Field(..., description="计划是否通过前置自检（无模糊指令、无缺失锚点、可独立验收）")
    risk_points: list[str] = Field(default_factory=list, description="识别出的潜在风险点")
    blocking_issues: list[str] = Field(default_factory=list, description="必须修正后才能下发给 Codex 的阻塞问题")
    revised_plan: TaskPlan | None = Field(
        default=None,
        description="若发现阻塞问题，可直接输出修正后的完整 TaskPlan",
    )


class StepExecutionResult(BaseModel):
    step_no: int = Field(..., ge=1)
    status: Literal["DONE", "DEVIATION", "SKIPPED"]
    files_touched: list[str] = Field(default_factory=list)
    verification_command: str
    verification_exit_code: int
    verification_output: str
    notes: str


class CodexExecutionReport(BaseModel):
    """Structured output returned by Codex CLI via --output-schema."""

    task_id: str
    overall_status: Literal["DONE", "DEVIATION"]
    step_results: list[StepExecutionResult]
    deviation_reason: str
    expected_vs_actual: str
    summary: str


class VerificationCommandResult(BaseModel):
    step_no: int
    command: str
    exit_code: int
    stdout: str
    stderr: str
    passed: bool


class ScopeAuditReport(BaseModel):
    """Layer 2 hard deterministic guard executed by Python (zero LLM trust)."""

    planned_files: list[str]
    actual_changed_files: list[str]
    out_of_scope_files: list[str]
    missing_planned_files: list[str]
    scope_passed: bool
    git_diff: str
    local_verifications: list[VerificationCommandResult]
    all_verifications_passed: bool

    @property
    def hard_passed(self) -> bool:
        return self.scope_passed and self.all_verifications_passed


class PostReviewVerdict(BaseModel):
    """Layer 3 alignment: Gemini final equivalence judgment against objective evidence."""

    verdict: Literal["PASS", "REPLAN_DELTA", "ESCALATE_TO_HUMAN"] = Field(
        ...,
        description="PASS=全部符合验收；REPLAN_DELTA=可由新补丁计划修复；ESCALATE_TO_HUMAN=需人工拍板",
    )
    alignment_score: int = Field(..., ge=0, le=100, description="执行结果与原计划的一致度评分")
    deviations: list[str] = Field(default_factory=list, description="客观存在的偏差清单")
    next_action_summary: str = Field(..., min_length=2, description="下一步处理说明或人工决策建议")
    delta_plan: TaskPlan | None = Field(
        default=None,
        description="仅当 verdict='REPLAN_DELTA' 时提供用于修复偏差的增量计划",
    )

    @model_validator(mode="after")
    def validate_delta_plan(self) -> "PostReviewVerdict":
        if self.verdict == "REPLAN_DELTA" and self.delta_plan is None:
            raise ValueError("verdict='REPLAN_DELTA' 时必须提供 delta_plan")
        return self


def to_openai_strict_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """
    Convert a Pydantic model JSON schema into OpenAI/Codex --output-schema strict format:
    every object node must set additionalProperties=False and require all declared properties.
    """
    schema = deepcopy(model_cls.model_json_schema())

    def _enforce_strict(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" or "properties" in node:
                node["additionalProperties"] = False
                props = node.get("properties", {})
                node["required"] = list(props.keys())
                for prop_val in props.values():
                    _enforce_strict(prop_val)
            for key in ("items", "prefixItems"):
                if key in node:
                    _enforce_strict(node[key])
            for key in ("$defs", "definitions"):
                if key in node and isinstance(node[key], dict):
                    for def_val in node[key].values():
                        _enforce_strict(def_val)
            for key in ("anyOf", "oneOf", "allOf"):
                if key in node and isinstance(node[key], list):
                    for sub in node[key]:
                        _enforce_strict(sub)
        elif isinstance(node, list):
            for item in node:
                _enforce_strict(item)

    _enforce_strict(schema)
    return schema
