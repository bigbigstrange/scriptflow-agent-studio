"""Antigravity 官方 CLI (agy + Gemini 4 Neon) Provider、多架构批量生成与全文微调测试。"""

import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from app import server
from app.assets_loader import load_knowledge_base
from app.pipeline.critic_models import ScriptDraftInput
from app.pipeline.models import RouterOutput, ScriptOutline, TopicRequest
from app.pipeline.providers import (
    AgyScriptProvider, DEFAULT_AGY_MODEL, DeterministicMockScriptProvider,
    _clean_json_schema, _unwrap_nested_draft_payload, load_v31_style_anchors,
)
from app.pipeline.researcher import LiveOfficialResearcher, MockLiveSearchBackend


@pytest.fixture
def example():
    kb = load_knowledge_base()
    request = TopicRequest(topic="港大BGLIS学费值不值")
    research = LiveOfficialResearcher(kb, MockLiveSearchBackend()).research(request)
    writer = DeterministicMockScriptProvider()
    router = writer.route_and_generate_hooks(request, research, kb)
    outline = writer.build_outline(request, research, router, router.hook_options[0], kb)
    draft = writer.write_draft(request, research, outline, kb)
    return kb, request, research, router, outline, draft


def test_v31_style_anchors_avoid_self_copy_on_overlapping_topic():
    both = load_v31_style_anchors("澳洲一年制硕士和两年制怎么选")
    assert len(both) == 2
    ntu_only_avoided = load_v31_style_anchors("南洋理工5年扩招65%")
    assert len(ntu_only_avoided) == 1 and "成绩单" in ntu_only_avoided[0]
    transcript_avoided = load_v31_style_anchors("初审8分钟成绩单怎么看")
    assert len(transcript_avoided) == 1 and "南洋理工" in transcript_avoided[0]


def test_clean_schema_removes_resolved_facts_and_unused_defs():
    schema = _clean_json_schema(ScriptDraftInput)
    assert "resolved_facts" not in schema["properties"]
    assert "FactConflictRecord" not in schema.get("$defs", {})
    assert "ResolvedFactResult" not in schema.get("$defs", {})


def test_unwrap_nested_draft_payload_extracts_plain_script():
    nested = {
        "title": "外层标题",
        "body": json.dumps({"title": "真正标题", "script": "纯文本口播正文"}, ensure_ascii=False),
        "referenced_case_ids": [],
        "referenced_magnet_ids": [],
        "fact_citations": [],
    }
    unwrapped = _unwrap_nested_draft_payload(nested)
    assert unwrapped["title"] == "真正标题"
    assert unwrapped["body"] == "纯文本口播正文"


def test_agy_provider_reuses_conversation_across_outline_and_draft(example, monkeypatch):
    kb, request, research, router, outline, draft = example
    recorded_cmds = []

    def fake_run(cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        step_idx = len(recorded_cmds)
        if step_idx == 1:
            payload = router.model_dump()
        elif step_idx == 2:
            payload = outline.model_dump()
        else:
            payload = draft.model_dump(exclude={"resolved_facts"})
        envelope = {
            "conversation_id": "conv-neon-001",
            "status": "SUCCESS",
            "response": json.dumps(payload, ensure_ascii=False),
            "structured_output": payload,
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(envelope, ensure_ascii=False), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = AgyScriptProvider(model=DEFAULT_AGY_MODEL, agy_bin="fake-agy.exe")
    r = provider.route_and_generate_hooks(request, research, kb)
    o = provider.build_outline(request, research, r, r.hook_options[0], kb)
    d = provider.write_draft(request, research, o, kb)

    assert r == router and o == outline and d.body == draft.body
    assert len(recorded_cmds) == 3
    assert "--conversation" not in recorded_cmds[0]
    assert "--conversation" in recorded_cmds[1] and "conv-neon-001" in recorded_cmds[1]
    assert "--conversation" in recorded_cmds[2] and "conv-neon-001" in recorded_cmds[2]
    assert DEFAULT_AGY_MODEL in recorded_cmds[0]


def test_server_batch_multi_architecture_and_revise_script(example, monkeypatch):
    _, request, _, router, outline, draft = example
    monkeypatch.setenv("LLM_PROVIDER", "agy")
    monkeypatch.setenv("AGY_MODEL", DEFAULT_AGY_MODEL)
    monkeypatch.setattr(server, "resolve_agy_binary", lambda: "fake-agy.exe")
    monkeypatch.setattr("app.pipeline.providers.resolve_agy_binary", lambda: "fake-agy.exe")

    call_log = []

    def fake_run(cmd, **kwargs):
        schema_idx = cmd.index("--json-schema") + 1
        schema = json.loads(open(cmd[schema_idx], encoding="utf-8").read())
        title = schema.get("title")
        call_log.append(title)
        if title == "RouterOutput":
            payload = router.model_dump()
        elif title == "ScriptOutline":
            payload = outline.model_dump()
        elif title == "ScriptDraftInput":
            payload = draft.model_dump(exclude={"resolved_facts"})
        elif title == "RevisedScriptOutput":
            payload = {"title": "修改后的标题", "body": "修改后的口播正文。"}
        else:
            payload = {"text": "改写段落"}
        envelope = {
            "conversation_id": "conv-batch-1",
            "status": "SUCCESS",
            "response": json.dumps(payload, ensure_ascii=False),
            "structured_output": payload,
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(envelope, ensure_ascii=False), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with TestClient(server.create_app()) as client:
        health = client.get("/api/health").json()
        assert health["llm_provider"] == "agy"
        assert health["active_model"] == DEFAULT_AGY_MODEL
        assert health["has_gemini_key"] is True

        started = client.post("/api/generate-batch", json={
            "topic": request.topic,
            "architecture_ids": ["onion_four_layers", "detective_flashback"],
            "mode": "live",
        })
        assert started.status_code == 200, started.text
        job_id = started.json()["job_id"]
        assert len(started.json()["items"]) == 2

        for _ in range(50):
            polled = client.get(f"/api/generate-batch/{job_id}").json()
            if polled["status"] != "running":
                break
            time.sleep(0.05)

        assert polled["status"] == "done"
        assert all(item["status"] == "done" and item["script"]["body"] for item in polled["items"])
        # Confirm no humanize_draft or automatic polish_draft extra call happened (3 calls per arch = 6)
        assert call_log.count("ScriptDraftInput") == 2

        first_script = polled["items"][0]["script"]
        revised = client.post("/api/revise-script", json={
            "title": first_script["title"],
            "body": first_script["body"],
            "instruction": "把语气改得更干脆",
            "conversation_id": first_script["conversation_id"],
            "mode": "live",
        })
        assert revised.status_code == 200, revised.text
        assert revised.json()["title"] == "修改后的标题"
        assert revised.json()["body"] == "修改后的口播正文。"
