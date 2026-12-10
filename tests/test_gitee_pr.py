import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from dev_bridge.git_guard import get_current_branch, push_feature_branch, start_feature_branch
from dev_bridge.gitee_pr import build_new_pr_web_url, create_gitee_pr, merge_gitee_pr, parse_gitee_remote


def test_parse_gitee_remote_and_web_url() -> None:
    assert parse_gitee_remote("https://gitee.com/bigbigstranger/study-abroad-application-essay.git") == (
        "bigbigstranger",
        "study-abroad-application-essay",
    )
    assert parse_gitee_remote("git@gitee.com:bigbigstranger/study-abroad-application-essay.git") == (
        "bigbigstranger",
        "study-abroad-application-essay",
    )
    url = build_new_pr_web_url("bigbigstranger", "study-abroad-application-essay", "feat/task-01", "master")
    assert url == (
        "https://gitee.com/bigbigstranger/study-abroad-application-essay/pull/new/"
        "bigbigstranger:feat/task-01...bigbigstranger:master"
    )


def test_refuses_direct_push_to_master(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-b", "master"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=str(tmp_path), check=True)
    (tmp_path / "a.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), check=True, capture_output=True)

    ok, branch, msg = push_feature_branch(tmp_path, base_branch="master")
    assert ok is False
    assert branch == "master"
    assert "禁止直接推送" in msg

    ok_sw, _ = start_feature_branch(tmp_path, "feat/task-01", base_branch="master", sync_remote=False)
    assert ok_sw is True
    assert get_current_branch(tmp_path) == "feat/task-01"


def test_create_and_merge_gitee_pr_api_calls() -> None:
    fake_resp_create = MagicMock()
    fake_resp_create.read.return_value = json.dumps(
        {
            "number": 7,
            "html_url": "https://gitee.com/bigbigstranger/study-abroad-application-essay/pulls/7",
            "title": "[TASK-01] demo",
            "state": "open",
        }
    ).encode("utf-8")
    fake_resp_create.__enter__.return_value = fake_resp_create

    with patch("urllib.request.urlopen", return_value=fake_resp_create) as mock_open:
        pr = create_gitee_pr(
            owner="bigbigstranger",
            repo="study-abroad-application-essay",
            access_token="tok",
            title="[TASK-01] demo",
            head_branch="feat/task-01",
            base_branch="master",
            body="summary",
        )
        assert pr.number == 7
        assert mock_open.called

    fake_resp_merge = MagicMock()
    fake_resp_merge.read.return_value = json.dumps({"merged": True}).encode("utf-8")
    fake_resp_merge.__enter__.return_value = fake_resp_merge

    with patch("urllib.request.urlopen", return_value=fake_resp_merge) as mock_merge:
        res = merge_gitee_pr(
            owner="bigbigstranger",
            repo="study-abroad-application-essay",
            access_token="tok",
            pr_number=7,
        )
        assert res["merged"] is True
        assert mock_merge.called
