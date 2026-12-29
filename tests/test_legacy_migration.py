"""仅临时开发副本，覆盖映射、回滚、使用许可及认领可见性。"""
import json

import pytest
from fastapi.testclient import TestClient

from app.account_store import AccountStore
from app.disassembly_studio import DisassemblyJobRecord, write_style_pack_to_dir
from app.legacy import write_json
from app.server import create_app
from app.style_packs import StylePackRegistry
from scripts.setup_dev_team import setup

IP = "study_abroad_liying"


def seed(root):
    data = root / ".local_data"
    path = data / "member_accounts.json"
    accounts = AccountStore(path)
    for name, label, role in [("coco", "迁移负责人", "admin"), ("admin2", "审核人", "admin"),
                              ("author", "作者", "member"), ("peer", "同事", "member")]:
        accounts.create_account(name, label, "test-password", role=role, team_id="")
    paragraphs = [{"id": "p1", "label": "开场", "text": "今天聊聊怎么挑选适合自己的专业。"}]
    write_json(data / "history_scripts.json", [
        {"id": "old", "title": "选专业前，先想清楚这三个问题", "paragraphs": paragraphs,
         "versions": [{"version": 1, "label": "初稿", "createdAt": "2026-10-01", "paragraphs": paragraphs}]}])
    pack = StylePackRegistry().get_pack("xiaolin").model_copy(deep=True)
    pack.manifest.pack_id = "sample"
    pack.manifest.kb_doc_relative_path = "test.md"
    pack.manifest.display_name = "案例分析"
    write_style_pack_to_dir(pack, root / "style_packs")
    books = data / "creator_kb_docs"
    books.mkdir()
    (books / "test.md").write_text("测试手册", encoding="utf-8")
    job = DisassemblyJobRecord(published_pack_id="sample", status="published")
    write_json(data / "disassembly_jobs.json", [job.model_dump(mode="json")])
    write_json(data / "dynamic_rules.json", {"rules": ["示例规则"]})
    return path


def users(path):
    app = create_app(accounts_path=path)
    clients = []
    for m in app.state.accounts.list_accounts():
        c = TestClient(app)
        assert c.post("/api/auth/member-login", json={"username": m.username, "password": "test-password"}).is_success
        c.uid = m.id
        clients.append((m.username, c))
    return dict(clients)


def test_preflight_replay_and_rollback(tmp_path):
    path = seed(tmp_path)
    before = path.read_bytes()
    assert setup(tmp_path, "coco", "dev")["groups"] == {"pack": 1, "script": 1, "archive": 1}
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        setup(tmp_path, "author", "dev", apply=True)
    setup(tmp_path, "coco", "dev", apply=True)
    assert setup(tmp_path, "coco", "dev", apply=True)["unchanged"]
    assert all(m.team_id == "dev" for m in AccountStore(path).list_accounts())
    setup(tmp_path, "coco", "dev", rollback=True)
    assert before == path.read_bytes()


def test_claimant_and_personal_destination(tmp_path):
    path = seed(tmp_path)
    setup(tmp_path, "coco", "dev", apply=True)
    people = users(path)
    manager, admin, writer, peer = [people[n] for n in ("coco", "admin2", "author", "peer")]
    ids = {row["kind"]: row["id"] for row in manager.get("/api/legacy").json()["entries"]}
    assert admin.get("/api/legacy").json() == {"manager": False, "entries": []}
    data = dict(source="授权记录", confirmed=True, owner_id=writer.uid)
    for kind in ("pack", "script", "archive"):
        key = ids[kind]
        url = "/api/legacy/" + key
        assert manager.get(url).status_code == 200
        assert admin.get(url).status_code == 403
        claim = url + "/claim"
        assert admin.post(claim, json=data).status_code == 403
        assert manager.post(claim, json={**data, "confirmed": False}).status_code == 400
        binding = data.copy()
        if kind == "script":
            assert manager.post(claim, json=binding).status_code == 400
            binding.update(ip_id=IP, pack_id="legacy_" + ids["pack"][:24])
            assert manager.post(claim, json={**binding, "ip_id": "unknown"}).status_code == 400
        res = manager.post(claim, json=binding)
        assert res.status_code == 200 and res.json()["done"], res.text
        assert res.json() == manager.post(claim, json=binding).json()
        assert manager.post(claim, json={**binding, "owner_id": peer.uid}).status_code == 409
        assert peer.get(url).status_code == 403
        assert writer.get(url).status_code == (200 if kind == "archive" else 403)
    assert "授权记录" not in writer.get("/api/legacy").text
    assert peer.get("/api/legacy").json()["entries"] == []
    assert peer.get("/api/history").json() == []
    assert "legacy_" not in peer.get("/api/style-packs").text
    row, = writer.get("/api/history").json()
    assert row["canEdit"] and len(row["versions"]) == 1 and row["ipProfileId"] == IP
    assert not admin.get("/api/history").json()[0]["canEdit"]
    with pytest.raises(ValueError):
        setup(tmp_path, "coco", "dev", rollback=True)
    assert len(json.loads((path.parent / "legacy" / "assignments.json").read_text("utf-8"))) == 3


def test_self_review_scope_withdrawal(tmp_path):
    path = seed(tmp_path)
    setup(tmp_path, "coco", "dev", apply=True)
    people = users(path)
    admin, reader, peer = [people[n] for n in ("admin2", "author", "peer")]
    raw = admin.post("/api/materials", json={"title": "案例", "original": "原文"}).json()
    url = "/api/materials/" + raw["id"] + "/review"
    review = dict(status="approved", version=1, redacted=True, permission="授权记录",
                  account_ids=[reader.uid], ip_ids=[IP], snippet="UK 片段")
    for override in (dict(redacted=False), dict(permission=" "), dict(account_ids=[]),
                     dict(expires="2000-01-01"), dict(status="bogus")):
        assert admin.put(url, json={**review, **override}).status_code >= 400
    result = admin.put(url, json=review).json()
    assert result["reviews"][0]["self_review"]
    assert admin.put(url, json=review).status_code == 409
    query = "/api/materials/search?ip_id=" + IP + "&q=UK"
    assert reader.get(query).json() and "原文" not in reader.get(query).text
    assert not peer.get(query).json()
    assert admin.put(url, json={"status": "revoked", "version": 2}).status_code == 200
    assert not reader.get(query).json()
    record = admin.get("/api/materials").json()[0]
    assert not record["snippet"] and record["reviews"][0]["snippet"] == "UK 片段"


def test_locked_file_preserves_binding_and_resume(tmp_path, monkeypatch):
    import os
    from pathlib import Path

    path = seed(tmp_path)
    setup(tmp_path, "coco", "dev", apply=True)
    people = users(path)
    admin = people["coco"]
    key = next(row["id"] for row in admin.get("/api/legacy").json()["entries"] if row["kind"] == "pack")
    claim = "/api/legacy/" + key + "/claim"
    binding = dict(source="授权记录", confirmed=True, owner_id=people["author"].uid)
    replace = os.replace

    def locked(src, dst):
        if Path(dst).name == "jobs.json":
            raise PermissionError("模拟占用")
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", locked)
        assert admin.post(claim, json=binding).status_code == 503
    item = next(row for row in admin.get("/api/legacy").json()["entries"] if row["id"] == key)
    assert not item["assignment"]["done"]
    assert admin.post(claim, json={**binding, "owner_id": people["peer"].uid}).status_code == 409
    assert admin.post(claim, json=binding).json()["done"]
    reopened = users(path)
    assert "legacy_" in reopened["author"].get("/api/disassembly/jobs").text
    assert "legacy_" not in reopened["peer"].get("/api/disassembly/jobs").text
    url = "/api/disassembly/handbooks/legacy_" + key[:24]
    assert "测试手册" in reopened["author"].get(url).text
    assert reopened["peer"].get(url).status_code in (403, 404)
