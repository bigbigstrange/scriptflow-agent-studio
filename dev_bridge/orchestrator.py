from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from dev_bridge.codex_executor import ExecutorProtocol, build_scope_audit
from dev_bridge.config import BridgeSettings
from dev_bridge.context_packer import pack_repository_context
from dev_bridge.gemini_planner import PlannerProtocol
from dev_bridge.git_guard import (
    GitSnapshot,
    capture_snapshot,
    commit_task_changes,
    rollback_to_snapshot,
)
from dev_bridge.schemas import (
    CodexExecutionReport,
    PostReviewVerdict,
    PreCheckReport,
    ScopeAuditReport,
    TaskPlan,
)


ApprovalCallback = Callable[[TaskPlan, PreCheckReport, list[str]], bool]
StatusCallback = Callable[[str], None]


@dataclass
class RunOutcome:
    task_id: str
    status: str  # PASS | ESCALATE_TO_HUMAN | NEED_USER_INFO | CANCELLED | PLAN_ONLY
    run_dir: Path
    attempts: int
    final_plan: TaskPlan | None = None
    last_codex_report: CodexExecutionReport | None = None
    last_audit: ScopeAuditReport | None = None
    last_verdict: PostReviewVerdict | None = None
    missing_questions: list[str] | None = None
    commit_message: str | None = None
    rolled_back: bool = False


class BridgeOrchestrator:
    """
    Deterministic Planner -> Executor -> Alignment Loop:
      1. Pack repo context -> Gemini Planner (auto-handles need_more_context for files)
      2. Layer 1: Gemini Pre-Check self-review
      3. Human Approval Gate (especially for high-risk actions)
      4. Git Checkpoint Snapshot
      5. Codex Strict Execution (--output-schema)
      6. Layer 2: Python Hard Scope Guard + Independent Local Verifications
      7. Layer 3: Gemini Post-Review Verdict (PASS / REPLAN_DELTA / ESCALATE_TO_HUMAN)
    """

    def __init__(
        self,
        settings: BridgeSettings,
        planner: PlannerProtocol,
        executor: ExecutorProtocol,
        on_status: StatusCallback | None = None,
    ) -> None:
        self.settings = settings
        self.planner = planner
        self.executor = executor
        self.on_status = on_status or (lambda _msg: None)

    def _log(self, msg: str) -> None:
        self.on_status(msg)

    @staticmethod
    def new_task_id(prefix: str = "TASK") -> str:
        return f"{prefix}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

    def _plan_with_context_loop(
        self,
        goal: str,
        task_id: str,
        run_dir: Path,
        extra_constraints: list[str] | None = None,
    ) -> tuple[TaskPlan | None, str, list[str]]:
        requested_files: list[str] = []
        repo_context = ""

        for round_no in range(1, self.settings.max_context_rounds + 1):
            self._log(f"[Planning 第 {round_no} 轮] 打包仓库上下文（补充文件数: {len(requested_files)}）...")
            repo_context = pack_repository_context(self.settings.repo_root, requested_files=requested_files)
            (run_dir / f"context_round_{round_no}.md").write_text(repo_context, encoding="utf-8")

            resp = self.planner.generate_plan(
                goal=goal,
                repo_context=repo_context,
                task_id=task_id,
                extra_constraints=extra_constraints,
            )
            (run_dir / f"planner_round_{round_no}.json").write_text(
                resp.model_dump_json(indent=2), encoding="utf-8"
            )

            if resp.status == "plan" and resp.plan is not None:
                return resp.plan, repo_context, []

            # need_more_context handling
            new_files = [f for f in resp.requested_files if f not in requested_files]
            if new_files and round_no < self.settings.max_context_rounds:
                self._log(f"[need_more_context] Gemini 请求补读文件: {new_files}")
                requested_files.extend(new_files)
                continue

            questions = resp.missing_info_questions or [
                f"Gemini 仍需要以下文件或澄清信息：{resp.requested_files}（理由：{resp.rationale}）"
            ]
            return None, repo_context, questions

        return None, repo_context, ["达到最大上下文补读轮次，仍无法生成可执行计划。"]

    def run_goal(
        self,
        goal: str,
        task_id: str | None = None,
        extra_constraints: list[str] | None = None,
        approval_cb: ApprovalCallback | None = None,
        plan_only: bool = False,
        auto_commit: bool = False,
        rollback_on_fail: bool = True,
    ) -> RunOutcome:
        tid = task_id or self.new_task_id()
        run_dir = self.settings.runs_dir / tid
        run_dir.mkdir(parents=True, exist_ok=True)

        plan, repo_context, questions = self._plan_with_context_loop(
            goal=goal,
            task_id=tid,
            run_dir=run_dir,
            extra_constraints=extra_constraints,
        )
        if plan is None:
            return RunOutcome(
                task_id=tid,
                status="NEED_USER_INFO",
                run_dir=run_dir,
                attempts=0,
                missing_questions=questions,
            )

        # Layer 1: Pre-check self-review
        self._log("[Layer 1 前置自检] Gemini 正在复核计划严谨性与锚点...")
        pre_check = self.planner.pre_check_plan(goal=goal, repo_context=repo_context, plan=plan)
        (run_dir / "layer1_precheck.json").write_text(pre_check.model_dump_json(indent=2), encoding="utf-8")

        if not pre_check.approved and pre_check.revised_plan is not None:
            self._log("[Layer 1 前置自检] 发现阻塞问题，已自动采纳修正后的 revised_plan。")
            plan = pre_check.revised_plan
        elif not pre_check.approved:
            self._log(f"[Layer 1 前置自检] 未通过且无修正计划: {pre_check.blocking_issues}")
            return RunOutcome(
                task_id=tid,
                status="ESCALATE_TO_HUMAN",
                run_dir=run_dir,
                attempts=0,
                final_plan=plan,
                missing_questions=pre_check.blocking_issues,
            )

        (run_dir / "approved_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

        if plan_only:
            return RunOutcome(
                task_id=tid,
                status="PLAN_ONLY",
                run_dir=run_dir,
                attempts=0,
                final_plan=plan,
            )

        # Human approval gate
        high_risks = plan.has_high_risk_actions()
        if approval_cb is not None:
            if not approval_cb(plan, pre_check, high_risks):
                return RunOutcome(
                    task_id=tid,
                    status="CANCELLED",
                    run_dir=run_dir,
                    attempts=0,
                    final_plan=plan,
                )

        return self.execute_approved_plan(
            plan=plan,
            run_dir=run_dir,
            auto_commit=auto_commit,
            rollback_on_fail=rollback_on_fail,
        )

    def execute_plan_local_only(
        self,
        plan: TaskPlan,
        run_dir: Path | None = None,
        rollback_on_fail: bool = True,
    ) -> RunOutcome:
        """
        Mode A execution (no external Gemini API call):
        1. Capture Git checkpoint snapshot
        2. Run Codex CLI with strict --output-schema
        3. Run Layer 2 Python hard scope guard + independent local verification commands
        4. Persist objective artifacts for conversation-based Gemini Layer 3 review
        """
        active_run_dir = run_dir or (self.settings.runs_dir / plan.task_id)
        active_run_dir.mkdir(parents=True, exist_ok=True)
        (active_run_dir / "approved_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

        attempt_no = 1
        while (active_run_dir / f"attempt_{attempt_no}").exists():
            attempt_no += 1
        attempt_dir = active_run_dir / f"attempt_{attempt_no}"
        attempt_dir.mkdir(parents=True, exist_ok=True)

        snapshot = capture_snapshot(self.settings.repo_root)
        self._log(f"[模式 A | 第 {attempt_no} 轮] 下发结构化计划给本地 Codex CLI...")
        codex_report = self.executor.execute(plan, attempt_dir)
        (attempt_dir / "codex_report.json").write_text(
            codex_report.model_dump_json(indent=2), encoding="utf-8"
        )

        self._log("[Layer 2 硬校验] 执行 Git 范围越界审计 + 独立本地验收命令...")
        audit = build_scope_audit(
            repo_root=self.settings.repo_root,
            plan=plan,
            snapshot=snapshot,
            run_verifications=True,
        )
        (attempt_dir / "layer2_scope_audit.json").write_text(
            audit.model_dump_json(indent=2), encoding="utf-8"
        )

        hard_ok = audit.hard_passed and codex_report.overall_status == "DONE"
        rolled_back = False
        if not hard_ok and rollback_on_fail and snapshot.is_git_repo:
            ok, rb_msg = rollback_to_snapshot(self.settings.repo_root, snapshot)
            rolled_back = ok
            self._log(f"[Layer 2 未通过，自动回滚] {rb_msg}")

        return RunOutcome(
            task_id=plan.task_id,
            status="READY_FOR_LAYER3_REVIEW" if hard_ok else "LAYER2_FAILED",
            run_dir=attempt_dir,
            attempts=attempt_no,
            final_plan=plan,
            last_codex_report=codex_report,
            last_audit=audit,
            rolled_back=rolled_back,
        )

    def execute_approved_plan(
        self,
        plan: TaskPlan,
        run_dir: Path | None = None,
        auto_commit: bool = False,
        rollback_on_fail: bool = True,
    ) -> RunOutcome:
        active_run_dir = run_dir or (self.settings.runs_dir / plan.task_id)
        active_run_dir.mkdir(parents=True, exist_ok=True)
        (active_run_dir / "approved_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

        initial_snapshot: GitSnapshot = capture_snapshot(self.settings.repo_root)
        current_plan = plan
        max_attempts = 1 + max(0, self.settings.max_retries)

        last_report: CodexExecutionReport | None = None
        last_audit: ScopeAuditReport | None = None
        last_verdict: PostReviewVerdict | None = None

        for attempt in range(1, max_attempts + 1):
            attempt_dir = active_run_dir / f"attempt_{attempt}"
            attempt_dir.mkdir(parents=True, exist_ok=True)
            attempt_snapshot = capture_snapshot(self.settings.repo_root)

            self._log(f"[执行第 {attempt}/{max_attempts} 轮] 下发结构化计划给 Codex CLI...")
            codex_report = self.executor.execute(current_plan, attempt_dir)
            (attempt_dir / "codex_report.json").write_text(
                codex_report.model_dump_json(indent=2), encoding="utf-8"
            )
            last_report = codex_report

            self._log(f"[Layer 2 硬校验] 执行 Git 范围越界审计 + 独立本地验收命令...")
            audit = build_scope_audit(
                repo_root=self.settings.repo_root,
                plan=current_plan,
                snapshot=attempt_snapshot,
                run_verifications=True,
            )
            (attempt_dir / "layer2_scope_audit.json").write_text(
                audit.model_dump_json(indent=2), encoding="utf-8"
            )
            last_audit = audit

            # Hard rule: if out-of-scope files were touched, rollback this attempt immediately before asking Gemini
            if not audit.scope_passed:
                self._log(
                    f"[Layer 2 硬拦截] 检测到越界修改文件 {audit.out_of_scope_files}！立即回滚本轮改动..."
                )
                rollback_to_snapshot(self.settings.repo_root, attempt_snapshot)

            self._log(f"[Layer 3 后置复核] 回传客观审计证据给 Gemini 判等...")
            verdict = self.planner.post_review(
                plan=current_plan,
                codex_report=codex_report,
                audit=audit,
            )
            # Deterministic safety override: never allow PASS when Layer 2 hard checks failed
            if verdict.verdict == "PASS" and not audit.hard_passed:
                verdict = PostReviewVerdict(
                    verdict="ESCALATE_TO_HUMAN",
                    alignment_score=min(verdict.alignment_score, 50),
                    deviations=verdict.deviations
                    + [
                        f"安全覆写：Layer 2 硬校验未通过（scope_passed={audit.scope_passed}, "
                        f"all_verifications_passed={audit.all_verifications_passed}），禁止 PASS。"
                    ],
                    next_action_summary="Layer 2 硬校验未通过，强制拦截并交由人工处理。",
                )

            (attempt_dir / "layer3_verdict.json").write_text(
                verdict.model_dump_json(indent=2), encoding="utf-8"
            )
            last_verdict = verdict

            if verdict.verdict == "PASS":
                commit_msg: str | None = None
                if auto_commit:
                    ok, commit_msg = commit_task_changes(
                        self.settings.repo_root,
                        current_plan.task_id,
                        current_plan.overall_goal,
                        audit.actual_changed_files,
                    )
                    self._log(f"[Git 检查点] {commit_msg}")
                return RunOutcome(
                    task_id=plan.task_id,
                    status="PASS",
                    run_dir=active_run_dir,
                    attempts=attempt,
                    final_plan=current_plan,
                    last_codex_report=last_report,
                    last_audit=last_audit,
                    last_verdict=last_verdict,
                    commit_message=commit_msg,
                )

            if verdict.verdict == "REPLAN_DELTA" and verdict.delta_plan is not None and attempt < max_attempts:
                self._log(f"[REPLAN_DELTA] Gemini 下发增量修复计划，准备第 {attempt + 1} 轮执行...")
                current_plan = verdict.delta_plan
                (active_run_dir / f"delta_plan_attempt_{attempt + 1}.json").write_text(
                    current_plan.model_dump_json(indent=2), encoding="utf-8"
                )
                continue

            # ESCALATE_TO_HUMAN or retries exhausted
            break

        rolled_back = False
        if rollback_on_fail and initial_snapshot.is_git_repo:
            ok, rb_msg = rollback_to_snapshot(self.settings.repo_root, initial_snapshot)
            rolled_back = ok
            self._log(f"[失败自动回滚] {rb_msg}")

        return RunOutcome(
            task_id=plan.task_id,
            status="ESCALATE_TO_HUMAN",
            run_dir=active_run_dir,
            attempts=max_attempts if last_verdict and last_verdict.verdict == "REPLAN_DELTA" else attempt,
            final_plan=current_plan,
            last_codex_report=last_report,
            last_audit=last_audit,
            last_verdict=last_verdict,
            rolled_back=rolled_back,
        )
