"""使用临时团队库、模拟模型和真正的第二个应用实例验证恢复。"""
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from fastapi.testclient import TestClient

from app.pipeline.engine import ScriptPipelineEngine
from app.server import create_app
from app.task_store import TaskStore
from app.workspace import digest
from team_client import sign_in

URL = "/api/generate-batch"
ARCH = "onion_four_layers"
BODY = {"mode": "mock", "topic": "测试素材", "architecture_ids": [ARCH], "request_id": "one-batch"}


def client(root, name="author", team="alpha", role="member", app=None):
    test = TestClient(app or create_app(accounts_path=root / "members.json"))
    test.identity = sign_in(test, name, role, team)
    return test


def finish(user, key):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        response = user.get(URL + "/" + key)
        assert response.status_code == 200, response.text
        if response.json()["status"] != "running":
            return response.json()
        time.sleep(.02)
    raise AssertionError("模拟任务超时")


def test_replay_restart_reauth_and_export(tmp_path, monkeypatch):
    user = client(tmp_path)
    calls = []
    original = ScriptPipelineEngine.run_direct

    def count(engine, request, **kwargs):
        calls.append(request.topic)
        return original(engine, request, **kwargs)

    monkeypatch.setattr(ScriptPipelineEngine, "run_direct", count)
    with ThreadPoolExecutor(4) as pool:
        submitted = list(pool.map(lambda _: user.post(URL, json=BODY).json(), range(4)))
    key, = {batch["job_id"] for batch in submitted}
    job = finish(user, key)
    assert job["items"][0]["status"] == "done"
    assert user.post(URL, json={**BODY, "topic": "另一个选题"}).status_code == 409
    restored = client(tmp_path)
    assert restored.get(URL).json()["jobs"][0]["job_id"] == key
    assert finish(restored, key)["items"] == job["items"]
    assert restored.post(URL, json=BODY).json()["job_id"] == key
    assert len(calls) == 1
    assert restored.post("/api/export/docx", json={"job_id": key, "title": "稿件", "paragraphs": []}).status_code == 200
    peer = client(tmp_path, "peer", app=restored.app)
    manager = client(tmp_path, "manager", role="admin", app=restored.app)
    other = client(tmp_path, "beta-manager", team="beta", role="admin", app=restored.app)
    for outsider in (peer, other):
        assert outsider.get(URL + "/" + key).status_code == 404
        assert outsider.get(URL).json()["jobs"] == []
    assert manager.get(URL + "?team=true").json()["jobs"][0]["mine"] is False
    assert "parameters" not in manager.get(URL + "/" + key).json()
    assert peer.get(URL + "?team=true").status_code == 403
    assert manager.post(URL + "/" + key + "/retry?architecture_id=" + ARCH + "&attempt=1").status_code == 404
    assert len(calls) == 1


def test_service_interruption_keeps_done_items_and_retries_once(tmp_path, monkeypatch):
    user = client(tmp_path)
    second = "detective_flashback"
    response = user.post(URL, json={**BODY, "architecture_ids": [ARCH, second]})
    key = response.json()["job_id"]
    initial = finish(user, key)
    db = TaskStore(tmp_path / "workspaces" / digest("alpha") / "tasks.sqlite3")
    data = db.get(key)
    data["items"][1].update(status="running", script=None, finished_at=None)
    db.save(data, False)

    original = ScriptPipelineEngine.run_direct
    calls = []
    lock = Lock()

    def count(engine, request, **kwargs):
        with lock:
            calls.append(request.preferred_architecture)
        return original(engine, request, **kwargs)

    monkeypatch.setattr(ScriptPipelineEngine, "run_direct", count)
    fresh = client(tmp_path)
    job = finish(fresh, key)
    assert job["items"][0] == initial["items"][0]
    assert job["items"][1]["interrupted"] and job["items"][1]["status"] == "error"
    assert not calls
    retry = f"{URL}/{key}/retry?architecture_id={second}&attempt=1"
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: fresh.post(retry), range(2)))
    assert all(res.status_code == 200 for res in responses), [r.text for r in responses]
    final = finish(fresh, key)
    assert final["items"][0] == initial["items"][0]
    assert final["items"][1]["attempt"] == 2 and final["items"][1]["status"] == "done"
    assert fresh.post(retry).status_code == 200
    assert calls == [second]


def test_hook_snapshot_after_restart(tmp_path):
    user = client(tmp_path)
    body = {"topic": "合成测试", "mode": "mock", "ip_profile_id": "general_creator"}
    prepared = user.post("/api/prepare-hooks", json=body).json()
    payload = {**body, "session_id": prepared["session_id"], "selected_hook_option_id": "A"}
    fresh = client(tmp_path)
    peer = client(tmp_path, "peer", app=fresh.app)
    assert peer.post("/api/generate", json=payload).status_code == 404
    response = fresh.post("/api/generate", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["architecture_id"] == prepared["recommended_arch_id"]


def test_storage_failure_never_publishes_success(tmp_path, monkeypatch):
    owner = client(tmp_path)
    original = TaskStore.save

    def failing(store, snapshot, finished):
        if finished:
            raise OSError("模拟写盘失败")
        return original(store, snapshot, finished)

    monkeypatch.setattr(TaskStore, "save", failing)
    key = owner.post(URL, json=BODY).json()["job_id"]
    item = finish(owner, key)["items"][0]
    assert item["interrupted"] and item["status"] == "error" and not item["script"]
    restored = client(tmp_path)
    assert finish(restored, key)["items"][0]["interrupted"]
