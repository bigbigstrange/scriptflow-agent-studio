"""阶段 02.1，使用合成材料和独立团队目录，不连接外部模型。"""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.workspace import digest, matches_fact
from app.pipeline.critic_models import KnowledgeCitation
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.providers import build_writer_system_prompt
from test_task_recovery import URL, BODY, finish
from scripts.restore_company_assets import restore
from test_legacy_migration import IP, seed, setup, users


def library(root):
    folder = root / "source" / "留学资料库" / "学校"
    folder.mkdir(parents=True)
    (folder / "样例.md").write_text("UK 仅限审批人查看的原文", encoding="utf-8")
    (folder / "清单.xlsx").write_bytes(b"test")
    return root / "source"


def test_restore_and_company_access(tmp_path):
    path = seed(tmp_path)
    setup(tmp_path, "coco", "dev", apply=True)
    source = library(tmp_path)
    assert not restore(tmp_path, source, "dev")["applied"]
    assert not (path.parent / "workspaces").exists()
    result = restore(tmp_path, source, "dev", apply=True)
    assert result["copied"] == result["shared"] == 2
    again = restore(tmp_path, source, "dev", apply=True)
    assert again["copied"] == again["shared"] == 0
    people = users(path)
    member, admin = people["peer"], people["coco"]
    for client in people.values():
        script, = client.get("/api/history").json()
        assert script["ownerKey"] == ":company" and not script["canEdit"] and not script["canExport"]
        url = "/api/history/" + script["id"]
        assert len(client.get(url).json()["versions"]) == 1
        assert client.post("/api/history", json=script).status_code == 403
        assert client.delete(url).status_code == 403
        pack, = [p for p in client.get("/api/meta").json()["style_packs"] if p["pack_id"] == "sample"]
        assert pack["visibility"] == "shared" and pack["owner_key"] == ":company"
        assert "测试手册" in client.get("/api/disassembly/handbooks/sample").text
    assert "legacy_" not in member.get("/api/disassembly/jobs").text
    assert admin.get("/api/materials/counts").json() == {"pending": 0, "unclaimed": 1}
    assert admin.get("/api/kb/categories").json()["total_files"] == 2
    assert not admin.get("/api/materials").json()
    assert member.get("/api/kb/categories").status_code == 403
    other = TestClient(admin.app)
    other.app.state.accounts.create_account("otherteam", "异组", "test-password", role="admin", team_id="other")
    assert other.post("/api/auth/member-login", json={"username": "otherteam", "password": "test-password"}).is_success
    assert other.get(url).status_code == 404 and not other.get("/api/history").json()
    assert other.get("/api/disassembly/handbooks/sample").status_code == 404
    assert other.get("/api/kb/categories").json()["total_files"] == 0
    (source / "留学资料库" / "学校" / "样例.md").write_text("new", encoding="utf-8")
    with pytest.raises(ValueError):
        restore(tmp_path, source, "dev", apply=True)
    assert (path.parent / "workspaces" / digest("dev") / "kb" / "留学资料库" / "学校" / "样例.md").read_text("utf-8").startswith("UK")


def test_manager_batch_scope(tmp_path):
    path = seed(tmp_path)
    setup(tmp_path, "coco", "dev", apply=True)
    people = users(path)
    manager = people["coco"]
    rows = manager.get("/api/legacy").json()["entries"]
    body = dict(keys=[row["id"] for row in rows], source="全公司", confirmed=True)
    url = "/api/legacy/company"
    assert manager.post(url, json=body).status_code == 400
    body["keys"] = [r["id"] for r in rows if r["kind"] != "archive"]
    assert people["admin2"].post(url, json=body).status_code == 403
    assert manager.post(url, json={**body, "confirmed": False}).status_code == 400
    assert manager.post(url, json=body).json()["added"] == 2
    assert manager.post(url, json=body).json()["added"] == 0
    assert people["author"].get("/api/history").json()[0]["ownerKey"] == ":company"


def test_files_to_evidence_and_version_change(tmp_path, monkeypatch):
    path = seed(tmp_path)
    setup(tmp_path, "coco", "dev", apply=True)
    people = users(path)
    admin, reader = people["coco"], people["author"]
    uploaded = admin.post("/api/kb/upload", data={"category_id": "study_library"},
                          files={"file": ("school.md", b"UK ORIGINAL")}).json()
    row, = next(c["files"] for c in uploaded["overview"]["categories"] if c["files"])
    body = dict(file_id=row["file_id"], revision=row["revision"])
    query = "/api/materials/search?ip_id=" + IP + "&q=UK"
    assert not reader.get(query).json()
    assert reader.post("/api/kb/submit", json=body).status_code == 403
    assert reader.get("/api/kb/download", params=body).status_code == 403
    assert admin.get("/api/kb/download", params=body).content == b"UK ORIGINAL"
    assert admin.post("/api/kb/submit", json={**body, "file_id": "study_library/../bad"}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        items = list(pool.map(lambda p: p.post("/api/kb/submit", json=body).json(), [admin, people["admin2"]]))
    item = items[0]
    assert items[1]["id"] == item["id"] and item["original"] == "UK ORIGINAL"
    assert admin.get("/api/materials/counts").json()["pending"] == 1
    assert not reader.get(query).json()
    url = "/api/materials/" + item["id"] + "/review"
    review = dict(status="approved", version=1, redacted=True, permission="授权", snippet="UK 核实截止时间",
                  account_ids=[reader.uid], ip_ids=[IP])
    assert reader.post("/api/history", json={"id": "independent", "title": "独立稿", "ipProfileId": IP}).is_success
    no_ref = reader.post(URL, json={**BODY, "topic": "无关选题", "ip_profile_id": IP, "request_id": "before-approval"}).json()["job_id"]
    assert finish(reader, no_ref)["items"][0]["status"] == "done"
    assert admin.put(url, json=review).status_code == 200
    assert reader.get(URL + "/" + no_ref).is_success
    assert reader.get("/api/history").json()[0]["canEdit"]
    assert reader.get(query).json() == []  # 公司原件和片段都不能前台检索
    captured = []
    run = ScriptPipelineEngine.run_direct
    sentence = "申请前需要核实截止时间。"

    def draft(engine, request, **kwargs):
        result = run(engine, request, **kwargs)
        refs = result.research.local_kb_references
        captured.append([r.snippet for r in refs])
        if refs:
            prompt = build_writer_system_prompt(engine.kb, result.research)
            assert "核实截止时间" in prompt and "school.md" not in prompt and "ORIGINAL" not in prompt
            result.final_draft.body += "\\n" + sentence
            result.final_draft.kb_citations = [
                KnowledgeCitation(source=1, excerpt="核实截止时间", sentence=sentence),
                KnowledgeCitation(source=1, excerpt="虚构的引用", sentence=sentence),
                KnowledgeCitation(source=2, excerpt="核实截止时间", sentence=sentence),
                KnowledgeCitation(source=1, excerpt="核实截止时间", sentence="不存在的句子"),
            ]
        return result

    monkeypatch.setattr(ScriptPipelineEngine, "run_direct", draft)

    def generate(user, token):
        response = user.post(URL, json={**BODY, "topic": "UK 申请", "ip_profile_id": IP, "request_id": "company-" + token})
        assert response.is_success, response.text
        return finish(user, response.json()["job_id"])

    hooks = reader.post("/api/prepare-hooks", json={"topic": "UK 申请", "ip_profile_id": IP, "mode": "mock"})
    assert hooks.json()["kb_references"] == [] and "school.md" not in hooks.text
    job = generate(reader, "reader")
    assert captured[-1] == ["UK 核实截止时间"]
    refs = job["items"][0]["script"]["knowledge_sources"]
    assert refs == [dict(title="school.md", sentence=sentence)]
    assert "ORIGINAL" not in str(job) and "UK 核实截止时间" not in str(job)
    record = dict(id="doc", title="例稿", ipProfileId=IP, paragraphs=[dict(id="1", label="开场", text=sentence)],
                  knowledgeSources=[dict(title="fake.md", sentence=sentence)])
    saved = reader.post("/api/history?job_id=" + job["job_id"], json=record)
    assert saved.json()["knowledgeSources"] == refs
    record["paragraphs"][0]["text"] = "换一句"
    assert not reader.post("/api/history", json=record).json()["knowledgeSources"]
    generate(people["peer"], "peer")
    assert not captured[-1]
    assert "approved" in admin.get("/api/kb/categories").text
    assert not people["peer"].get(query).json()
    assert admin.put(url, json={"version": 2, "status": "revoked"}).is_success
    assert reader.get(URL + "/" + job["job_id"]).status_code == 403
    assert reader.get(URL + "/" + no_ref).is_success
    assert all(row["canEdit"] for row in reader.get("/api/history").json())
    assert not reader.get(query).json()
    generate(reader, "revoked")
    assert not captured[-1]
    company = {**review, "company_wide": True, "ip_ids": [], "account_ids": [], "source_label": "公司手册", "version": 3}
    assert admin.put(url, json=company).is_success
    all_job = generate(people["peer"], "company")
    assert all_job["items"][0]["script"]["knowledge_sources"][0]["title"] == "公司手册"
    assert "school.md" not in str(all_job)
    assert not people["peer"].get(query).json()
    generic = people["peer"].post(URL, json={**BODY, "topic": "UK 选题", "ip_profile_id": "general_creator"})
    assert finish(people["peer"], generic.json()["job_id"])["items"][0]["script"]["knowledge_sources"]
    current = path.parent / "workspaces" / digest("dev") / "kb" / "留学资料库" / "school.md"
    current.write_text("更新内容", encoding="utf-8")
    generate(reader, "changed")
    assert not captured[-1]
    assert admin.put(url, json={**review, "version": 4}).status_code == 409
    assert admin.post("/api/kb/submit", json=body).status_code == 409
    assert admin.get("/api/kb/download", params=body).status_code == 409
    assert "approved" not in admin.get("/api/kb/categories").text
    upload = admin.post("/api/kb/upload", data={"category_id": "study_library"},
                        files={"file": ("sample.xlsx", b"test")}).json()
    file = next(f for c in upload["overview"]["categories"] for f in c["files"] if f["name"] == "sample.xlsx")
    assert admin.post("/api/kb/submit", json=file).status_code == 409
    manual = admin.post("/api/kb/submit", json={**file, "excerpt": "手动摘录"}).json()
    assert manual["manual"]
    reject = "/api/materials/" + manual["id"] + "/review"
    assert admin.put(reject, json=dict(status="rejected", version=1, note="重新摘录")).is_success
    replacement = {**file, "excerpt": "已修订摘录", "rejected_version": 2}
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: admin.post("/api/kb/submit", json=replacement), range(2)))
    for res in responses:
        pending = res.json()
        assert pending["status"] == "pending" and pending["version"] == 3 and pending["reviews"][0]["note"] == "重新摘录"
    assert admin.post("/api/kb/submit", json={**replacement, "excerpt": "又一段"}).status_code == 409


def test_attribution_requires_matching_fact():
    assert matches_fact("院校申请截至12月", "注意，院校申请截至12月。")
    assert not matches_fact("安全片段", "申请前需要核实截止时间。")
    assert not matches_fact("院校申请截至12月", "院校申请截至10月")
    assert not matches_fact("必须核实截止时间", "无需核实截止时间")
