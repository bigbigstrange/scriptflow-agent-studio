from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Protocol

from dev_bridge.config import BridgeSettings
from dev_bridge.git_guard import GitSnapshot, audit_file_scope, get_changed_files_since, get_git_diff
from dev_bridge.prompts import build_codex_prompt
from dev_bridge.schemas import (
    CodexExecutionReport,
    ScopeAuditReport,
    StepExecutionResult,
    TaskPlan,
    VerificationCommandResult,
    to_openai_strict_schema,
)


class ExecutorProtocol(Protocol):
    def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport: ...


def _normalize_shell_command_for_os(cmd: str) -> str:
    """On Windows cmd.exe, forward slashes in the leading executable token fail; normalize them."""
    if os.name != "nt":
        return cmd
    m = re.match(r'^("[^"]+"|\S+)(.*)$', cmd.strip())
    if not m:
        return cmd
    head, rest = m.group(1), m.group(2)
    if "/" in head and not head.startswith("-"):
        head = head.replace("/", "\\")
    return f"{head}{rest}"


def run_local_verifications(repo_root: Path, plan: TaskPlan, timeout_sec: int = 120) -> list[VerificationCommandResult]:
    """
    Independently execute each step's verification command locally (zero trust in Codex stdout).
    Skips non-command textual assertions only if clearly marked with 'MANUAL:'.
    """
    results: list[VerificationCommandResult] = []
    for step in plan.steps:
        cmd = step.verification.strip()
        if not cmd or cmd.upper().startswith("MANUAL:"):
            results.append(
                VerificationCommandResult(
                    step_no=step.step_no,
                    command=cmd,
                    exit_code=0,
                    stdout="(skipped manual verification)",
                    stderr="",
                    passed=True,
                )
            )
            continue

        exec_cmd = _normalize_shell_command_for_os(cmd)
        proc = subprocess.run(
            exec_cmd,
            cwd=str(repo_root),
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        results.append(
            VerificationCommandResult(
                step_no=step.step_no,
                command=cmd,
                exit_code=proc.returncode,
                stdout=proc.stdout[-4000:],
                stderr=proc.stderr[-4000:],
                passed=proc.returncode == 0,
            )
        )
    return results


def build_scope_audit(
    repo_root: Path,
    plan: TaskPlan,
    snapshot: GitSnapshot,
    run_verifications: bool = True,
) -> ScopeAuditReport:
    """Layer 2 deterministic audit: Git scope check + independent verification commands."""
    planned = sorted(plan.allowed_file_targets())
    actual = get_changed_files_since(repo_root, snapshot)
    out_of_scope, missing_planned, scope_ok = audit_file_scope(set(planned), actual)
    diff_text = get_git_diff(repo_root)
    verifications = run_local_verifications(repo_root, plan) if run_verifications else []
    all_ok = all(v.passed for v in verifications) if verifications else True

    return ScopeAuditReport(
        planned_files=planned,
        actual_changed_files=actual,
        out_of_scope_files=out_of_scope,
        missing_planned_files=missing_planned,
        scope_passed=scope_ok,
        git_diff=diff_text,
        local_verifications=verifications,
        all_verifications_passed=all_ok,
    )


class CodexCLIExecutor:
    """Invokes `codex exec` non-interactively with strict --output-schema and stdin prompt."""

    def __init__(self, settings: BridgeSettings) -> None:
        self.settings = settings

    def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport:
        codex_exe = self.settings.resolve_codex_executable()
        if not codex_exe:
            raise RuntimeError(
                "未找到 Codex CLI 可执行文件。请先运行 `npm.cmd install -g @openai/codex` "
                "并执行 `codex.cmd login`，或在 .env 中设置 CODEX_BIN。"
            )

        run_dir.mkdir(parents=True, exist_ok=True)
        schema_path = run_dir / "codex_output_schema.json"
        output_path = run_dir / "codex_last_message.json"
        prompt_path = run_dir / "codex_prompt.txt"
        stdout_log = run_dir / "codex_stdout.log"
        stderr_log = run_dir / "codex_stderr.log"

        strict_schema = to_openai_strict_schema(CodexExecutionReport)
        schema_path.write_text(json.dumps(strict_schema, ensure_ascii=False, indent=2), encoding="utf-8")

        prompt_text = build_codex_prompt(plan)
        prompt_path.write_text(prompt_text, encoding="utf-8")

        cmd = [
            codex_exe,
            "exec",
            "-C",
            str(self.settings.repo_root),
            "--sandbox",
            self.settings.codex_sandbox,
            "--output-schema",
            str(schema_path),
            "-o",
            str(output_path),
        ]
        if self.settings.codex_model:
            cmd.extend(["-m", self.settings.codex_model])
        cmd.append("-")  # Read prompt from stdin to avoid Windows CLI length/quoting issues

        proc = subprocess.run(
            cmd,
            input=prompt_text,
            cwd=str(self.settings.repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.settings.codex_timeout_seconds,
            check=False,
        )
        stdout_log.write_text(proc.stdout or "", encoding="utf-8")
        stderr_log.write_text(proc.stderr or "", encoding="utf-8")

        if output_path.is_file() and output_path.read_text(encoding="utf-8").strip():
            raw_json = output_path.read_text(encoding="utf-8")
            return CodexExecutionReport.model_validate_json(raw_json)

        # Fallback deviation report if Codex CLI crashed before writing structured output
        return CodexExecutionReport(
            task_id=plan.task_id,
            overall_status="DEVIATION",
            step_results=[],
            deviation_reason=f"Codex CLI 退出码 {proc.returncode}，未输出符合 Schema 的报告。",
            expected_vs_actual=f"预期输出 {output_path.name}；实际 stderr: {(proc.stderr or '')[-800:]}",
            summary="Codex CLI 执行异常中断。",
        )


class MockExecutor:
    """Offline mock executor for --mock dry-run testing of the full state machine."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root

    def execute(self, plan: TaskPlan, run_dir: Path) -> CodexExecutionReport:
        step_results: list[StepExecutionResult] = []
        for step in plan.steps:
            if step.action == "create_file":
                target = self.repo_root / step.target
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"goal={plan.overall_goal}\n", encoding="utf-8")
            step_results.append(
                StepExecutionResult(
                    step_no=step.step_no,
                    status="DONE",
                    files_touched=[step.target],
                    verification_command=step.verification,
                    verification_exit_code=0,
                    verification_output="mock step done",
                    notes="MockExecutor 离线执行完成",
                )
            )
        return CodexExecutionReport(
            task_id=plan.task_id,
            overall_status="DONE",
            step_results=step_results,
            deviation_reason="",
            expected_vs_actual="",
            summary="MockExecutor 已按计划完成所有原子步骤。",
        )
