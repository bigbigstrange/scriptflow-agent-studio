import shutil
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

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
            yield http
    finally:
        shutil.rmtree(root)


def test_admin_vs_member_detection_and_spoof_resistance(client):
    for path in ("/api/auth/me", "/api/health"):
        local = client.get(path).json()
        assert local["role"] == "admin" and local["is_admin"] is True
        assert local["operator_name"] == "管理员（本机）"
        member = client.get(path, headers=MEMBER).json()
        assert member["role"] == "member" and member["is_admin"] is False
        assert member["client_ip"] == MEMBER_IP and member["operator_name"] == NAME

    preview = client.get("/api/auth/me", headers={"X-Forwarded-Host": MEMBER["X-Forwarded-Host"]}).json()
    assert preview["role"] == "member" and preview["client_ip"] == "127.0.0.1"
    headers = {"X-Forwarded-For": "127.0.0.1", "X-Real-Client-IP": "192.168.61.99"}
    actor = client.get("/api/auth/me", headers=headers).json()
    assert actor["role"] == "member" and actor["client_ip"] == "192.168.61.99"
    assert client.get("/api/audit/logs", headers=MEMBER).status_code == 403

    with TestClient(client.app, client=(MEMBER_IP, 41001)) as direct:
        headers = {"X-Real-Client-IP": "127.0.0.1", "X-Forwarded-For": "127.0.0.1",
                   "X-Forwarded-Host": "localhost"}
        actor = direct.get("/api/auth/me", headers=headers).json()
        assert actor["role"] == "member" and actor["client_ip"] == MEMBER_IP
        assert direct.get("/api/audit/logs", headers=headers).status_code == 403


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
    post("/api/export/docx", json={"title": title, "architecture_id": arch, "paragraphs": saved["paragraphs"]})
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
        assert (row["action_label"], row["title"]) == expected[row["action"]]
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
    assert revision["action"] == "revise_script" and revision["detail"] == instruction
    assert (revision["input_tokens"], revision["output_tokens"], revision["thoughts_tokens"]) == (135, 22, 3)
    assert selected["summary"]["filtered_count"] == 1 and selected["summary"]["filtered_cost_cny"] == 0.1234
    assert client.get("/api/audit/logs", params={"operator": "另一位同事"}).json()["records"] == []


def test_lan_admin_login_cookie_and_switch_back_to_member(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSCODE", "secret-99")
    client.headers.update(MEMBER)
    assert client.get("/api/audit/logs").status_code == 403
    denied = client.post("/api/auth/admin-login", json={"passcode": "wrong"})
    assert denied.status_code == 401

    login = client.post("/api/auth/admin-login", json={"passcode": "secret-99"})
    assert login.status_code == 200
    assert login.cookies.get("link_admin_session")
    assert any(header.startswith("link_admin_session=") and "httponly" in header.lower()
               for header in login.headers.get_list("set-cookie"))
    assert client.get("/api/health").json()["is_admin"] is True
    assert client.get("/api/audit/logs").status_code == 200

    assert client.post("/api/auth/switch-member").status_code == 200
    assert client.get("/api/health").json()["is_admin"] is False
    assert client.get("/api/audit/logs").status_code == 403

    forged = client.get("/api/audit/logs", headers={"Cookie": "link_admin_session=fake"})
    assert forged.status_code == 403


def test_audit_log_detail_returns_script_body_and_blocks_member(client):
    topic = "英国留学申请"
    response = client.post("/api/generate-batch", headers=MEMBER, json={
        "mode": "mock", "topic": topic, "architecture_ids": ["onion_four_layers"],
    })
    assert response.status_code == 200, response.text
    job = response.json()
    deadline = time.monotonic() + 15
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/generate-batch/{job['job_id']}", headers=MEMBER).json()
    assert job["status"] == "done", job
    body = job["items"][0]["script"]["body"]
    assert body.strip()

    logs = client.get("/api/audit/logs")
    assert logs.status_code == 200
    record, = logs.json()["records"]
    assert record["has_content"] is True
    assert "script_body" not in record

    path = f"/api/audit/logs/{record['id']}"
    response = client.get(path)
    assert response.status_code == 200
    detail = response.json()
    assert detail["script_body"] == body
    assert detail["topic"] == topic
    assert detail["has_content"] is True
    assert client.get(path, headers=MEMBER).status_code == 403
    assert client.get("/api/audit/logs/missing").status_code == 404


def test_local_admin_records_are_always_hidden_from_audit_logs(client):
    # 本机管理员（未传昵称 -> 管理员（本机））执行一次操作
    save_local = client.post("/api/history", json={
        "id": "local-admin-script",
        "title": "本机测试稿",
        "architectureId": "onion_four_layers",
        "paragraphs": [{"id": "p1", "label": "开头", "text": "正文", "locked": False}],
    })
    assert save_local.status_code == 200
    # 成员执行一次操作
    save_member = client.post("/api/history", headers=MEMBER, json={
        "id": "member-script",
        "title": "同事正式稿",
        "architectureId": "onion_four_layers",
        "paragraphs": [{"id": "p1", "label": "开头", "text": "正文", "locked": False}],
    })
    assert save_member.status_code == 200

    logs = client.get("/api/audit/logs").json()
    assert logs["operators"] == [NAME]
    assert all(r["operator_name"] != "管理员（本机）" for r in logs["records"])
    assert len(logs["records"]) == 1
    assert logs["records"][0]["title"] == "同事正式稿"
    assert logs["summary"]["today_count"] == 1
    assert logs["summary"]["filtered_count"] == 1
    # 按操作人筛选「管理员（本机）」也必须为空
    filtered = client.get("/api/audit/logs", params={"operator": "管理员（本机）"}).json()
    assert filtered["records"] == []
