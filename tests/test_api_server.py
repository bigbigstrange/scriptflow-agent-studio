from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from docx import Document
from docx.shared import Pt
from fastapi.testclient import TestClient

from app.pipeline.engine import ScriptPipelineEngine
from app.server import create_app


TOPIC = {"topic": "英国925镑留学生税", "target_countries": ["UK"],
         "target_schools": ["manchester"], "mode": "mock"}
PARAGRAPHS = [
    {"id": "p1", "label": "开头", "text": "  925镑，谁来付？\n先把这笔账算清。", "locked": True},
    {"id": "p2", "label": "拆解", "text": "综上所述，学校要核对账单。", "locked": False},
    {"id": "p3", "label": "结尾", "text": "再看看自己申请哪一年。", "locked": False},
]


@pytest.fixture
def history_path():
    root = Path(".bridge_runs/test_api_server")
    existed = root.exists()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{uuid4()}.json"
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)
        if not existed and not any(root.iterdir()):
            root.rmdir()


@pytest.fixture
def client(history_path):
    audit_path = history_path.with_suffix(".audit.json")
    accounts_path = history_path.with_suffix(".accounts.json")
    try:
        with TestClient(create_app(history_path, audit_path=audit_path, accounts_path=accounts_path)) as http:
            yield http
    finally:
        audit_path.unlink(missing_ok=True)
        accounts_path.unlink(missing_ok=True)


def post(client, url, payload):
    response = client.post(url, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_health_and_meta_return_real_9_countries_and_61_schools(client):
    health = client.get("/api/health").json()
    meta = client.get("/api/meta").json()
    assert health["status"] == "ok"
    assert health["default_mode"] == ("live" if health["has_gemini_key"] else "mock")
    assert len(meta["countries"]) == health["countries_count"] == 9
    schools = [s for c in meta["countries"] for s in c["schools"]]
    assert len({s["id"] for s in schools}) == health["schools_count"] == 61
    assert all(s["official_domains"] and s["admissions_urls"] for s in schools)
    assert any(s["id"] == "manchester" for s in schools)
    assert len(meta["architectures"]) == 5
    assert len(meta["hooks"]) == 7 and len(meta["bridges"]) == 6
    assert meta["cases_count"] == health["cases_count"] == 12
    assert meta["lead_magnets"] and "综上所述" in meta["redline_banned_words"]


def test_prepare_hooks_returns_session_official_findings_and_3_hooks(client):
    prepared = post(client, "/api/prepare-hooks", TOPIC)
    assert UUID(prepared["session_id"]).version == 4
    assert prepared["mode_used"] == "mock"
    assert prepared["recommended_arch_id"] and prepared["routing_rationale"]
    assert any(f["domain"].endswith("gov.uk") for f in prepared["official_findings"])
    assert isinstance(prepared["conflicts_found"], list)
    assert [h["option_id"] for h in prepared["hook_options"]] == ["A", "B", "C"]
    for hook in prepared["hook_options"]:
        assert all(hook.values())
        assert hook["bridge_sentence"] in hook["full_opening_text"]


def test_generate_preserves_locked_opening_verbatim_and_returns_critic_report(client, monkeypatch):
    prepared = post(client, "/api/prepare-hooks", TOPIC)

    def unexpected_prepare(*args, **kwargs):
        pytest.fail("命中会话后重复生成了钩子")

    monkeypatch.setattr(ScriptPipelineEngine, "prepare_hooks", unexpected_prepare)
    opening = "  值得注意的是，这925镑谁来付？\n我先算笔账。  "
    result = post(client, "/api/generate", {
        **TOPIC, "session_id": prepared["session_id"], "architecture_id": prepared["recommended_arch_id"],
        "selected_hook_option_id": "B", "locked_opening_text": opening, "lock_opening": True,
    })
    first, *rest = result["paragraphs"]
    assert first["locked"] and first["text"] == opening
    assert rest and all(p["label"] and not p["locked"] for p in rest)
    assert result["official_findings"] == prepared["official_findings"]
    assert result["critic_report"]["passed"] is False
    assert "值得注意的是" in result["critic_report"]["metrics"]["ai_banned_hits"]


def test_rewrite_paragraph_blocks_locked_paragraph_with_400_and_rewrites_unlocked_only(client):
    payload = {"title": TOPIC["topic"], "paragraphs": PARAGRAPHS, "instruction": "举个例子", "mode": "mock"}
    url = "/api/rewrite-paragraph"
    blocked = client.post(url, json={**payload, "target_paragraph_id": "p1"})
    assert blocked.status_code == 400
    assert blocked.json()["detail"] == "已锁定开头受保护，请先解锁再修改"
    assert client.post(url, json={**payload, "target_paragraph_id": "missing"}).status_code == 404
    result = post(client, url, {**payload, "target_paragraph_id": "p2"})
    first, middle, last = result["paragraphs"]
    assert first == PARAGRAPHS[0] and last == PARAGRAPHS[2]
    assert middle["text"] != PARAGRAPHS[1]["text"] and "综上所述" not in middle["text"]
    assert result["rewritten_paragraph_id"] == middle["id"] == "p2"
    assert len(result["critic_report"]["scorecards"]) == 5


def test_check_redlines_passes_clean_v1_and_vetoes_ai_and_xhs_banned_words(client):
    body = ("英国2028年收925镑留学生税，苏格兰反而赢麻了？说白了，这笔税只打英格兰。"
            "你以为全英国都涨价？曼大一年多掏1300万镑。好比连锁餐厅只给部分门店加收服务费。"
            "别急，这事儿还有反转！26Fall抢窗口或看爱丁堡，机会反而更大！")
    report = post(client, "/api/check-redlines", {"body": body})
    assert report["passed"] and report["veto_count"] == 0
    assert len(report["scorecards"]) == 5
    bad = post(client, "/api/check-redlines", {"body": body + "综上所述，加我微信。"})
    assert not bad["passed"] and bad["veto_count"] >= 2
    assert bad["overall_score"] < report["overall_score"] and bad["rewrite_instructions"]
    assert {"AI_WRITTEN_CONNECTOR_HIT", "XHS_HARD_BAN_WORD_HIT"} <= {v["code"] for v in bad["violations"]}


def test_export_docx_returns_valid_teleprompter_word_binary(client):
    response = client.post("/api/export/docx", json={
        "title": TOPIC["topic"], "paragraphs": PARAGRAPHS,
        "official_findings": [{"domain": "gov.uk", "url": "https://www.gov.uk/", "summary": "核验样例"}],
    })
    assert response.status_code == 200
    assert "wordprocessingml.document" in response.headers["content-type"]
    assert "filename*=UTF-8''" in response.headers["content-disposition"]
    doc = Document(BytesIO(response.content))
    assert len(doc.tables) >= 3
    assert doc.tables[1].cell(1, 2).text == "核验样例"
    assert len(doc.tables[2].rows) == 6
    assert any(row.cells[1].text == "未通过" for row in doc.tables[2].rows[1:])
    body = [p for p in doc.paragraphs if p.style.name == "Normal"]
    assert "".join(p.text for p in body) == "".join(p["text"].strip().replace("\n", "") for p in PARAGRAPHS)
    assert all(p.paragraph_format.line_spacing == 1.5 for p in body)
    assert all(r.font.size == Pt(14) for p in body for r in p.runs)


def test_history_crud_and_version_increment_persistence(client, history_path):
    url = "/api/history"
    seed, = client.get(url).json()
    assert seed["id"] == "seed-uk-925-v1"
    assert seed["versions"][0]["paragraphs"] == seed["paragraphs"]
    assert seed["officialFindings"][0]["domain"] == "gov.uk"
    assert seed["ipProfileId"] == ""
    record = {"id": "sample", "title": "测试", "paragraphs": PARAGRAPHS, "ipProfileId": "general_creator"}
    saved = post(client, url, record)
    assert saved["ipProfileId"] == "general_creator"
    assert saved["currentVersion"] == 1
    edited = [{**PARAGRAPHS[0], "text": "改过的开头"}, *PARAGRAPHS[1:]]
    updated = post(client, url, {**record, "paragraphs": edited})
    assert updated["currentVersion"] == 2
    assert [v["paragraphs"] for v in updated["versions"]] == [PARAGRAPHS, edited]
    assert post(client, url, updated)["versions"] == updated["versions"]
    with TestClient(create_app(
        history_path,
        audit_path=history_path.with_suffix(".audit.json"),
        accounts_path=history_path.with_suffix(".accounts.json"),
    )) as reopened:
        assert reopened.get(url).json()[0] == updated
        assert reopened.delete(f"{url}/sample").status_code == 200
    assert [s["id"] for s in client.get(url).json()] == [seed["id"]]


def test_live_mode_without_api_key_returns_400(client, monkeypatch):
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "LLM_PROVIDER", "AGY_BIN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("app.server.resolve_agy_binary", lambda: None)
    monkeypatch.setattr("app.pipeline.providers.resolve_agy_binary", lambda: None)
    response = client.post("/api/prepare-hooks", json={**TOPIC, "mode": "live"})
    assert response.status_code == 400 and ("agy" in response.json()["detail"] or "GEMINI_API_KEY" in response.json()["detail"])
    assert post(client, "/api/prepare-hooks", {**TOPIC, "mode": "auto"})["mode_used"] == "mock"


def test_generate_prepares_again_for_changed_architecture(client):
    prepared = post(client, "/api/prepare-hooks", {**TOPIC, "preferred_architecture": "onion_four_layers"})
    result = post(client, "/api/generate", {
        **TOPIC, "session_id": prepared["session_id"], "architecture_id": "detective_flashback",
        "selected_hook_option_id": "C", "lock_opening": False,
    })
    assert result["architecture_id"] == "detective_flashback"
    assert not result["paragraphs"][0]["locked"]
    assert prepared["hook_options"][2]["opening_3s_text"] in result["paragraphs"][0]["text"]
