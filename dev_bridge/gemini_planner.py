from __future__ import annotations

from typing import Protocol, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from dev_bridge.config import BridgeSettings
from dev_bridge.prompts import (
    GEMINI_PLANNER_SYSTEM_PROMPT,
    GEMINI_POSTREVIEW_SYSTEM_PROMPT,
    GEMINI_PRECHECK_SYSTEM_PROMPT,
    build_post_review_input,
)
from dev_bridge.schemas import (
    CodexExecutionReport,
    PlannerResponse,
    PlanStep,
    PostReviewVerdict,
    PreCheckReport,
    ScopeAuditReport,
    TaskPlan,
)

TModel = TypeVar("TModel", bound=BaseModel)


class PlannerProtocol(Protocol):
    def generate_plan(
        self,
        goal: str,
        repo_context: str,
        task_id: str,
        extra_constraints: list[str] | None = None,
    ) -> PlannerResponse: ...

    def pre_check_plan(self, goal: str, repo_context: str, plan: TaskPlan) -> PreCheckReport: ...

    def post_review(
        self,
        plan: TaskPlan,
        codex_report: CodexExecutionReport,
        audit: ScopeAuditReport,
    ) -> PostReviewVerdict: ...


class GeminiPlanner:
    """Real Gemini API Planner using google-genai structured output (response_schema)."""

    def __init__(self, settings: BridgeSettings) -> None:
        if not settings.gemini_api_key:
            raise RuntimeError("未检测到 GEMINI_API_KEY（或 GOOGLE_API_KEY），请在 .env 中配置后重试。")
        self.settings = settings
        self.client = genai.Client(api_key=settings.gemini_api_key)

    def _call_structured(
        self,
        system_instruction: str,
        user_content: str,
        schema_cls: type[TModel],
    ) -> TModel:
        response = self.client.models.generate_content(
            model=self.settings.gemini_model,
            contents=user_content,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=schema_cls,
                temperature=0.1,
            ),
        )
        if getattr(response, "parsed", None) is not None and isinstance(response.parsed, schema_cls):
            return response.parsed
        raw_text = response.text or ""
        if not raw_text.strip():
            raise RuntimeError(f"Gemini 返回空响应，无法解析为 {schema_cls.__name__}")
        return schema_cls.model_validate_json(raw_text)

    def generate_plan(
        self,
        goal: str,
        repo_context: str,
        task_id: str,
        extra_constraints: list[str] | None = None,
    ) -> PlannerResponse:
        constraints_block = ""
        if extra_constraints:
            joined = "\n".join(f"- {c}" for c in extra_constraints)
            constraints_block = f"\n## 用户额外约束\n{joined}\n"

        user_prompt = (
            f"## 任务编号\n{task_id}\n\n"
            f"## 本次开发目标（严格限定范围，禁止扩展）\n{goal}\n"
            f"{constraints_block}\n"
            f"## 当前仓库上下文\n{repo_context}\n\n"
            "请判断上下文是否足够：足够则输出 status='plan' 与完整 TaskPlan；不足则输出 status='need_more_context'。"
        )
        return self._call_structured(GEMINI_PLANNER_SYSTEM_PROMPT, user_prompt, PlannerResponse)

    def pre_check_plan(self, goal: str, repo_context: str, plan: TaskPlan) -> PreCheckReport:
        user_prompt = (
            f"## 原始目标\n{goal}\n\n"
            f"## 待审查 TaskPlan\n{plan.model_dump_json(indent=2)}\n\n"
            f"## 仓库上下文摘要\n{repo_context[:12000]}\n\n"
            "请执行 Layer 1 前置自检并输出 PreCheckReport。"
        )
        return self._call_structured(GEMINI_PRECHECK_SYSTEM_PROMPT, user_prompt, PreCheckReport)

    def post_review(
        self,
        plan: TaskPlan,
        codex_report: CodexExecutionReport,
        audit: ScopeAuditReport,
    ) -> PostReviewVerdict:
        user_prompt = build_post_review_input(plan, codex_report, audit)
        return self._call_structured(GEMINI_POSTREVIEW_SYSTEM_PROMPT, user_prompt, PostReviewVerdict)


class MockPlanner:
    """Offline mock planner for --mock dry-runs and verifying the bridge without API keys."""

    def generate_plan(
        self,
        goal: str,
        repo_context: str,
        task_id: str,
        extra_constraints: list[str] | None = None,
    ) -> PlannerResponse:
        plan = TaskPlan(
            task_id=task_id,
            overall_goal=goal,
            constraints=extra_constraints or ["仅修改计划指定文件", "不修改 dev_bridge/ 内部文件"],
            steps=[
                PlanStep(
                    step_no=1,
                    action="create_file",
                    target=".bridge_mock_demo.txt",
                    anchor=None,
                    instruction=f"创建示例文件 .bridge_mock_demo.txt，写入一行内容：goal={goal}",
                    verification="uv run python -c \"from pathlib import Path; assert Path('.bridge_mock_demo.txt').exists()\"",
                    fail_condition="若文件不存在或内容为空则停止并上报 DEVIATION",
                )
            ],
            definition_of_done=".bridge_mock_demo.txt 存在且本地验收通过、无越界文件改动。",
            forbidden_actions=["新增额外功能", "修改未列出的文件", "重构无关模块"],
        )
        return PlannerResponse(status="plan", plan=plan, rationale="MockPlanner 生成离线联调测试计划。")

    def pre_check_plan(self, goal: str, repo_context: str, plan: TaskPlan) -> PreCheckReport:
        return PreCheckReport(
            approved=True,
            risk_points=["当前运行在 --mock 离线联调模式，仅验证桥接链路本身。"],
            blocking_issues=[],
            revised_plan=None,
        )

    def post_review(
        self,
        plan: TaskPlan,
        codex_report: CodexExecutionReport,
        audit: ScopeAuditReport,
    ) -> PostReviewVerdict:
        if audit.hard_passed and codex_report.overall_status == "DONE":
            return PostReviewVerdict(
                verdict="PASS",
                alignment_score=100,
                deviations=[],
                next_action_summary="离线联调全部校验点通过，桥接链路运转正常。",
            )
        deviations: list[str] = []
        if not audit.scope_passed:
            deviations.append(f"存在越界改动文件: {audit.out_of_scope_files}")
        if not audit.all_verifications_passed:
            deviations.append("存在本地验收命令未通过")
        if codex_report.overall_status != "DONE":
            deviations.append(f"Codex 上报异常: {codex_report.deviation_reason}")
        return PostReviewVerdict(
            verdict="ESCALATE_TO_HUMAN",
            alignment_score=40,
            deviations=deviations,
            next_action_summary="离线模式检测到客观偏差，交由人工复核。",
        )
