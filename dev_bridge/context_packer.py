from __future__ import annotations

import ast
from pathlib import Path

IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".bridge_runs",
    "node_modules",
    "dist",
    "build",
    ".mypy_cache",
    ".ruff_cache",
}

ALWAYS_INCLUDE_CONFIGS = (
    "pyproject.toml",
    "package.json",
    ".codex/AGENTS.md",
)


def _is_ignored(rel_parts: tuple[str, ...]) -> bool:
    return any(part in IGNORED_DIRS or part.endswith(".egg-info") for part in rel_parts)


def build_repo_tree(repo_root: Path, max_files: int = 200) -> str:
    """Build a compact repository file tree string."""
    entries: list[str] = []
    for path in sorted(repo_root.rglob("*")):
        rel = path.relative_to(repo_root)
        if _is_ignored(rel.parts):
            continue
        rel_str = rel.as_posix()
        entries.append(f"{rel_str}/" if path.is_dir() else rel_str)
        if len(entries) >= max_files:
            entries.append("... (truncated)")
            break
    return "\n".join(entries) if entries else "(empty repository)"


def extract_python_ast_summary(file_path: Path) -> str:
    """Extract top-level classes, functions, and signatures from a Python file."""
    try:
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except Exception:
        return ""

    lines: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [
                n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            methods_str = f" methods=[{', '.join(methods[:12])}]" if methods else ""
            lines.append(f"  class {node.name}{methods_str}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            lines.append(f"  {prefix} {node.name}({', '.join(args)})")
    return "\n".join(lines)


def pack_repository_context(
    repo_root: Path,
    requested_files: list[str] | None = None,
    max_file_chars: int = 12000,
) -> str:
    """
    Pack deterministic context for Gemini Planner:
    1. Repo tree
    2. Key project configs
    3. Python AST symbol skeleton
    4. Full text of explicitly requested files (for need_more_context loop)
    """
    sections: list[str] = []
    sections.append(f"## 仓库目录树\n```\n{build_repo_tree(repo_root)}\n```")

    # Include key config files if present
    config_blocks: list[str] = []
    for cfg in ALWAYS_INCLUDE_CONFIGS:
        p = repo_root / cfg
        if p.is_file():
            content = p.read_text(encoding="utf-8", errors="replace")[:max_file_chars]
            config_blocks.append(f"### {cfg}\n```\n{content}\n```")
    if config_blocks:
        sections.append("## 核心配置与约束\n" + "\n\n".join(config_blocks))

    # Python AST signatures across repo (skip tests/ and dev_bridge/ noise only if needed; keep compact)
    ast_blocks: list[str] = []
    for py_file in sorted(repo_root.rglob("*.py")):
        rel = py_file.relative_to(repo_root)
        if _is_ignored(rel.parts):
            continue
        summary = extract_python_ast_summary(py_file)
        if summary:
            ast_blocks.append(f"- {rel.as_posix()}:\n{summary}")
    if ast_blocks:
        sections.append("## Python 代码符号骨架（AST）\n" + "\n".join(ast_blocks[:80]))

    # Explicitly requested files (strictly bounded inside repo_root)
    if requested_files:
        file_blocks: list[str] = []
        root_resolved = repo_root.resolve()
        for rel_path in requested_files:
            clean_rel = rel_path.replace("\\", "/")
            while clean_rel.startswith("./"):
                clean_rel = clean_rel[2:]
            target = (root_resolved / clean_rel).resolve()
            if not target.is_relative_to(root_resolved):
                file_blocks.append(f"### {clean_rel}\n(拒绝读取：路径越界)")
                continue
            if not target.is_file():
                file_blocks.append(f"### {clean_rel}\n(文件当前不存在，如需创建请使用 create_file)")
                continue
            content = target.read_text(encoding="utf-8", errors="replace")
            if len(content) > max_file_chars:
                content = content[:max_file_chars] + "\n... (truncated)"
            file_blocks.append(f"### {clean_rel}\n```\n{content}\n```")
        sections.append("## 按需补充的文件全文\n" + "\n\n".join(file_blocks))

    return "\n\n".join(sections)
