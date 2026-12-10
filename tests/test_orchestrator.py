import subprocess
import sys
from pathlib import Path

from dev_bridge.config import BridgeSettings
from dev_bridge.orchestrator import BridgeOrchestrator
from dev_bridge.schemas import (
    CodexExecutionReport,
    PlannerResponse,
    PlanStep,
    PostReviewVerdict,
    PreCheckReport,
    ScopeAuditReport,
    StepExecutionResult,
    TaskPlan,
)


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(repo), check=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


def _make_settings(repo: Path, max_retries: int = 1) -> BridgeSettings:
    return BridgeSettings(
        repo_root=repo,
        gemini_api_key="dummy",
        gemini_model="gemini-2.5-pro",
        codex_bin="codex",
        codex_model=None,
        codex_sandbox="workspace-write",
        codex_timeout_seconds=60,
        max_retries=max_retries,
        max_context_rounds=3,
        runs_dir=repo / ".bridge_runs",
    )


def _plan_for_target(task_id: str, target: str) -> TaskPlan:
    py = sys.executable
    return TaskPlan(
        task_id=task_id,
        overall_goal=f"创建目标文件 {target}",
        constraints=["仅允许创建计划指定文件"],
        steps=[
            PlanStep(
                step_no=1,
                action="create_file",
                target=target,
                instruction=f"创建 {target} 并写入 ok",
                verification=f'"{py}" -c "from pathlib import Path; assert Path(\'{target}\').read_text().strip() == \'ok\'"',
                fail_condition="文件内容不等于 ok 则停机",
            )
        ],
        definition_of_done=f"{target} 存在且内容为 ok",
    )


def test_orchestrator_need_more_context_then_pass(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    class ContextThenPlanPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def generate_plan(self, goal, repo_context, task_id, extra_constraints=None):
            self.calls += 1
            if self.calls == 1:
                return PlannerResponse(
                    status="need_more_context",
                    requested_files=["README.md"],
                    rationale="需先确认 README 内容",
                )
            assert "demo" in repo_context
            return PlannerResponse(status="plan", plan=_plan_for_target(task_id, "hello.txt"), rationale="上下文充足")

        def pre_check_plan(self, goal, repo_context, plan):
            return PreCheckReport(approved=True)

        def post_review(self, plan, codex_report, audit):
            assert audit.hard_passed is True
            return PostReviewVerdict(verdict="PASS", alignment_score=100, next_action_summary="全部通过")

    class GoodExecutor:
        def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport:
            (tmp_path / "hello.txt").write_text("ok\n", encoding="utf-8")
            return CodexExecutionReport(
                task_id=plan.task_id,
                overall_status="DONE",
                step_results=[
                    StepExecutionResult(
                        step_no=1,
                        status="DONE",
                        files_touched=["hello.txt"],
                        verification_command=plan.steps[0].verification,
                        verification_exit_code=0,
                        verification_output="",
                        notes="done",
                    )
                ],
                deviation_reason="",
                expected_vs_actual="",
                summary="done",
            )

    planner = ContextThenPlanPlanner()
    orch = BridgeOrchestrator(_make_settings(tmp_path), planner, GoodExecutor())
    outcome = orch.run_goal("创建 hello.txt", task_id="TASK-CTX", auto_commit=True)

    assert planner.calls == 2
    assert outcome.status == "PASS"
    assert outcome.attempts == 1
    assert (tmp_path / "hello.txt").exists()


def test_orchestrator_blocks_out_of_scope_then_recovers_on_replan(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    class ReplanPlanner:
        def generate_plan(self, goal, repo_context, task_id, extra_constraints=None):
            return PlannerResponse(status="plan", plan=_plan_for_target(task_id, "clean.txt"), rationale="ok")

        def pre_check_plan(self, goal, repo_context, plan):
            return PreCheckReport(approved=True)

        def post_review(self, plan, codex_report, audit: ScopeAuditReport):
            if not audit.scope_passed:
                return PostReviewVerdict(
                    verdict="REPLAN_DELTA",
                    alignment_score=20,
                    deviations=[f"越界文件: {audit.out_of_scope_files}"],
                    next_action_summary="回滚后严格重试，禁止触碰计划外文件",
                    delta_plan=_plan_for_target(plan.task_id, "clean.txt"),
                )
            return PostReviewVerdict(verdict="PASS", alignment_score=100, next_action_summary="第二轮完全合规")

    class FlakyThenGoodExecutor:
        def __init__(self) -> None:
            self.runs = 0

        def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport:
            self.runs += 1
            (tmp_path / "clean.txt").write_text("ok\n", encoding="utf-8")
            if self.runs == 1:
                # Unauthorized file modification!
                (tmp_path / "unauthorized.txt").write_text("bad\n", encoding="utf-8")
            return CodexExecutionReport(
                task_id=plan.task_id,
                overall_status="DONE",
                step_results=[],
                deviation_reason="",
                expected_vs_actual="",
                summary="done",
            )

    orch = BridgeOrchestrator(_make_settings(tmp_path, max_retries=1), ReplanPlanner(), FlakyThenGoodExecutor())
    outcome = orch.run_goal("创建 clean.txt", task_id="TASK-SCOPE")

    assert outcome.status == "PASS"
    assert outcome.attempts == 2
    assert (tmp_path / "clean.txt").exists()
    assert not (tmp_path / "unauthorized.txt").exists()


def test_orchestrator_hard_overrides_false_pass_from_llm(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    class LaxPlanner:
        def generate_plan(self, goal, repo_context, task_id, extra_constraints=None):
            return PlannerResponse(status="plan", plan=_plan_for_target(task_id, "must_be_ok.txt"), rationale="ok")

        def pre_check_plan(self, goal, repo_context, plan):
            return PreCheckReport(approved=True)

        def post_review(self, plan, codex_report, audit):
            # Even if LLM mistakenly says PASS, orchestrator must override because verification failed!
            return PostReviewVerdict(verdict="PASS", alignment_score=95, next_action_summary="误判通过")

    class BrokenExecutor:
        def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport:
            (tmp_path / "must_be_ok.txt").write_text("wrong_content\n", encoding="utf-8")
            return CodexExecutionReport(
                task_id=plan.task_id,
                overall_status="DONE",
                step_results=[],
                deviation_reason="",
                expected_vs_actual="",
                summary="done",
            )

    orch = BridgeOrchestrator(_make_settings(tmp_path, max_retries=0), LaxPlanner(), BrokenExecutor())
    outcome = orch.run_goal("创建 must_be_ok.txt", task_id="TASK-OVERRIDE", rollback_on_fail=True)

    assert outcome.status == "ESCALATE_TO_HUMAN"
    assert outcome.rolled_back is True
    assert not (tmp_path / "must_be_ok.txt").exists()


def test_execute_plan_local_only_mode_a(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    plan = _plan_for_target("TASK-MODE-A", "mode_a.txt")

    class DummyPlanner:
        def generate_plan(self, *args, **kwargs):
            raise AssertionError("Mode A 不应调用外部 Planner API")

        def pre_check_plan(self, *args, **kwargs):
            raise AssertionError("Mode A 不应调用外部 Planner API")

        def post_review(self, *args, **kwargs):
            raise AssertionError("Mode A 不应调用外部 Planner API")

    class GoodLocalExecutor:
        def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport:
            (tmp_path / "mode_a.txt").write_text("ok\n", encoding="utf-8")
            return CodexExecutionReport(
                task_id=plan.task_id,
                overall_status="DONE",
                step_results=[],
                deviation_reason="",
                expected_vs_actual="",
                summary="mode a done",
            )

    orch = BridgeOrchestrator(_make_settings(tmp_path), DummyPlanner(), GoodLocalExecutor())
    outcome = orch.execute_plan_local_only(plan)

    assert outcome.status == "READY_FOR_LAYER3_REVIEW"
    assert outcome.last_audit is not None and outcome.last_audit.hard_passed is True
    assert (outcome.run_dir / "codex_report.json").is_file()
    assert (outcome.run_dir / "layer2_scope_audit.json").is_file()

