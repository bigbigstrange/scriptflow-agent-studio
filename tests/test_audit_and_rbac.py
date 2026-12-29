import shutil
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from team_client import login_headers, sign_in

from app import server


MEMBER_IP = "192.168.61.88"
NAME = "同事小林"
MEMBER = {"X-Real-Client-IP": MEMBER_IP, "X-Forwarded-Host": "192.168.61.213:3088",
          "X-Operator-Name": quote(NAME)}


@pytest.fixture
def client():
    root = Path(".bridge_runs/test_audit_and_rbac") / uuid4().hex
    root.mkdir(parents=True)
    try:
        app = server.create_app(root / "history.json", root / "kb", root / "audit.json")
        with TestClient(app, base_url="http://localhost:3088", client=("127.0.0.1", 41000)) as http:
            sign_in(http, display=NAME)
            MEMBER.update(login_headers(app, "member", display=NAME))
            yield http
    finally:
        shutil.rmtree(root)


def test_spoofed_headers_and_passcode_cannot_grant_access(client):
    guest = TestClient(client.app)
    guest.headers.update({"X-Real-Client-IP": "127.0.0.1", "X-Operator-Name": "admin"})
    assert guest.get("/api/health").json()["is_admin"] is False
    assert guest.post("/api/auth/admin-login", json={"passcode": "admin"}).status_code == 401
    assert guest.get("/api/history").status_code == 401
    assert guest.get("/api/audit/logs", headers=MEMBER).status_code == 403
    cookie = dict(client.cookies)
    client.post("/api/auth/switch-member")
    guest.cookies.update(cookie)
    assert guest.get("/api/admin/members").status_code == 401


def test_all_six_actions_logged_and_summarized_for_admin(client, monkeypatch):
    # Supply known model usage while exercising the full offline HTTP workflow.
    revise = server._revise_full_script
    def metered_revision(*args):
        title, body, conversation, usage = revise(*args)
        return title, body, conversation, {**usage, "cost_cny": 0.1234, "cost_usd": 0.017021,
                                           "input_tokens": 135, "output_tokens": 22, "thoughts_tokens": 3}

    monkeypatch.setattr(server, "_revise_full_script", metered_revision)

    def post(path, **kwargs):
        response = client.post(path, headers=MEMBER, **kwargs)
        assert response.status_code == 200, response.text
        return response

    arch = "onion_four_layers"
    job = post("/api/generate-batch", json={"mode": "mock", "topic": "英国留学申请",
                                            "architecture_ids": [arch]}).json()
    deadline = time.monotonic() + 15
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/generate-batch/{job['job_id']}", headers=MEMBER).json()
    assert job["status"] == "done", job
    script = job["items"][0]["script"]
    instruction = "请把开头写短一些"
    revised = post("/api/revise-script", json={"mode": "mock", "title": script["title"],
                   "body": script["body"], "architecture_id": arch, "instruction": instruction}).json()
    title = revised["title"]
    saved = post("/api/history", json={"id": "audit-sample", "title": title, "architectureId": arch,
                                       "paragraphs": revised["paragraphs"]}).json()
    post("/api/export/docx", json={"script_id": saved["id"], "title": title, "architecture_id": arch, "paragraphs": saved["paragraphs"]})
    # 普通成员不可访问/上传知识库（403），管理员可正常上传知识库
    assert client.post("/api/kb/upload", headers=MEMBER, data={"category_id": "study_library", "subfolder": "资料"},
                       files={"file": ("notes.txt", b"sample", "text/plain")}).status_code == 403
    assert client.post("/api/kb/upload", headers={"X-Operator-Name": quote(NAME)},
                       data={"category_id": "study_library", "subfolder": "资料"},
                       files={"file": ("notes.txt", b"sample", "text/plain")}).status_code == 200
    assert client.delete(f"/api/history/{saved['id']}", headers=MEMBER).status_code == 200

    logs = client.get("/api/audit/logs").json()
    expected = {"generate_script": ("生成文稿", script["title"]), "revise_script": ("修改此稿", title),
                "save_script": ("保存文稿", title), "delete_script": ("删除文稿", title),
                "export_docx": ("导出 Word", title), "upload_kb": ("上传知识库", "notes.txt")}
    rows = logs["records"]
    assert logs["operators"] == [NAME]
    assert len(rows) == len(expected) and {r["action"] for r in rows} == set(expected)
    assert rows == sorted(rows, key=lambda r: r["timestamp"], reverse=True)
    for row in rows:
        assert row["action_label"] == expected[row["action"]][0]
        assert not any(row.get(k) for k in ("title", "script_body", "topic", "detail"))
        assert not client.get("/api/audit/logs/" + row["id"]).json()["has_content"]
        assert row["operator_name"] == NAME
        if row["action"] == "upload_kb":
            assert row["role"] == "admin"
        else:
            assert (row["client_ip"], row["role"]) == (MEMBER_IP, "member")
        assert row["elapsed_seconds"] >= 0 and row["status"] == "success"
    for period in ("today", "month", "filtered"):
        assert logs["summary"][f"{period}_count"] == 6
        assert logs["summary"][f"{period}_cost_cny"] == 0.1234
        assert logs["summary"][f"{period}_cost_usd"] == 0.017021

    selected = client.get("/api/audit/logs", params={"operator": NAME, "action": "revise_script"}).json()
    revision, = selected["records"]
    assert revision["action"] == "revise_script" and not revision["detail"]
    assert (revision["input_tokens"], revision["output_tokens"], revision["thoughts_tokens"]) == (135, 22, 3)
    assert selected["summary"]["filtered_count"] == 1 and selected["summary"]["filtered_cost_cny"] == 0.1234
    assert client.get("/api/audit/logs", params={"operator": "另一位同事"}).json()["records"] == []
