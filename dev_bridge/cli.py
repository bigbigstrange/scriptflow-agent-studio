from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from dev_bridge.codex_executor import CodexCLIExecutor, MockExecutor
from dev_bridge.config import BridgeSettings
from dev_bridge.gemini_planner import GeminiPlanner, MockPlanner
from dev_bridge.gitee_pr import build_new_pr_web_url, create_gitee_pr, merge_gitee_pr, parse_gitee_remote
from dev_bridge.git_guard import (
    capture_snapshot,
    commit_task_changes,
    get_current_branch,
    get_dirty_files,
    get_remote_url,
    is_git_repo,
    push_feature_branch,
    rollback_to_snapshot,
    start_feature_branch,
    sync_base_after_merge,
)
from dev_bridge.orchestrator import BridgeOrchestrator
from dev_bridge.schemas import (
    CodexExecutionReport,
    PlannerResponse,
    PostReviewVerdict,
    PreCheckReport,
    TaskPlan,
    to_openai_strict_schema,
)

app = typer.Typer(
    name="bridge",
    help="Gemini (Structured Planner & Reviewer) -> Codex CLI (Strict Executor) 确定性开发桥接工具",
    no_args_is_help=True,
)
console = Console()


def _render_plan(plan: TaskPlan, pre_check: PreCheckReport | None = None, high_risks: list[str] | None = None) -> None:
    console.print(
        Panel.fit(
            f"[bold cyan]{plan.task_id}[/bold cyan]\n"
            f"[bold]目标：[/bold]{plan.overall_goal}\n"
            f"[bold]完成定义：[/bold]{plan.definition_of_done}",
            title="Gemini 结构化任务计划",
        )
    )
    table = Table(show_header=True, header_style="bold blue")
    table.add_column("#", width=3)
    table.add_column("Action", width=12)
    table.add_column("Target", width=26)
    table.add_column("Anchor", width=20)
    table.add_column("Instruction & Verification")
    for s in plan.steps:
        table.add_row(
            str(s.step_no),
            s.action,
            s.target,
            s.anchor or "-",
            f"{s.instruction}\n[dim]验收: {s.verification}[/dim]",
        )
    console.print(table)

    if pre_check and pre_check.risk_points:
        console.print("[yellow]Layer 1 风险提示：[/yellow]")
        for r in pre_check.risk_points:
            console.print(f"  - {r}")
    if high_risks:
        console.print("[bold red]检测到高危操作（必须人工确认）：[/bold red]")
        for w in high_risks:
            console.print(f"  ! {w}")


@app.command()
def doctor(
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
) -> None:
    """检查 Git、Python、GEMINI_API_KEY、Codex CLI 与 .codex/AGENTS.md 就绪状态。"""
    settings = BridgeSettings.load(repo)
    codex_exe = settings.resolve_codex_executable()
    git_ok = is_git_repo(settings.repo_root)
    agents_ok = (settings.repo_root / ".codex" / "AGENTS.md").is_file()
    dirty = get_dirty_files(settings.repo_root) if git_ok else set()

    table = Table(title="Gemini -> Codex 桥接环境体检（bridge doctor）")
    table.add_column("检查项", style="bold")
    table.add_column("状态")
    table.add_column("说明 / 下一步动作")

    table.add_row("工作目录", "[green]OK[/green]", str(settings.repo_root))
    table.add_row(
        "Git 仓库",
        "[green]OK[/green]" if git_ok else "[red]MISSING[/red]",
        f"未提交文件数: {len(dirty)}" if git_ok else "请运行 `git init && git add . && git commit -m 'init'`",
    )
    table.add_row(
        ".codex/AGENTS.md",
        "[green]OK[/green]" if agents_ok else "[red]MISSING[/red]",
        "Codex 执行器铁律文件已就位" if agents_ok else "缺少 .codex/AGENTS.md",
    )
    table.add_row(
        "GEMINI_API_KEY",
        "[green]OK[/green]" if settings.gemini_api_key else "[yellow]NOT SET[/yellow]",
        f"模型: {settings.gemini_model}" if settings.gemini_api_key else "请复制 .env.example 为 .env 并填入 GEMINI_API_KEY",
    )
    table.add_row(
        "Codex CLI",
        "[green]OK[/green]" if codex_exe else "[yellow]NOT FOUND[/yellow]",
        f"路径: {codex_exe} (sandbox={settings.codex_sandbox})"
        if codex_exe
        else "请运行 `npm.cmd install -g @openai/codex` 后执行 `codex.cmd login`",
    )
    remote_url = get_remote_url(settings.repo_root) if git_ok else None
    cur_branch = get_current_branch(settings.repo_root) if git_ok else "-"
    table.add_row(
        "Gitee 远程 & 分支",
        "[green]OK[/green]" if remote_url else "[yellow]NOT SET[/yellow]",
        f"{remote_url} | 当前分支: {cur_branch}" if remote_url else "尚未配置 origin 远程仓库",
    )
    table.add_row(
        "GITEE_TOKEN（自动PR）",
        "[green]OK[/green]" if settings.gitee_token else "[dim]OPTIONAL[/dim]",
        "已配置，可全自动 API 创建并合并 PR"
        if settings.gitee_token
        else "未配置时推送分支后会输出 Gitee 一键建 PR 链接；填入 .env 可实现 CLI 自动建/合并 PR",
    )
    console.print(table)


@app.command()
def schema(
    out_dir: Optional[Path] = typer.Option(None, "--out-dir", help="导出 JSON Schema 文件的目录"),
) -> None:
    """查看或导出 Planner / Codex / PostReview 的全部 JSON Schema 契约。"""
    schemas = {
        "planner_response.schema.json": PlannerResponse.model_json_schema(),
        "task_plan.schema.json": TaskPlan.model_json_schema(),
        "codex_execution_report.strict.schema.json": to_openai_strict_schema(CodexExecutionReport),
        "post_review_verdict.schema.json": PostReviewVerdict.model_json_schema(),
    }
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, content in schemas.items():
            (out_dir / name).write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[green]已导出 {len(schemas)} 个 Schema 文件至：{out_dir}[/green]")
    else:
        for name in schemas:
            console.print(f"- {name}")
        console.print("[dim]提示：加 --out-dir ./schemas 可导出完整 JSON 文件。[/dim]")


@app.command()
def run(
    goal: str = typer.Argument(..., help="本次小里程碑的一句话开发目标"),
    task_id: Optional[str] = typer.Option(None, "--task-id", help="自定义任务编号，如 TASK-001"),
    constraint: list[str] = typer.Option([], "--constraint", "-c", help="附加硬性约束，可重复传入"),
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
    plan_only: bool = typer.Option(False, "--plan-only", help="仅生成并自检计划，不调用 Codex 执行"),
    auto_approve: bool = typer.Option(False, "--auto-approve", help="跳过非高危计划的人工确认"),
    commit: bool = typer.Option(False, "--commit", help="验收 PASS 后自动执行 git commit"),
    no_rollback: bool = typer.Option(False, "--no-rollback", help="失败时不自动回滚，保留现场供手动排查"),
    mock: bool = typer.Option(False, "--mock", help="使用离线 MockPlanner/MockExecutor 演练完整状态机"),
) -> None:
    """运行完整闭环：Gemini 规划 → Layer1 自检 → 审批 → Codex 执行 → Layer2 硬检 → Layer3 复核。"""
    settings = BridgeSettings.load(repo)
    planner = MockPlanner() if mock else GeminiPlanner(settings)
    executor = MockExecutor(settings.repo_root) if mock else CodexCLIExecutor(settings)

    def _approve(plan: TaskPlan, pre_check: PreCheckReport, high_risks: list[str]) -> bool:
        _render_plan(plan, pre_check, high_risks)
        if auto_approve and not high_risks:
            console.print("[dim]已开启 --auto-approve 且无高危动作，自动放行。[/dim]")
            return True
        return typer.confirm("确认下发该结构化计划给 Codex 执行吗？", default=not bool(high_risks))

    orch = BridgeOrchestrator(
        settings=settings,
        planner=planner,
        executor=executor,
        on_status=lambda m: console.print(f"[cyan]{m}[/cyan]"),
    )
    outcome = orch.run_goal(
        goal=goal,
        task_id=task_id,
        extra_constraints=constraint or None,
        approval_cb=_approve,
        plan_only=plan_only,
        auto_commit=commit,
        rollback_on_fail=not no_rollback,
    )

    if outcome.status == "PLAN_ONLY" and outcome.final_plan:
        _render_plan(outcome.final_plan)
        console.print(f"[green]计划已保存：{outcome.run_dir / 'approved_plan.json'}[/green]")
        return

    if outcome.status == "NEED_USER_INFO":
        console.print("[bold yellow]Gemini 返回 need_more_context，需要人工补充以下信息：[/bold yellow]")
        for q in outcome.missing_questions or []:
            console.print(f"  ? {q}")
        raise typer.Exit(code=2)

    if outcome.status == "CANCELLED":
        console.print("[yellow]已由人工取消执行。[/yellow]")
        raise typer.Exit(code=0)

    if outcome.status == "PASS":
        console.print(
            Panel.fit(
                f"[bold green]PASS[/bold green] (共 {outcome.attempts} 轮)\n"
                f"一致度评分: {outcome.last_verdict.alignment_score if outcome.last_verdict else '-'}\n"
                f"产出存档: {outcome.run_dir}\n"
                f"复核结论: {outcome.last_verdict.next_action_summary if outcome.last_verdict else ''}",
                title=f"任务完成 - {outcome.task_id}",
            )
        )
        return

    console.print(
        Panel.fit(
            f"[bold red]{outcome.status}[/bold red] (尝试 {outcome.attempts} 轮, 已回滚={outcome.rolled_back})\n"
            f"偏差明细: {outcome.last_verdict.deviations if outcome.last_verdict else outcome.missing_questions}\n"
            f"存档目录: {outcome.run_dir}",
            title=f"任务中止 - {outcome.task_id}",
        )
    )
    raise typer.Exit(code=1)


@app.command("execute-plan")
def execute_plan(
    plan_file: Path = typer.Argument(..., exists=True, readable=True, help="已审批的 TaskPlan JSON 文件路径"),
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
    local_only: bool = typer.Option(
        False,
        "--local-only",
        help="模式 A：不调用外部 Gemini API，仅执行 Codex CLI + Layer 2 硬校验并落盘客观审计报告",
    ),
    commit: bool = typer.Option(False, "--commit", help="验收通过后自动 git commit"),
    no_rollback: bool = typer.Option(False, "--no-rollback", help="失败时不自动回滚"),
    mock: bool = typer.Option(False, "--mock", help="使用离线 Mock 跑通执行与复核"),
) -> None:
    """直接执行一份已保存的 approved_plan.json，并跑完校验闭环。"""
    settings = BridgeSettings.load(repo)
    plan = TaskPlan.model_validate_json(plan_file.read_text(encoding="utf-8"))
    _render_plan(plan)

    planner = MockPlanner() if (mock or local_only) else GeminiPlanner(settings)
    executor = MockExecutor(settings.repo_root) if mock else CodexCLIExecutor(settings)
    orch = BridgeOrchestrator(
        settings=settings,
        planner=planner,
        executor=executor,
        on_status=lambda m: console.print(f"[cyan]{m}[/cyan]"),
    )

    if local_only:
        outcome = orch.execute_plan_local_only(
            plan=plan,
            rollback_on_fail=not no_rollback,
        )
        audit = outcome.last_audit
        report = outcome.last_codex_report
        if outcome.status == "READY_FOR_LAYER3_REVIEW":
            console.print(
                Panel.fit(
                    f"[bold green]READY_FOR_LAYER3_REVIEW[/bold green]（Layer 2 硬校验全部通过）\n"
                    f"Codex 状态: {report.overall_status if report else '-'}\n"
                    f"变更文件: {audit.actual_changed_files if audit else []}\n"
                    f"客观审计存档: {outcome.run_dir}",
                    title=f"模式 A 执行完成 - {outcome.task_id}",
                )
            )
            return

        console.print(
            Panel.fit(
                f"[bold red]{outcome.status}[/bold red]（已回滚={outcome.rolled_back}）\n"
                f"Codex 状态: {report.overall_status if report else '-'} ({report.deviation_reason if report else ''})\n"
                f"越界文件: {audit.out_of_scope_files if audit else []}\n"
                f"验收全部通过: {audit.all_verifications_passed if audit else False}\n"
                f"客观审计存档: {outcome.run_dir}",
                title=f"模式 A 拦截中止 - {outcome.task_id}",
            )
        )
        raise typer.Exit(code=1)

    outcome = orch.execute_approved_plan(
        plan=plan,
        auto_commit=commit,
        rollback_on_fail=not no_rollback,
    )
    if outcome.status == "PASS":
        console.print(f"[bold green]PASS[/bold green] 存档位置：{outcome.run_dir}")
    else:
        console.print(f"[bold red]{outcome.status}[/bold red] 存档位置：{outcome.run_dir}")
        raise typer.Exit(code=1)


@app.command()
def rollback(
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认直接回滚到当前 HEAD"),
) -> None:
    """将工作区干净回滚至最近一次 Git HEAD 检查点并清理未跟踪文件。"""
    settings = BridgeSettings.load(repo)
    snap = capture_snapshot(settings.repo_root)
    if not snap.is_git_repo or not snap.has_head:
        console.print("[red]当前目录不是有效 Git 仓库或尚无 HEAD 提交。[/red]")
        raise typer.Exit(code=1)

    if not yes and not typer.confirm(f"确认重置所有未提交修改并清理新增文件，回到 {snap.head_sha[:8]} 吗？", default=False):
        return
    # Force full reset to HEAD by clearing preexisting_dirty_files
    clean_snap = type(snap)(True, True, snap.head_sha, set())
    ok, msg = rollback_to_snapshot(settings.repo_root, clean_snap)
    console.print(f"[green]{msg}[/green]" if ok else f"[red]{msg}[/red]")
    if not ok:
        raise typer.Exit(code=1)


@app.command("start-task")
def start_task(
    task_id: str = typer.Argument(..., help="里程碑编号，如 stage1-task-01，将自动切出 feat/<task_id> 分支"),
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
    no_sync: bool = typer.Option(False, "--no-sync", help="切分支前不执行 git pull 同步远端基线"),
) -> None:
    """从最新 master 切出特性分支 feat/<task_id>，强制执行 PR 合并规范。"""
    settings = BridgeSettings.load(repo)
    clean_slug = task_id.strip().lower().replace("_", "-").replace(" ", "-")
    branch_name = clean_slug if clean_slug.startswith(("feat/", "fix/", "chore/")) else f"feat/{clean_slug}"
    ok, msg = start_feature_branch(
        settings.repo_root,
        branch_name=branch_name,
        base_branch=settings.git_base_branch,
        sync_remote=not no_sync,
    )
    console.print(f"[green]{msg}[/green]" if ok else f"[red]{msg}[/red]")
    if not ok:
        raise typer.Exit(code=1)


@app.command("push-pr")
def push_pr(
    title: str = typer.Option(..., "--title", "-t", help="PR 标题，例如 '[STAGE1-TASK-01] 搭建 4 个留学资产库'"),
    body: str = typer.Option("", "--body", "-b", help="PR 变更说明与验收摘要"),
    auto_commit_all: bool = typer.Option(False, "--commit-all", help="推送前自动提交当前分支上所有未提交文件"),
    merge: bool = typer.Option(False, "--merge", help="创建 PR 后立即调用 Gitee API 合并并同步回 master（需 GITEE_TOKEN）"),
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
) -> None:
    """将当前特性分支推送至 Gitee 并创建 Pull Request（禁止直接推送 master）。"""
    settings = BridgeSettings.load(repo)
    if auto_commit_all:
        dirty = sorted(get_dirty_files(settings.repo_root))
        if dirty:
            ok_c, msg_c = commit_task_changes(settings.repo_root, get_current_branch(settings.repo_root), title, dirty)
            console.print(f"[cyan]{msg_c}[/cyan]")
            if not ok_c:
                raise typer.Exit(code=1)

    ok, branch, msg = push_feature_branch(settings.repo_root, base_branch=settings.git_base_branch)
    console.print(f"[green]{msg}[/green]" if ok else f"[red]{msg}[/red]")
    if not ok:
        raise typer.Exit(code=1)

    remote_url = get_remote_url(settings.repo_root) or ""
    parsed = parse_gitee_remote(remote_url)
    owner = parsed[0] if parsed else settings.gitee_owner
    repo_name = parsed[1] if parsed else settings.gitee_repo

    if not settings.gitee_token:
        pr_url = build_new_pr_web_url(owner, repo_name, branch, settings.git_base_branch)
        console.print(
            Panel.fit(
                f"分支 [bold cyan]{branch}[/bold cyan] 已推送到 Gitee！\n"
                f"当前 `.env` 未配置 `GITEE_TOKEN`，请点开下方链接一键创建并合并 PR：\n"
                f"[bold green]{pr_url}[/bold green]\n\n"
                f"[dim]提示：在 Gitee 个人设置 → 私人令牌 生成 Token 并填入 .env 的 GITEE_TOKEN，后续即可 CLI 全自动创建与合并 PR。[/dim]",
                title="Gitee PR 发起链接",
            )
        )
        return

    pr = create_gitee_pr(
        owner=owner,
        repo=repo_name,
        access_token=settings.gitee_token,
        title=title,
        head_branch=branch,
        base_branch=settings.git_base_branch,
        body=body or f"由 Gemini -> Codex 桥接工作流自动提交（分支 `{branch}`）。",
    )
    console.print(f"[bold green]已自动创建 Gitee PR #{pr.number}[/bold green]: {pr.html_url}")

    if merge:
        merge_gitee_pr(
            owner=owner,
            repo=repo_name,
            access_token=settings.gitee_token,
            pr_number=pr.number,
            title=title,
        )
        ok_sync, sync_msg = sync_base_after_merge(
            settings.repo_root,
            base_branch=settings.git_base_branch,
            merged_branch=branch,
        )
        console.print(f"[bold green]已合并 PR #{pr.number}[/bold green]；{sync_msg}")
        if not ok_sync:
            raise typer.Exit(code=1)


@app.command("pr-merge")
def pr_merge(
    pr_number: int = typer.Argument(..., help="Gitee PR 编号"),
    branch: Optional[str] = typer.Option(None, "--branch", help="合并后顺手清理的本地特性分支名"),
    repo: Optional[Path] = typer.Option(None, "--repo", help="仓库根目录，默认当前目录"),
) -> None:
    """调用 Gitee OpenAPI v5 合并指定 PR，并自动切回同步最新 master。"""
    settings = BridgeSettings.load(repo)
    if not settings.gitee_token:
        console.print("[red]缺少 GITEE_TOKEN，请在 .env 中配置 Gitee 私人令牌后再执行自动合并。[/red]")
        raise typer.Exit(code=1)

    remote_url = get_remote_url(settings.repo_root) or ""
    parsed = parse_gitee_remote(remote_url)
    owner = parsed[0] if parsed else settings.gitee_owner
    repo_name = parsed[1] if parsed else settings.gitee_repo

    cur_branch = branch or get_current_branch(settings.repo_root)
    merge_gitee_pr(
        owner=owner,
        repo=repo_name,
        access_token=settings.gitee_token,
        pr_number=pr_number,
    )
    ok_sync, sync_msg = sync_base_after_merge(
        settings.repo_root,
        base_branch=settings.git_base_branch,
        merged_branch=cur_branch if cur_branch != settings.git_base_branch else None,
    )
    console.print(f"[bold green]PR #{pr_number} 合并成功！[/bold green] {sync_msg}")
    if not ok_sync:
        raise typer.Exit(code=1)
