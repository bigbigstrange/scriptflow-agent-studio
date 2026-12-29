"""阶段 02 隔离矩阵。只创建合成账号，不取开发站 cookie 或外部模型。"""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.server import create_app
from team_client import sign_in


@pytest.fixture
def teams(tmp_path):
    api = create_app(accounts_path=tmp_path / "accounts.json")
    clients = []
    for name, role, team in (("alpha-admin", "admin", "alpha"), ("alice", "member", "alpha"),
                             ("bob", "member", "alpha"), ("beta-admin", "admin", "beta"),
                             ("charlie", "member", "beta")):
        client = TestClient(api)
        client.uid = sign_in(client, name, role, team, display="同名")["account_id"]
        clients.append(client)
    yield clients
    for client in clients:
        client.close()


def profile(owner, name):
    response = owner.post("/api/ip-profiles", json={"name": name, "knowledge_notes": "RAW_PRIVATE"})
    assert response.status_code == 200
    return response.json()["profile"]["profile_id"]


def batch(client, ip_id):
    return client.post("/api/generate-batch", json={
        "mode": "mock", "topic": "合成测试选题", "ip_profile_id": ip_id,
        "architecture_ids": ["onion_four_layers"],
    })


def test_team_boundary_and_read_only_review(teams):
    admin, a, b, other, c = teams
    assert {m["id"] for m in admin.get("/api/admin/members").json()["members"]} == {a.uid, b.uid, admin.uid}
    assert admin.put("/api/admin/members/" + c.uid, json={"enabled": False}).status_code == 404
    assert admin.delete("/api/admin/members/" + c.uid).status_code == 404
    assert a.get("/api/history", headers={"X-Workspace-Account": b.uid}).status_code == 409
    draft = {"id": "draft-a", "title": "PRIVATE-A", "tenantId": "beta", "ownerKey": b.uid,
             "paragraphs": [{"id": "p", "label": "测试", "text": "PRIVATE-TEXT"}]}
    saved = a.post("/api/history", json=draft).json()
    assert saved["ownerKey"] == a.uid and saved["tenantId"] == "alpha"
    assert saved["canExport"] and saved["canEdit"]
    assert b.post("/api/history", json={"id": "draft-b", "title": "PRIVATE-B"}).status_code == 200
    assert "PRIVATE-A" not in b.get("/api/history").text
    assert "PRIVATE-B" not in a.get("/api/history").text
    assert other.get("/api/history").json() == c.get("/api/history").json() == []
    viewed = admin.get("/api/history")
    assert viewed.headers["cache-control"] == "private, no-store"
    assert "PRIVATE-TEXT" not in viewed.text
    assert "PRIVATE-TEXT" in admin.get("/api/history/draft-a").text
    assert b.get("/api/history/draft-a").status_code == other.get("/api/history/draft-a").status_code == 404
    assert len(viewed.json()) == 2 and all(not x["canEdit"] and not x["canExport"] for x in viewed.json())
    export = {"script_id": "draft-a", "title": "测试", "paragraphs": draft["paragraphs"]}
    assert a.post("/api/export/docx", json=export).status_code == 200
    assert admin.post("/api/export/docx", json=draft).status_code == 403
    for reader in (b, admin):
        assert reader.post("/api/history", json=draft).status_code == 403
        assert reader.delete("/api/history/draft-a").status_code == 403
    for reader in (b, admin, other, c):
        assert reader.post("/api/export/docx", json=export).status_code == 404
        assert reader.post("/api/revise-script", json={**export, "body": "测试", "instruction": "改短", "mode": "mock"}).status_code == 404
    assert other.get("/api/audit/logs").json()["records"] == []
    assert b.get("/api/audit/access").status_code == 403
    entries = admin.get("/api/audit/access", params={"account_id": admin.uid, "resource": "history"}).json()
    assert {x["status"] for x in entries} == {200, 403}
    assert all(x["team_id"] == "alpha" and x["account_id"] == admin.uid for x in entries)
    assert "PRIVATE" not in admin.get("/api/audit/logs").text + admin.get("/api/audit/access").text
    assert other.get("/api/audit/access?resource=draft-a").json()[0]["status"] == 404


def test_shared_ip_owner_jobs_and_revocation(teams):
    admin, a, b, other, c = teams
    private = profile(a, "仅本人")
    second = profile(a, "第二个")
    shared = profile(admin, "团队 IP")
    assert "仅本人" in admin.get("/api/ip-profiles").text
    for reader in (b, other, c):
        assert "仅本人" not in reader.get("/api/ip-profiles").text
    for reader in (admin, b, other, c):
        assert batch(reader, private).status_code == 404
    grants = f"/api/ip-profiles/{shared}/grants"
    assert admin.put(grants, json=[c.uid]).status_code == 404
    assert b.put(grants, json=[b.uid]).status_code == 403
    assert admin.put(grants, json=[a.uid, b.uid]).status_code == 200
    assert "RAW_PRIVATE" not in b.get("/api/ip-profiles").text
    assert b.patch("/api/ip-profiles/" + shared, json={"name": "修改"}).status_code == 403
    payload = {"topic": "合成测试选题", "mode": "mock", "ip_profile_id": shared}
    prepared = a.post("/api/prepare-hooks", json=payload).json()
    generate = dict(payload, session_id=prepared["session_id"], selected_hook_option_id="A")
    assert b.post("/api/generate", json=generate).status_code == 404
    assert a.post("/api/generate", json={**generate, "ip_profile_id": second}).status_code == 403
    job = batch(a, shared).json()
    path = "/api/generate-batch/" + job["job_id"]
    for reader in (b, other, c):
        assert reader.get(path).status_code == 404
    assert admin.get(path).status_code == 200
    deadline = time.monotonic() + 8
    while a.get(path).json()["status"] == "running" and time.monotonic() < deadline:
        time.sleep(.02)
    assert a.get(path).json()["status"] == "done"
    export = {"job_id": job["job_id"], "title": "稿件", "paragraphs": []}
    assert admin.post("/api/export/docx", json=export).status_code == 404
    assert a.post("/api/export/docx", json=export).status_code == 200
    draft = {"id": "shared-result", "ipProfileId": shared, "title": "测试"}
    save_url = "/api/history?job_id=" + job["job_id"]
    assert a.post(save_url, json=draft).status_code == 200
    assert admin.get("/api/history/shared-result/markdown").status_code == 404
    assert a.get("/api/history/shared-result/markdown").status_code == 200
    assert admin.put(grants, json=[b.uid]).status_code == 200
    assert a.get(path).status_code == 404
    assert a.post("/api/generate", json=generate).status_code == 404
    assert admin.put(grants, json=[a.uid, b.uid]).status_code == 200
    assert a.get(path).status_code == 403
    assert a.post(save_url, json={**draft, "id": "expired"}).status_code == 403
    assert a.get("/api/history/shared-result/markdown").status_code == 403
    assert not a.get("/api/history").json()[0]["canEdit"]
    assert a.post("/api/rule-agent/extract", json={"script_id": "shared-result", "source_mode": "direct_edit",
                  "original_body": "已撤权", "user_note": "提炼", "mode": "mock"}).status_code == 403
    assert a.post("/api/export/docx", json=export).status_code == 403


def test_evidence_requires_approval_recipient_and_ip(teams, monkeypatch):
    from app.pipeline.engine import ScriptPipelineEngine

    admin, a, b, other, c = teams
    ip = "study_abroad_liying"
    query = "/api/materials/search?ip_id=" + ip + "&q=UK"
    def add(label):
        return a.post("/api/materials", json={"original": "UK-RAW-" + label}).json()["id"]
    pending, withdrawn, private, shared = [add(x) for x in ("PENDING", "REVOKED", "A", "AB")]
    assert len(admin.get("/api/materials").json()) == 4
    assert other.get("/api/materials").json() == b.get("/api/materials").json() == []
    for key, ids in ((withdrawn, [a.uid]), (private, [a.uid]), (shared, [a.uid, b.uid])):
        url = "/api/materials/" + key + "/review"
        review = dict(status="approved", version=1, redacted=True, permission="合成授权", account_ids=ids, ip_ids=[ip], snippet="UK 片段 " + key)
        assert other.put(url, json=review).status_code == 404
        assert b.put(url, json=review).status_code == 403
        assert admin.put(url, json=review).status_code == 200
    def revoke(key):
        assert admin.put("/api/materials/" + key + "/review", json={"status": "revoked", "version": 2}).status_code == 200
    revoke(withdrawn)
    for reader in (admin, other, c):
        assert reader.get(query).json() == []
    assert len(a.get(query).json()) == 2
    assert a.get(query.replace(ip, "general_creator")).json() == []
    assert len(b.get(query).json()) == 1 and shared in b.get(query).text
    original = ScriptPipelineEngine.prepare_hooks
    captured = []
    def capture(engine, request):
        result = original(engine, request)
        captured.append(json.dumps([request.model_dump(mode="json"), result[0].model_dump(mode="json")]))
        return result
    monkeypatch.setattr(ScriptPipelineEngine, "prepare_hooks", capture)
    args = {"topic": "UK 申请", "target_countries": ["UK"], "ip_profile_id": ip, "mode": "mock"}
    for user in (a, admin, b, c):
        assert user.post("/api/prepare-hooks", json=args).status_code == 200
    assert private in captured[0] and shared in captured[0] and shared in captured[2]
    assert all(private not in item for item in captured[1:])
    assert shared not in captured[1] + captured[3]
    assert not any(x in "".join(captured) for x in ("UK-RAW", pending, withdrawn))
    assert a.post("/api/history", json={"id": "source", "title": "test", "ipProfileId": ip}).status_code == 200
    revoke(private)
    assert private not in a.get(query).text
    assert a.post("/api/export/docx", json={"script_id": "source", "title": "test", "paragraphs": []}).status_code == 403


def test_rule_samples_are_bound_to_member_and_ip(teams, monkeypatch):
    from app import server

    admin, a, b, other, _ = teams
    first = profile(a, "第一身份")
    second = profile(a, "第二身份")
    marker = "ONLY-FIRST-IP"
    result = a.post("/api/rule-agent/proposals", json={
        "source_mode": "direct_edit", "original_body": "原文", "revised_body": "调整稿",
        "ip_profile_id": first, "operations": [
            {"op_type": "upsert_l1_rule", "target_scope": "l1", "new_text": marker, "tags": ["all"]},
        ],
    })
    assert result.status_code == 200
    assert marker in a.get("/api/rules/my", params={"ip_profile_id": first}).text
    assert marker not in a.get("/api/rules/my", params={"ip_profile_id": second}).text
    assert marker not in b.get("/api/rules/my").text
    assert marker in admin.get("/api/rules/admin/members").text
    assert marker not in other.get("/api/rules/admin/members").text
    assert b.get("/api/rules/my", params={"ip_profile_id": first}).status_code == 404
    captures = []
    original = server._engine

    def capture(*args, **kwargs):
        captures.append(kwargs["rule_bundle"].model_dump_json())
        return original(*args, **kwargs)

    monkeypatch.setattr(server, "_engine", capture)
    for client, ip in ((a, first), (a, second), (b, "general_creator"), (admin, "general_creator")):
        assert client.post("/api/prepare-hooks", json={"topic": "同题测试", "mode": "mock",
                                                      "ip_profile_id": ip}).status_code == 200
    assert marker in captures[0] and marker not in "".join(captures[1:])


def test_preexisting_accounts_and_records_are_not_auto_claimed(tmp_path):
    from app.account_store import AccountStore
    from app.history_store import HistoryStore, StoredScriptRecord

    path = tmp_path / "accounts.json"
    store = AccountStore(path)
    for name in ("old-admin", "old-writer"):
        store.create_account(name, name, "test-password", role="admin", team_id="")
    old = tmp_path / "history.json"
    HistoryStore(old, seed_if_empty=False).upsert_script(StoredScriptRecord(id="old", title="旧稿"))
    snapshots = path.read_bytes(), old.read_bytes()
    app = create_app(history_path=old, accounts_path=path)
    users = [TestClient(app), TestClient(app)]
    scopes = [sign_in(client, name)["team_id"] for client, name in zip(users, ("old-admin", "old-writer"))]
    assert scopes[0] != scopes[1]
    for client in users:
        assert client.get("/api/history").json() == []
        assert len(client.get("/api/admin/members").json()["members"]) == 1
    assert snapshots == (path.read_bytes(), old.read_bytes())


def test_grant_withdrawn_while_model_running(teams, monkeypatch):
    from threading import Event
    from app.pipeline.engine import ScriptPipelineEngine

    admin, a, b, _, _ = teams
    shared = profile(admin, "运行中撤权")
    grants = f"/api/ip-profiles/{shared}/grants"
    assert admin.put(grants, json=[a.uid]).status_code == 200
    running, resume, completed = Event(), Event(), Event()
    original = ScriptPipelineEngine.run_direct

    def hold(engine, *args, **kwargs):
        running.set()
        try:
            assert resume.wait(5)
            return original(engine, *args, **kwargs)
        finally:
            completed.set()

    monkeypatch.setattr(ScriptPipelineEngine, "run_direct", hold)
    job = batch(a, shared).json()
    path = "/api/generate-batch/" + job["job_id"]
    try:
        assert running.wait(5)
        assert admin.put(grants, json=[b.uid]).status_code == 200
        assert a.get(path).status_code == 404
        assert b.get(path).status_code == 404
    finally:
        resume.set()
    assert completed.wait(5)
    deadline = time.monotonic() + 5
    while admin.get(path).json()["status"] == "running" and time.monotonic() < deadline:
        time.sleep(.02)
    item = admin.get(path).json()["items"][0]
    assert item["status"] == "error" and not item["script"]
    assert a.get(path).status_code == 404
