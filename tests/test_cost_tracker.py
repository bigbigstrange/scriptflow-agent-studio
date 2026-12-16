import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.assets_loader import load_knowledge_base
from app.pipeline.cost_tracker import UsageTracker
from app.pipeline.models import TopicRequest
from app.pipeline.providers import GeminiScriptProvider, RevisedScriptOutput
from app.pipeline.researcher import LiveOfficialResearcher
from app.server import create_app


MODEL = "gemini-4-hydrogen"
USAGE = dict(prompt_token_count=1000, cached_content_token_count=200,
             candidates_token_count=140, thoughts_token_count=60, total_token_count=1200)


def test_hydrogen_medium_cost_calculation(monkeypatch):
    monkeypatch.setenv("USD_TO_CNY_RATE", "7.12")
    tracker = UsageTracker(default_model=MODEL, default_thinking_level="MEDIUM")
    call = tracker.record(MODEL, SimpleNamespace(**USAGE))
    expected_usd = (800 * 1.50 + 200 * 0.075 + 200 * 7.50) / 1_000_000
    assert call.cost_usd == pytest.approx(expected_usd)
    assert call.cost_cny == pytest.approx(expected_usd * 7.12)
    assert (call.input_tokens, call.cached_input_tokens, call.output_tokens,
            call.thoughts_tokens, call.total_tokens) == (1000, 200, 140, 60, 1200)
    summary = tracker.summary()
    assert summary.cost_usd == round(expected_usd, 6)
    assert summary.cost_cny == round(expected_usd * 7.12, 4)
    assert (summary.call_count, summary.usd_to_cny_rate, summary.thinking_level) == (1, 7.12, "MEDIUM")


def test_usage_tracker_merge_and_amortization():
    source = UsageTracker(usd_to_cny_rate=7.25)
    call = source.record(MODEL, USAGE)
    source.record(MODEL, USAGE)
    tracker = UsageTracker(usd_to_cny_rate=7.25)
    tracker.merge(source, divisor=2)
    tracker.merge(call, divisor=1)
    expected = source.summary()
    assert tracker.summary() == expected
    assert (expected.total_tokens, expected.thoughts_tokens, expected.call_count) == (2400, 120, 2)
    assert expected.cost_usd == round(2 * call.cost_usd, 6)
    assert expected.cost_cny == round(2 * call.cost_cny, 4)


def test_gemini_provider_pins_hydrogen_medium_and_never_downgrades_to_flash_lite(monkeypatch):
    for key in ("GEMINI_MODEL", "GEMINI_WRITER_MODEL", "GEMINI_THINKING_LEVEL"):
        monkeypatch.delenv(key, raising=False)
    provider = GeminiScriptProvider(api_key="test")
    assert (provider.model, provider.thinking_level) == (MODEL, "MEDIUM")
    response = SimpleNamespace(text='{"title":"title","body":"body"}', usage_metadata=USAGE)
    generate = Mock(side_effect=[RuntimeError("503 UNAVAILABLE"), response])
    provider._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    sleep = Mock()
    monkeypatch.setattr("app.pipeline.providers.time.sleep", sleep)
    kb = load_knowledge_base()
    request = TopicRequest(topic="英国留学")
    research = LiveOfficialResearcher(kb).research(request)
    result = provider._generate(RevisedScriptOutput, "写稿", request, research, kb)
    assert result.body == "body"
    sleep.assert_called_once_with(1.5)
    assert [call.kwargs["model"] for call in generate.call_args_list] == [MODEL, MODEL]
    for call in generate.call_args_list:
        assert call.kwargs["config"].thinking_config.thinking_level == "MEDIUM"
    summary = provider.usage_tracker.summary()
    assert (summary.call_count, summary.total_tokens, summary.thoughts_tokens) == (1, 1200, 60)


def test_batch_and_revise_endpoints_return_cost_usage():
    topic = {"topic": "英国留学申请", "mode": "mock"}
    architectures = ["onion_four_layers", "detective_flashback"]

    def post(url, payload):
        response = client.post(url, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    def assert_mock_usage(result):
        usage = result["cost_usage"]
        assert (usage["cost_cny"], usage["cost_usd"], usage["total_tokens"]) == (0.0, 0.0, 0)

    with TestClient(create_app()) as client:
        job = post("/api/generate-batch", {**topic, "architecture_ids": architectures})
        deadline = time.monotonic() + 15
        while job["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.05)
            response = client.get(f"/api/generate-batch/{job['job_id']}")
            assert response.status_code == 200, response.text
            job = response.json()
        assert job["status"] == "done", job
        assert len(job["items"]) == len(architectures)
        assert job["total_cost_usd"] == job["total_cost_cny"] == 0
        for item in job["items"]:
            assert item["status"] == "done", item
            assert_mock_usage(item["script"])

        prepared = post("/api/prepare-hooks", topic)
        assert_mock_usage(prepared)
        generated = post("/api/generate", {**topic, "session_id": prepared["session_id"],
                                           "selected_hook_option_id": "A"})
        assert_mock_usage(generated)
        revised = post("/api/revise-script", {"mode": "mock", "title": generated["title"],
                                              "body": "先看申请条件。", "instruction": "简短"})
        assert_mock_usage(revised)
        rewritten = post("/api/rewrite-paragraph", {
            "mode": "mock", "title": revised["title"], "paragraphs": revised["paragraphs"],
            "target_paragraph_id": revised["paragraphs"][0]["id"], "instruction": "举个例子",
        })
        assert_mock_usage(rewritten)
