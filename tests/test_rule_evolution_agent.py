"""V2.2 轻量可控规则进化 Agent（P0 底座 + P1 双模式与自愈循环 + P2 审批与回滚）全链路测试。"""

from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from team_client import login_headers

from app.pipeline.writing_rules import check_python_writing_rules, select_prompt_rules
from app.rule_store import (
    DynamicRuleStore,
    MAX_L1_RULES,
    RuleOperation,
    apply_operations_to_bundle,
    build_default_rule_bundle,
)
from app.server import create_app


ADMIN, MEMBER = {}, {}


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    rules_path = tmp_path / "dynamic_rules.json"
    app = create_app(
        history_path=tmp_path / "history.json",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=rules_path,
        proposals_path=tmp_path / "proposals.json",
    )
    MEMBER.update(login_headers(app, "member", display="小王"))
    ADMIN.update(login_headers(app, "testadmin", "admin", "管理员"))
    return TestClient(app), rules_path


def test_p0_dynamic_rule_store_caps_merge_and_rollback(tmp_path: Path):
    store = DynamicRuleStore(tmp_path / "rules.json")
    bundle = store.load()
    assert bundle.active_version == 1
    assert len(bundle.l1_global_rules) == 10
    assert {p.id for p in bundle.l2_style_profiles} == {"standard_balanced", "sharp_debunker", "warm_advisor"}

    bundle2 = store.apply_and_publish(
        [
            RuleOperation(op_type="upsert_l1_rule", target_scope="l1", tags=["UK"], new_text="英国专题规则：说清学院名单与均分口径。"),
            RuleOperation(op_type="upsert_l1_rule", target_scope="l1", tags=["US"], new_text="美国专题规则：说清先修课与专业课权重。"),
        ],
        operator_name="管理员",
        summary="新增英美两条标签规则",
    )
    assert bundle2.active_version == 2
    assert len([r for r in bundle2.l1_global_rules if r.enabled]) == MAX_L1_RULES

    # 第 13 条必须被硬上限拦截
    with pytest.raises(ValueError, match="上限"):
        store.preview_operations([
            RuleOperation(op_type="upsert_l1_rule", target_scope="l1", new_text="第 13 条超上限规则。")
        ])

    # 引用不存在的 ID 必须被拦截
    with pytest.raises(ValueError, match="不存在"):
        store.preview_operations([
            RuleOperation(op_type="merge_l1_rules", target_scope="l1", target_rule_ids=["L1-99"], new_text="合并无效ID。")
        ])

    # Curator 合并蒸馏合法通过
    merged = store.apply_and_publish(
        [
            RuleOperation(
                op_type="merge_l1_rules",
                target_scope="l1",
                target_rule_ids=["L1-09", "L1-10"],
                new_text="开篇破题多样且禁未解释圈内黑话，自然融入经验并确保家长零门槛听懂。",
            )
        ],
        operator_name="管理员",
        summary="合并 L1-09 与 L1-10",
    )
    assert merged.active_version == 3
    assert len([r for r in merged.l1_global_rules if r.enabled]) == 11

    rolled = store.rollback(1, operator_name="管理员")
    assert rolled.active_version == 4
    assert len(rolled.l1_global_rules) == 10


def test_p0_select_prompt_rules_tag_isolation_and_hot_reload(tmp_path: Path):
    bundle = build_default_rule_bundle()
    bundle = apply_operations_to_bundle(
        bundle,
        [
            RuleOperation(op_type="upsert_l1_rule", target_scope="l1", tags=["UK"], new_text="仅英国稿件挂载：点明院校名单要求。"),
            RuleOperation(op_type="upsert_l3_rule", target_scope="l3", new_text="个人偏好：结尾提均分与专业。"),
        ],
        operator_key="alice",
    )
    uk = select_prompt_rules(bundle, country_codes=["UK"], architecture_id="onion_four_layers",
                             style_profile_id="warm_advisor", operator_key="alice")
    us = select_prompt_rules(bundle, country_codes=["US"], architecture_id="onion_four_layers",
                             style_profile_id="sharp_debunker", operator_key="bob")
    assert any("仅英国稿件挂载" in line for line in uk["l1_lines"])
    assert not any("仅英国稿件挂载" in line for line in us["l1_lines"])
    assert uk["style_profile_name"] == "温和顾问版"
    assert us["style_profile_name"] == "犀利拆坑版"
    assert len(uk["l3_lines"]) == 1 and len(us["l3_lines"]) == 0

    # 免重启磁盘热加载验证
    client, rules_path = _make_client(tmp_path)
    meta1 = client.get("/api/meta", headers=ADMIN).json()
    assert "量子跃迁话术" not in meta1["dynamic_ban_words"]["written_jargon"]
    raw = json.loads(rules_path.read_text(encoding="utf-8"))
    raw["ban_word_lists"]["written_jargon"].append("量子跃迁话术")
    rules_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    meta2 = client.get("/api/meta", headers=ADMIN).json()
    assert "量子跃迁话术" in meta2["dynamic_ban_words"]["written_jargon"]
    checked = client.post("/api/check-redlines", headers=ADMIN,
                          json={"title": "测试标题", "body": "这里面全是量子跃迁话术。"}).json()
    assert any("量子跃迁话术" in v["evidence"] for v in checked["violations"])


def test_p1_mode_a_annotations_mandatory_sandbox_gate_and_self_heal(tmp_path: Path):
    client, rules_path = _make_client(tmp_path)
    # 先把 L1 补满到 12 条，验证 Function Calling 自愈循环！
    store = DynamicRuleStore(rules_path)
    store.apply_and_publish(
        [
            RuleOperation(op_type="upsert_l1_rule", target_scope="l1", new_text="补充规则十一：讲清时间节点。"),
            RuleOperation(op_type="upsert_l1_rule", target_scope="l1", new_text="补充规则十二：讲清先修课差异。"),
        ],
        operator_name="管理员",
        summary="补满12条",
    )

    # 方式 A 空批注返回 400
    assert client.post("/api/rule-agent/extract", headers=MEMBER, json={
        "mode": "mock", "source_mode": "annotations", "topic": "澳洲留学",
        "original_title": "澳洲一年制硕士", "original_body": "正文内容", "annotations": [],
    }).status_code == 400

    # 方式 A 正常 Word 批注 + 触发全局 L1 满额自愈 + 按需查历史工具 Tool 2（管理员视角对全局 L1 12条校验自愈）
    res = client.post("/api/rule-agent/extract", headers=ADMIN, json={
        "mode": "mock",
        "source_mode": "annotations",
        "topic": "澳洲留学一年制硕士",
        "original_title": "一年制硕士能省四十万",
        "original_body": "很多家长都在纠结学制。",
        "annotations": [{
            "target_scope": "title",
            "selected_text": "一年制硕士能省四十万",
            "comment": "标题加搜索关键词或限定词如留学申请，顺便看看历史版本有没有类似规则",
            "author_name": "小王",
        }],
    })
    assert res.status_code == 200, res.text
    extracted = res.json()
    assert extracted["source_mode"] == "annotations"
    assert extracted["needs_sandbox_verification"] is True
    assert extracted["self_healed"] is True
    assert extracted["operations"][0]["op_type"] == "merge_l1_rules"
    assert extracted["budget_after"]["l1_count"] <= MAX_L1_RULES
    tool_names = [t["tool_name"] for t in extracted["agent_trace"]]
    assert "lookup_rule_history_or_kb" in tool_names
    assert tool_names.count("validate_and_simulate_rule_ops") == 2
    assert extracted["agent_trace"][-1]["valid"] is True

    # V2.2 强门禁：方式 A 未跑沙盒直接提交 -> 必须被后端 400 拦截！
    blocked = client.post("/api/rule-agent/proposals", headers=ADMIN, json={
        "source_mode": "annotations",
        "source_topic": "澳洲留学一年制硕士",
        "original_title": "一年制硕士能省四十万",
        "original_body": "很多家长都在纠结学制。",
        "summary": extracted["summary"],
        "operations": extracted["operations"],
        "conflict_report": extracted["conflict_report"],
        "agent_trace": extracted["agent_trace"],
    })
    assert blocked.status_code == 400
    assert "沙盒" in blocked.text

    # 跑完沙盒对比（不改线上版本）后，允许暂存待审
    version_before = client.get("/api/rules/active", headers=ADMIN).json()["active_version"]
    sbx = client.post("/api/rule-agent/sandbox-rerun", headers=ADMIN, json={
        "mode": "mock",
        "topic": "澳洲留学一年制硕士",
        "architecture_id": "onion_four_layers",
        "operations": extracted["operations"],
    })
    assert sbx.status_code == 200, sbx.text
    sandbox_result = sbx.json()["sandbox_result"]
    assert client.get("/api/rules/active", headers=ADMIN).json()["active_version"] == version_before

    submitted = client.post("/api/rule-agent/proposals", headers=ADMIN, json={
        "source_mode": "annotations",
        "source_topic": "澳洲留学一年制硕士",
        "original_title": "一年制硕士能省四十万",
        "original_body": "很多家长都在纠结学制。",
        "annotations": [{"target_scope": "title", "selected_text": "一年制硕士能省四十万", "comment": "标题加留学申请"}],
        "summary": extracted["summary"],
        "operations": extracted["operations"],
        "conflict_report": extracted["conflict_report"],
        "agent_trace": extracted["agent_trace"],
        "sandbox_result": sandbox_result,
        "publish_immediately": False,
    })
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["applied_directly"] is False


def test_p1_mode_b_direct_edit_diff_no_sandbox_required(tmp_path: Path):
    client, _ = _make_client(tmp_path)
    # 方式 B 未修改且无说明返回 400
    assert client.post("/api/rule-agent/extract", headers=MEMBER, json={
        "mode": "mock", "source_mode": "direct_edit", "topic": "英国留学",
        "original_title": "英国申请避坑", "original_body": "第一段内容。",
        "revised_title": "英国申请避坑", "revised_body": "第一段内容。",
    }).status_code == 400

    # 方式 B 在右侧删去了书面词“维度穿透力”，自动抽取 Diff 并分流到 0-Token，免沙盒！
    res = client.post("/api/rule-agent/extract", headers=MEMBER, json={
        "mode": "mock",
        "source_mode": "direct_edit",
        "topic": "英国留学申请",
        "original_title": "英国申请避坑",
        "original_body": "招生官很看重你的维度穿透力。\n第二段继续说。",
        "revised_title": "英国留学申请避坑指南",
        "revised_body": "招生官最看重你的核心专业课分数。\n第二段继续说。",
        "user_note": "删掉书面词",
    })
    assert res.status_code == 200, res.text
    extracted = res.json()
    assert extracted["source_mode"] == "direct_edit"
    assert extracted["needs_sandbox_verification"] is False
    assert extracted["recommended_scope"] == "zero_token"
    assert len(extracted["diff_hunks"]) >= 2

    # 方式 B 无需 sandbox_result 即可直接提交审批，且完整留存精修稿与 Diff
    submitted = client.post("/api/rule-agent/proposals", headers=MEMBER, json={
        "source_mode": "direct_edit",
        "source_topic": "英国留学申请",
        "original_title": "英国申请避坑",
        "original_body": "招生官很看重你的维度穿透力。\n第二段继续说。",
        "revised_title": "英国留学申请避坑指南",
        "revised_body": "招生官最看重你的核心专业课分数。\n第二段继续说。",
        "diff_hunks": extracted["diff_hunks"],
        "user_note": "删掉书面词",
        "summary": extracted["summary"],
        "operations": extracted["operations"],
        "conflict_report": extracted["conflict_report"],
        "agent_trace": extracted["agent_trace"],
    })
    assert submitted.status_code == 200, submitted.text
    proposal = submitted.json()["proposal"]
    assert proposal["source_mode"] == "direct_edit"
    assert proposal["sandbox_result"] is None
    assert proposal["revised_title"] == "英国留学申请避坑指南"
    assert len(proposal["diff_hunks"]) >= 2


def test_p2_rbac_approval_publish_rollback_and_audit(tmp_path: Path):
    client, _ = _make_client(tmp_path)

    # 方式 B 提出 0-Token 禁用词提案
    diag = client.post("/api/rule-agent/extract", headers=MEMBER, json={
        "mode": "mock",
        "source_mode": "direct_edit",
        "topic": "英国避坑",
        "original_title": "英国申请",
        "original_body": "别信所谓的“维度穿透力”。",
        "revised_title": "英国留学申请",
        "revised_body": "别信虚头巴脑的包装。",
        "user_note": "不要再出现“维度穿透力”这种书面词",
    }).json()

    # 普通成员提交规则 -> 直接落入该成员隔离空间（绝不改全站全局版本）
    member_sub = client.post("/api/rule-agent/proposals", headers=MEMBER, json={
        "source_mode": "direct_edit",
        "source_topic": "英国避坑",
        "original_title": "英国申请",
        "original_body": "别信所谓的“维度穿透力”。",
        "revised_title": "英国留学申请",
        "revised_body": "别信虚头巴脑的包装。",
        "diff_hunks": diag["diff_hunks"],
        "summary": diag["summary"],
        "operations": diag["operations"],
        "conflict_report": diag["conflict_report"],
        "publish_immediately": True,
    }).json()
    assert member_sub["applied_directly"] is True
    assert member_sub["scope"] == "member_isolated"
    assert "维度穿透力" not in client.get("/api/meta", headers=ADMIN).json()["dynamic_ban_words"]["written_jargon"]

    # 管理员暂存待审全局提案（publish_immediately=False）-> 验证审批发布与一键回滚
    named_admin = {**ADMIN, "X-Operator-Name": "%E7%AE%A1%E7%90%86%E5%91%98"}
    submitted = client.post("/api/rule-agent/proposals", headers=named_admin, json={
        "source_mode": "direct_edit",
        "source_topic": "英国避坑",
        "original_title": "英国申请",
        "original_body": "别信所谓的“维度穿透力”。",
        "revised_title": "英国留学申请",
        "revised_body": "别信虚头巴脑的包装。",
        "diff_hunks": diag["diff_hunks"],
        "summary": diag["summary"],
        "operations": diag["operations"],
        "conflict_report": diag["conflict_report"],
        "publish_immediately": False,
    }).json()
    assert submitted["applied_directly"] is False
    proposal_id = submitted["proposal"]["proposal_id"]

    # 普通成员调用管理员接口一律 403
    assert client.get("/api/rules/proposals", headers=MEMBER).status_code == 403
    assert client.post(f"/api/rules/proposals/{proposal_id}/approve", headers=MEMBER).status_code == 403
    assert client.post(f"/api/rules/proposals/{proposal_id}/reject", headers=MEMBER).status_code == 403
    assert client.get("/api/rules/versions", headers=MEMBER).status_code == 403
    assert client.post("/api/rules/rollback/1", headers=MEMBER).status_code == 403
    assert client.patch("/api/rules/l1/L1-01", headers=MEMBER, json={"enabled": False}).status_code == 403
    assert client.delete("/api/rules/l1/L1-01", headers=MEMBER).status_code == 403

    # 成员个人偏好直接生效
    l3_res = client.post("/api/rule-agent/proposals", headers=MEMBER, json={
        "source_mode": "annotations",
        "source_topic": "英国避坑",
        "summary": "个人结尾习惯",
        "operations": [{"op_type": "upsert_l3_rule", "target_scope": "l3", "new_text": "结尾提醒带均分私信。"}],
    })
    assert l3_res.status_code == 200
    assert l3_res.json()["applied_directly"] is True
    assert l3_res.json()["scope"] == "member_isolated"

    # 管理员（具名非本机）一键批准发布 -> 免重启热生效
    approved = client.post(f"/api/rules/proposals/{proposal_id}/approve", headers=named_admin).json()
    assert approved["active_version"] == 2
    assert "维度穿透力" in client.get("/api/meta", headers=MEMBER).json()["dynamic_ban_words"]["written_jargon"]

    # 管理员（具名非本机）一键回滚至 v1 -> 立即恢复
    rolled = client.post("/api/rules/rollback/1", headers=named_admin).json()
    assert rolled["active_version"] == 3
    assert "维度穿透力" not in client.get("/api/meta", headers=MEMBER).json()["dynamic_ban_words"]["written_jargon"]

    # 审计日志完整留痕（且不显示「管理员（本机）」记录）
    logs = client.get("/api/audit/logs", headers=ADMIN).json()["records"]
    logged_actions = {r["action"] for r in logs}
    assert {"extract_rule", "save_personal_rule", "publish_rule", "rollback_rule"} <= logged_actions
    assert all(r["operator_name"] != "管理员（本机）" for r in logs)


def test_dynamic_rule_store_concurrent_reads_and_writes(tmp_path: Path):
    store = DynamicRuleStore(tmp_path / "concurrent_rules.json")
    store.load()

    def worker(idx: int):
        if idx % 2 == 0:
            store.apply_and_publish(
                [RuleOperation(op_type="add_ban_words", target_scope="zero_token", ban_list_name="written_jargon", new_words=[f"并发禁词{idx}"])],
                operator_name=f"管理员{idx}",
                summary=f"并发写入{idx}",
            )
        else:
            b = store.load()
            assert b.active_version >= 1
            check_python_writing_rules("短标题", "这是一段正文。", rule_bundle=b)

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(worker, range(10)))

    final = store.load()
    for idx in range(0, 10, 2):
        assert f"并发禁词{idx}" in final.ban_word_lists.written_jargon


def test_rule_agent_wall_clock_breaker_lookup_cap_and_hitl_fallback(tmp_path: Path, monkeypatch):
    """验证整轮墙钟总超时、只读检索限次与 0-500 纯 Python HITL 终极兜底。"""
    import types as py_types
    from app.pipeline import rule_agent as ra

    store = DynamicRuleStore(tmp_path / "rules_guard.json")
    bundle = store.load()

    # 场景 A：只读检索连续调 3 次 -> 第 3 次被 lookup_limit_guard 拦截，且随后网络失败时仍优雅降级不抛 500
    call_counter = {"n": 0}

    class _FakeFnCall:
        def __init__(self, name: str, args: dict):
            self.name = name
            self.args = args

    class _FakeResp:
        def __init__(self, fn_calls=None, text=""):
            self.function_calls = fn_calls or []
            self.text = text
            self.usage_metadata = None
            self.candidates = []

    def _fake_generate(client, model, contents, config):
        call_counter["n"] += 1
        if call_counter["n"] <= 3:
            return _FakeResp(fn_calls=[_FakeFnCall("lookup_rule_history_or_kb", {"query": "UCL", "scope": "history"})])
        raise RuntimeError("模拟网络超时")

    class _DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    import google.genai as _genai
    monkeypatch.setattr(_genai, "Client", _DummyClient)
    monkeypatch.setattr(ra, "generate_with_fallback", _fake_generate)

    agent = ra.RuleEvolutionAgent(api_key="fake-key", max_steps=3, max_wall_seconds=120.0, max_lookup_calls=2)
    # 模拟整轮到第 4 步网络报错 -> 触发纯 Python HITL 兜底（绝不抛异常）
    # 注意：我们在第 4 次触发异常时会被外层循环捕获吗？这里让前 3 轮走 lookup，第 4 轮返回空文本后在兜底阶段触发网络异常
    call_counter["n"] = 0

    def _fake_generate_for_lookup_and_fallback(client, model, contents, config):
        call_counter["n"] += 1
        if call_counter["n"] <= 3:
            return _FakeResp(fn_calls=[_FakeFnCall("lookup_rule_history_or_kb", {"query": "UCL", "scope": "history"})])
        if call_counter["n"] == 4:
            return _FakeResp(fn_calls=[], text="not-json-output")
        raise RuntimeError("模拟兜底阶段网络异常")

    monkeypatch.setattr(ra, "generate_with_fallback", _fake_generate_for_lookup_and_fallback)
    res = agent.extract(
        source_mode="annotations",
        topic="英国申请",
        original_title="英国申请",
        original_body="这是一段测试正文。",
        bundle=bundle,
        annotations=[ra.ScriptAnnotation(target_scope="body", comment="别用生僻词")],
        mode="live",
    )
    tool_names = [s.tool_name for s in res.agent_trace]
    assert "lookup_limit_guard" in tool_names
    assert "graceful_hitl_fallback" in tool_names
    assert "安全保护" in res.assistant_reply

    # 场景 B：整轮墙钟总超时熔断（无需真实 sleep，通过单调时钟前推触发）
    clock_ticks = iter([100.0, 230.0])  # loop_started=100.0 -> 第 1 轮检查 elapsed=130s >= 120s 直接熔断
    monkeypatch.setattr(ra.time, "perf_counter", lambda: next(clock_ticks, 230.0))
    res_wall = agent.extract(
        source_mode="annotations",
        topic="英国申请",
        original_title="英国申请",
        original_body="这是一段测试正文。",
        bundle=bundle,
        annotations=[ra.ScriptAnnotation(target_scope="body", comment="别用生僻词")],
        mode="live",
    )
    assert any(s.tool_name == "wall_clock_circuit_breaker" for s in res_wall.agent_trace)
    assert "安全保护" in res_wall.assistant_reply
    assert res_wall.operations == []

