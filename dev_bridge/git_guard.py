from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GitSnapshot:
    is_git_repo: bool
    has_head: bool
    head_sha: str | None
    preexisting_dirty_files: set[str]


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def is_git_repo(repo_root: Path) -> bool:
    res = _run_git(repo_root, "rev-parse", "--is-inside-work-tree")
    return res.returncode == 0 and res.stdout.strip() == "true"


def get_head_sha(repo_root: Path) -> str | None:
    res = _run_git(repo_root, "rev-parse", "--verify", "HEAD")
    return res.stdout.strip() if res.returncode == 0 else None


INTERNAL_IGNORED_PREFIXES = (".bridge_runs/", ".bridge_runs")


def normalize_rel_path(path_str: str) -> str:
    p = path_str.strip('"').replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _is_internal_artifact(rel_path: str) -> bool:
    return rel_path == ".bridge_runs" or rel_path.startswith(".bridge_runs/")


def get_dirty_files(repo_root: Path) -> set[str]:
    """Return normalized repo-relative paths of all modified, staged, deleted, or untracked files."""
    res = _run_git(repo_root, "status", "--porcelain", "-uall")
    if res.returncode != 0:
        return set()

    files: set[str] = set()
    for raw_line in res.stdout.splitlines():
        if not raw_line.strip():
            continue
        # Format: XY <path>  or  XY <old> -> <new>
        path_part = raw_line[3:].strip()
        if " -> " in path_part:
            old_p, new_p = path_part.split(" -> ", 1)
            for p in (old_p, new_p):
                norm = normalize_rel_path(p)
                if not _is_internal_artifact(norm):
                    files.add(norm)
        else:
            norm = normalize_rel_path(path_part)
            if not _is_internal_artifact(norm):
                files.add(norm)
    return files


def capture_snapshot(repo_root: Path) -> GitSnapshot:
    repo_ok = is_git_repo(repo_root)
    if not repo_ok:
        return GitSnapshot(False, False, None, set())
    head = get_head_sha(repo_root)
    dirty = get_dirty_files(repo_root)
    return GitSnapshot(True, head is not None, head, dirty)


def get_changed_files_since(repo_root: Path, snapshot: GitSnapshot) -> list[str]:
    """Return files changed or created since snapshot (excluding pre-existing dirty files)."""
    current = get_dirty_files(repo_root)
    delta = current - snapshot.preexisting_dirty_files
    return sorted(delta)


def get_git_diff(repo_root: Path, max_chars: int = 16000) -> str:
    """Return combined unstaged + staged diff plus untracked file list."""
    parts: list[str] = []
    staged = _run_git(repo_root, "diff", "--cached")
    if staged.stdout.strip():
        parts.append("--- STAGED DIFF ---\n" + staged.stdout.strip())
    unstaged = _run_git(repo_root, "diff")
    if unstaged.stdout.strip():
        parts.append("--- UNSTAGED DIFF ---\n" + unstaged.stdout.strip())
    untracked = _run_git(repo_root, "ls-files", "--others", "--exclude-standard")
    if untracked.stdout.strip():
        parts.append("--- UNTRACKED FILES ---\n" + untracked.stdout.strip())

    combined = "\n\n".join(parts) if parts else "(no git diff)"
    if len(combined) > max_chars:
        return combined[:max_chars] + "\n... (diff truncated)"
    return combined


def audit_file_scope(
    planned_targets: set[str],
    actual_changed: list[str],
) -> tuple[list[str], list[str], bool]:
    """
    Deterministic hard check:
    - out_of_scope: files touched by Codex that were NOT declared in plan steps[].target
    - missing_planned: planned targets that show no change (advisory; may be valid for idempotent steps)
    """
    normalized_planned = {normalize_rel_path(p) for p in planned_targets}
    normalized_actual = {normalize_rel_path(p) for p in actual_changed}

    out_of_scope = sorted(normalized_actual - normalized_planned)
    missing_planned = sorted(normalized_planned - normalized_actual)
    return out_of_scope, missing_planned, len(out_of_scope) == 0


def rollback_to_snapshot(repo_root: Path, snapshot: GitSnapshot) -> tuple[bool, str]:
    """
    Safely rollback files created/modified during a failed run without destroying
    pre-existing dirty files outside this run.
    """
    if not snapshot.is_git_repo:
        return False, "当前目录不是 Git 仓库，无法自动回滚。"

    if snapshot.preexisting_dirty_files:
        # Selective rollback: only revert/remove files newly touched during this run
        newly_touched = get_changed_files_since(repo_root, snapshot)
        for rel in newly_touched:
            abs_p = repo_root / rel
            tracked = _run_git(repo_root, "ls-files", "--error-unmatch", rel).returncode == 0
            if tracked:
                _run_git(repo_root, "checkout", "--", rel)
            elif abs_p.exists() and abs_p.is_file():
                abs_p.unlink()
        return True, f"已精准回滚本次涉及的 {len(newly_touched)} 个文件（保留了任务前原有未提交改动）。"

    if snapshot.has_head and snapshot.head_sha:
        res_reset = _run_git(repo_root, "reset", "--hard", snapshot.head_sha)
        res_clean = _run_git(repo_root, "clean", "-fd", "-e", ".bridge_runs")
        if res_reset.returncode == 0 and res_clean.returncode == 0:
            return True, f"已干净回滚至检查点 {snapshot.head_sha[:8]} 并清理新增未跟踪文件。"
        return False, f"回滚失败: {res_reset.stderr} {res_clean.stderr}"

    return False, "仓库尚无初始提交（HEAD 不存在），请先执行一次 git commit。"


def commit_task_changes(repo_root: Path, task_id: str, summary: str, files: list[str]) -> tuple[bool, str]:
    if not files:
        return False, "没有可提交的改动文件。"
    res_add = _run_git(repo_root, "add", "--", *files)
    if res_add.returncode != 0:
        return False, f"git add 失败: {res_add.stderr}"
    msg = f"[{task_id}] {summary[:72]}"
    res_commit = _run_git(repo_root, "commit", "-m", msg)
    if res_commit.returncode != 0:
        return False, f"git commit 失败: {res_commit.stderr}"
    sha = get_head_sha(repo_root) or ""
    return True, f"已自动提交检查点 {sha[:8]}: {msg}"


def get_current_branch(repo_root: Path) -> str:
    res = _run_git(repo_root, "branch", "--show-current")
    return res.stdout.strip() if res.returncode == 0 else ""


def get_remote_url(repo_root: Path, remote: str = "origin") -> str | None:
    res = _run_git(repo_root, "remote", "get-url", remote)
    return res.stdout.strip() if res.returncode == 0 else None


def start_feature_branch(
    repo_root: Path,
    branch_name: str,
    base_branch: str = "master",
    sync_remote: bool = True,
) -> tuple[bool, str]:
    """Create and switch to a feature branch from base_branch to enforce PR-only workflow."""
    if branch_name in ("master", "main", base_branch):
        return False, f"禁止使用受保护分支名 '{branch_name}' 作为特性分支。"

    dirty = get_dirty_files(repo_root)
    if dirty:
        return False, f"工作区有未提交改动（{sorted(dirty)}），请先提交或回滚后再切分支。"

    cur = get_current_branch(repo_root)
    if cur != base_branch:
        res_co = _run_git(repo_root, "checkout", base_branch)
        if res_co.returncode != 0:
            return False, f"切换至基线分支 {base_branch} 失败: {res_co.stderr.strip()}"

    if sync_remote and get_remote_url(repo_root):
        _run_git(repo_root, "pull", "--ff-only", "origin", base_branch)

    # Checkout existing or create new feature branch
    exists = _run_git(repo_root, "rev-parse", "--verify", f"refs/heads/{branch_name}").returncode == 0
    if exists:
        res_sw = _run_git(repo_root, "checkout", branch_name)
    else:
        res_sw = _run_git(repo_root, "checkout", "-b", branch_name)

    if res_sw.returncode != 0:
        return False, f"切出特性分支 {branch_name} 失败: {res_sw.stderr.strip()}"
    return True, f"已就绪特性分支：{branch_name}（基于 {base_branch}）"


def push_feature_branch(
    repo_root: Path,
    base_branch: str = "master",
    remote: str = "origin",
) -> tuple[bool, str, str]:
    """Push current non-protected branch to remote; refuses direct push to master/main."""
    branch = get_current_branch(repo_root)
    if not branch:
        return False, "", "当前处于 detached HEAD 状态，无法推送特性分支。"
    if branch in ("master", "main", base_branch):
        return False, branch, f"受保护分支 '{branch}' 禁止直接推送！请先用 `uv run bridge start-task` 切出特性分支后通过 PR 合并。"

    res = _run_git(repo_root, "push", "-u", remote, branch)
    if res.returncode != 0:
        return False, branch, f"推送分支 {branch} 失败: {(res.stderr or res.stdout).strip()}"
    return True, branch, f"已推送特性分支 {branch} 至 {remote}/{branch}"


def sync_base_after_merge(
    repo_root: Path,
    base_branch: str = "master",
    merged_branch: str | None = None,
) -> tuple[bool, str]:
    """Switch back to base_branch, fast-forward pull from origin, and prune merged local branch."""
    res_co = _run_git(repo_root, "checkout", base_branch)
    if res_co.returncode != 0:
        return False, f"切回 {base_branch} 失败: {res_co.stderr.strip()}"
    res_pull = _run_git(repo_root, "pull", "--ff-only", "origin", base_branch)
    if res_pull.returncode != 0:
        return False, f"拉取 origin/{base_branch} 失败: {res_pull.stderr.strip()}"
    if merged_branch and merged_branch not in ("master", "main", base_branch):
        _run_git(repo_root, "branch", "-d", merged_branch)
    return True, f"已同步最新 {base_branch}" + (f" 并清理已合并分支 {merged_branch}" if merged_branch else "")

