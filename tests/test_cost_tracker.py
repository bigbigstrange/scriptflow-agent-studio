import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from team_client import SignedClient as TestClient

from app.assets_loader import load_knowledge_base
from app.pipeline.cost_tracker import UsageTracker
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.models import TopicRequest
from app.pipeline.providers import (
    GeminiScriptProvider, RevisedScriptOutput, build_writer_system_prompt,
    load_conversational_anchor, load_v31_style_anchors,
)
from app.pipeline.researcher import LiveOfficialResearcher, MockLiveSearchBackend
from app.pipeline.writing_rules import build_v14_python_writing_rules, check_python_writing_rules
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


@pytest.fixture
def cost_app():
    root = Path(".bridge_runs/test_cost_tracker")
    existed = root.exists()
    root.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex
    audit_path = root / f"{run_id}.audit.json"
    accounts_path = root / f"{run_id}.accounts.json"
    try:
        yield create_app(audit_path=audit_path, accounts_path=accounts_path)
    finally:
        audit_path.unlink(missing_ok=True)
        accounts_path.unlink(missing_ok=True)
        if not existed and not any(root.iterdir()):
            root.rmdir()


def test_batch_and_revise_endpoints_return_cost_usage(cost_app):
    topic = {"topic": "英国留学申请", "mode": "mock"}
    architectures = ["onion_four_layers", "detective_flashback"]

    def post(url, payload):
        response = client.post(url, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    def assert_mock_usage(result):
        usage = result["cost_usage"]
        assert (usage["cost_cny"], usage["cost_usd"], usage["total_tokens"]) == (0.0, 0.0, 0)

    with TestClient(cost_app) as client:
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


@pytest.fixture
def direct_generation():
    kb = load_knowledge_base()
    request = TopicRequest(topic="澳洲MD115签证", target_countries=["AU"],
                           preferred_architecture="ideal_model_plus_friction")
    research = LiveOfficialResearcher(kb, MockLiveSearchBackend()).research(request)
    response = SimpleNamespace(text='{"title":"签证排队看什么","body":"申请排在哪？\\n\\n先看适用范围。\\n再核对年份。"}',
                               usage_metadata=USAGE)
    generate = Mock(return_value=response)
    provider = GeminiScriptProvider(api_key="test")
    provider._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    result = ScriptPipelineEngine(kb=kb, provider=provider).run_direct(request, precomputed_research=research)
    return kb, result, generate, provider.usage_tracker


def test_slim_prompt_and_single_call_direct_draft(direct_generation):
    kb, result, generate, tracker = direct_generation
    generate.assert_called_once()
    args = generate.call_args.kwargs
    system = args["config"].system_instruction
    assert len(build_writer_system_prompt(kb, result.research)) - len(system) >= 5000
    assert result.outline.architecture_id == result.request.preferred_architecture
    for arch in kb.xiaolin.architectures:
        selected = arch.id == result.outline.architecture_id
        assert (arch.id in system) == selected
        assert (arch.name in system) == selected
    for field in ("official_targets", "resolved_facts", "local_kb_references", "conflicts_found"):
        assert f'"{field}"' not in args["contents"]
    hook = result.outline.selected_hook
    assert [hook.opening_3s_text, hook.bridge_sentence, hook.core_conclusion_sentence] == [
        "申请排在哪？", "先看适用范围。", "再核对年份。",
    ]
    summary = tracker.summary()
    assert summary.call_count == 1
    assert summary.cost_cny > 0


def test_direct_draft_preserves_v31_anchors_and_v14_rules(direct_generation):
    _, result, generate, _ = direct_generation
    args = generate.call_args.kwargs
    system = args["config"].system_instruction
    assert "V1.4 Python 固化写稿硬规则" in system
    assert all(rule in system for rule in build_v14_python_writing_rules())
    assert "一题一收尾" in args["contents"]
    anchors = load_v31_style_anchors(result.request.topic)
    assert anchors and all(anchor in args["contents"] for anchor in anchors)


def test_round1_anti_bloat_and_conversational_rules():
    anchor = load_conversational_anchor("花60万读港硕值不值")
    assert anchor and "咱先别自己吓自己" in anchor
    assert load_conversational_anchor("澳洲MD115签证审批分层") is None

    length_issues = check_python_writing_rules("短标题", "字" * 851)
    assert "BODY_TOO_LONG_WARNING" in {code for code, _, _, _ in length_issues}
    jargon_issues = check_python_writing_rules("短标题", "学术含金量")
    assert "WRITTEN_JARGON_WARNING" in {code for code, _, _, _ in jargon_issues}

    rules = "\n".join(build_v14_python_writing_rules())
    assert "硬上限不超过 850 字" in rules
    assert "直给绝不绕弯" in rules
    assert "活人聊天去书面腔" in rules
