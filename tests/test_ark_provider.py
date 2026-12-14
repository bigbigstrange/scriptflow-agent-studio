import json
import urllib.request
from copy import deepcopy
from io import BytesIO
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from app import server
from app.assets_loader import load_knowledge_base
from app.pipeline.critic_models import ScriptDraftInput
from app.pipeline.models import RouterOutput, ScriptOutline, TopicRequest
from app.pipeline.providers import (
    ArkScriptProvider, DeterministicMockScriptProvider, _to_strict_json_schema,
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


def completion(text):
    return BytesIO(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


def test_strict_schema_strips_resolved_facts_and_enforces_required():
    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert node["required"] == list(node.get("properties", {}))
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for item in node:
                check(item)

    for model in (RouterOutput, ScriptOutline, ScriptDraftInput):
        schema = model.model_json_schema()
        if model is ScriptDraftInput:
            schema["properties"].pop("resolved_facts")
        original = deepcopy(schema)
        strict = _to_strict_json_schema(schema)
        check(strict)
        assert schema == original
        if model is ScriptDraftInput:
            assert "resolved_facts" not in strict["properties"]
            assert "resolved_facts" not in strict["required"]


def test_ark_provider_uses_strict_schema_and_falls_back_to_251128(example, monkeypatch):
    kb, request, research, router, _, _ = example
    calls = []

    def urlopen(req, timeout):
        calls.append(json.loads(req.data))
        assert req.full_url == "https://ark.example/api/v3/chat/completions"
        assert req.get_method() == "POST"
        assert req.get_header("Authorization") == "Bearer ark-test"
        if len(calls) == 1:
            raise HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        return completion(f"```json\n{router.model_dump_json()}\n```")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    provider = ArkScriptProvider("ark-test", "doubao-seed-character-260628", "https://ark.example/api/v3")
    assert provider.route_and_generate_hooks(request, research, kb) == router
    first, fallback = calls
    assert first["model"] == "doubao-seed-character-260628"
    assert first["thinking"] == {"type": "disabled"}
    assert first["response_format"] == {
        "type": "json_schema", "json_schema": {
            "name": "RouterOutput", "strict": True,
            "schema": _to_strict_json_schema(RouterOutput.model_json_schema()),
        },
    }
    assert fallback["model"] == "doubao-seed-character-251128"
    assert "thinking" not in fallback and "response_format" not in fallback
    assert "纯 JSON" in fallback["messages"][-1]["content"]


def test_server_routes_to_ark_provider_and_skips_gemini_search(example, monkeypatch):
    _, request, _, router, outline, draft = example
    monkeypatch.setenv("LLM_PROVIDER", "ark")
    monkeypatch.setenv("ARK_API_KEY", "ark-test")
    monkeypatch.delenv("ARK_MODEL", raising=False)
    responses = {
        "RouterOutput": router.model_dump_json(), "ScriptOutline": outline.model_dump_json(),
        "ScriptDraftInput": draft.model_dump_json(exclude={"resolved_facts"}),
    }
    calls = []
    rewritten = "先核对你申请那一年的学费。"

    def urlopen(req, timeout):
        payload = json.loads(req.data)
        assert payload["model"] == "doubao-seed-character-260628"
        assert req.get_header("Authorization") == "Bearer ark-test"
        if "response_format" not in payload:
            calls.append("rewrite")
            return completion(rewritten)
        spec = payload["response_format"]["json_schema"]
        calls.append(spec["name"])
        if spec["name"] == "ScriptDraftInput":
            assert "resolved_facts" not in spec["schema"]["properties"]
            assert "resolved_facts" not in spec["schema"]["required"]
        return completion(responses[spec["name"]])

    def unexpected_search():
        pytest.fail("Ark 模式调用了 Gemini 搜索")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(server, "GeminiGroundedSearchBackend", unexpected_search)
    topic = {"topic": request.topic, "mode": "live"}
    with TestClient(server.create_app()) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["llm_provider"] == "ark"
        assert health.json()["active_model"] == "doubao-seed-character-260628"
        assert health.json()["has_gemini_key"] is True

        prepared = client.post("/api/prepare-hooks", json=topic)
        assert prepared.status_code == 200, prepared.text
        assert calls == ["RouterOutput"]
        assert any("本地权威政策账本" in f["summary"] for f in prepared.json()["official_findings"])
        generated = client.post("/api/generate", json={
            **topic, "session_id": prepared.json()["session_id"], "selected_hook_option_id": "A",
        })
        assert generated.status_code == 200, generated.text
        assert calls[1:4] == ["ScriptOutline", "ScriptDraftInput", "ScriptDraftInput"]
        paragraphs = generated.json()["paragraphs"]
        target = next(p for p in paragraphs if not p["locked"])
        result = client.post("/api/rewrite-paragraph", json={
            "title": draft.title, "paragraphs": paragraphs, "target_paragraph_id": target["id"],
            "instruction": "简短一些", "mode": "live",
        })
        assert result.status_code == 200, result.text
        assert calls[-1] == "rewrite"
        assert next(p["text"] for p in result.json()["paragraphs"] if p["id"] == target["id"]) == rewritten
