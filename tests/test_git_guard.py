import subprocess
from pathlib import Path

from dev_bridge.git_guard import (
    audit_file_scope,
    capture_snapshot,
    get_changed_files_since,
    rollback_to_snapshot,
)


def _init_temp_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(repo), check=True)
    (repo / "base.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


def test_git_scope_audit_and_rollback(tmp_path: Path) -> None:
    _init_temp_git_repo(tmp_path)
    snap = capture_snapshot(tmp_path)
    assert snap.is_git_repo is True
    assert snap.has_head is True

    # Touch 1 planned file + 1 unauthorized file
    (tmp_path / "allowed.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "sneaky.py").write_text("y = 2\n", encoding="utf-8")

    changed = get_changed_files_since(tmp_path, snap)
    assert changed == ["allowed.py", "sneaky.py"]

    out_of_scope, missing, ok = audit_file_scope({"allowed.py"}, changed)
    assert ok is False
    assert out_of_scope == ["sneaky.py"]
    assert missing == []

    rb_ok, _msg = rollback_to_snapshot(tmp_path, snap)
    assert rb_ok is True
    assert not (tmp_path / "allowed.py").exists()
    assert not (tmp_path / "sneaky.py").exists()
    assert (tmp_path / "base.txt").read_text(encoding="utf-8") == "v1\n"
