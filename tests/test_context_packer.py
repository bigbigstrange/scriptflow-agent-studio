from pathlib import Path

from dev_bridge.context_packer import build_repo_tree, extract_python_ast_summary, pack_repository_context


def test_context_packer_extracts_ast_and_requested_files(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    sample_py = tmp_path / "app" / "router.py"
    sample_py.write_text(
        "class TopicRouter:\n"
        "    def route(self, topic: str) -> str:\n"
        "        return topic\n\n"
        "def helper(x, y):\n"
        "    return x + y\n",
        encoding="utf-8",
    )
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "ignored.py").write_text("def hidden(): pass\n", encoding="utf-8")

    tree = build_repo_tree(tmp_path)
    assert "app/router.py" in tree
    assert ".venv" not in tree

    ast_summary = extract_python_ast_summary(sample_py)
    assert "class TopicRouter" in ast_summary
    assert "def helper(x, y)" in ast_summary

    packed = pack_repository_context(tmp_path, requested_files=["app/router.py", "../outside.txt"])
    assert "return topic" in packed
    assert "拒绝读取：路径越界" in packed
