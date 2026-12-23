"""全功能管理员 MCP Server（Streamable HTTP）与 API Key 鉴权端到端测试。"""

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.hot_news import HotNewsItem
from app.mcp_guard import McpCostGuard, McpGuardBlockedError
from app.pipeline.providers import normalize_revised_script
from app.server import create_app


class _StubNewsFetcher:
    def fetch(self, date_str: str) -> tuple[list[HotNewsItem], float]:
        return [
            HotNewsItem(
                id="news_mcp_01",
                category="finance_jobs",
                category_label="财经职场",
                date=date_str,
                headline="美元汇率跌到6块7",
                source="中国外汇交易中心",
                summary="换10万美元比两年前少花五六万人民币。",
                bridge_angle="汇率省下的钱别在选校坑里吐回去。",
                suggested_topic="美元跌到6块7，去美国留学真省钱了？",
                target_countries=["US"],
                recommended_architecture="onion_four_layers",
            ),
        ], 0.02


def _rpc(client: TestClient, method: str, params: dict, *, headers: dict[str, str], path: str = "/mcp", req_id: int = 1):
    return client.post(
        path,
        headers={
            "Accept": "application/json, text/event-stream",
            "Host": "192.168.61.213:3088",
            **headers,
        },
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
    )


def test_mcp_auth_and_full_tool_lifecycle(tmp_path: Path, monkeypatch):
    test_key = "link_mcp_test_secret_key_2026"
    monkeypatch.setenv("MCP_API_KEY", test_key)

    app = create_app(
        history_path=tmp_path / "history.json",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=tmp_path / "rules.json",
        proposals_path=tmp_path / "proposals.json",
        hot_news_path=tmp_path / "hot_news.json",
        hot_news_fetcher=_StubNewsFetcher(),
        mcp_guard_path=tmp_path / "mcp_guard.json",
    )

    with TestClient(app) as client:
        # 1. 无 Key 或错误 Key 一律 401
        r_no_auth = _rpc(client, "tools/list", {}, headers={})
        assert r_no_auth.status_code == 401
        r_bad_auth = _rpc(client, "tools/list", {}, headers={"Authorization": "Bearer wrong-key"})
        assert r_bad_auth.status_code == 401

        # 2. 不带尾斜杠 /mcp 且带 LAN Host，Bearer 鉴权直接 200（无 307 重定向）
        auth_headers = {
            "Authorization": f"Bearer {test_key}",
            "X-Operator-Name": "%E4%BC%81%E5%BE%AEAI%E5%91%98%E5%B7%A5",
        }
        r_init = _rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "wecom-ai-employee", "version": "1.0"},
            },
            headers=auth_headers,
            path="/mcp",
        )
        assert r_init.status_code == 200
        assert r_init.json()["result"]["serverInfo"]["name"] == "link-study-abroad-studio"

        # 3. 列出全部 MCP 工具
        r_list = _rpc(client, "tools/list", {}, headers={"X-API-Key": test_key}, path="/mcp/")
        assert r_list.status_code == 200
        tool_names = {t["name"] for t in r_list.json()["result"]["tools"]}
        expected_tools = {
            "get_mcp_guard_status",
            "get_platform_catalog",
            "get_today_hot_news",
            "refresh_today_hot_news",
            "generate_script",
            "start_batch_scripts",
            "get_batch_scripts_status",
            "revise_script",
            "list_history_scripts",
            "get_history_script",
            "save_history_script",
            "delete_history_script",
            "search_knowledge_base",
            "read_knowledge_document",
            "get_writing_rules_overview",
            "manage_writing_rules",
            "get_audit_and_members",
        }
        assert tool_names == expected_tools
        assert "check_script_redlines" not in tool_names

        # 4. 查热点 -> 携带 hot_news_id 一键生成并自动存入历史库
        r_news = _rpc(
            client,
            "tools/call",
            {"name": "get_today_hot_news", "arguments": {"category": "all"}},
            headers=auth_headers,
        )
        assert r_news.status_code == 200
        news_data = r_news.json()["result"]["structuredContent"]
        assert news_data["count"] == 1
        news_id = news_data["items"][0]["id"]

        r_gen = _rpc(
            client,
            "tools/call",
            {
                "name": "generate_script",
                "arguments": {
                    "topic": "美元跌到6块7，去美国留学真省钱了？",
                    "architecture_id": "onion_four_layers",
                    "hot_news_id": news_id,
                    "save_to_history": True,
                    "mode": "mock",
                },
            },
            headers=auth_headers,
        )
        assert r_gen.status_code == 200
        gen_data = r_gen.json()["result"]["structuredContent"]
        assert gen_data["title"]
        assert gen_data["body"]
        assert gen_data["history_id"]
        assert gen_data["hot_news_used"] == "美元汇率跌到6块7"

        # 5. 验证历史文稿读写与删除
        r_hist = _rpc(
            client,
            "tools/call",
            {"name": "get_history_script", "arguments": {"script_id": gen_data["history_id"]}},
            headers=auth_headers,
        )
        assert r_hist.status_code == 200
        assert r_hist.json()["result"]["structuredContent"]["id"] == gen_data["history_id"]

        # 6. 验证管理员权限：查写稿规则库 + 查审计日志能看到刚才企微AI员工的写稿记录
        r_rules = _rpc(
            client,
            "tools/call",
            {"name": "get_writing_rules_overview", "arguments": {}},
            headers=auth_headers,
        )
        assert r_rules.status_code == 200
        assert r_rules.json()["result"]["isError"] is False
        assert r_rules.json()["result"]["structuredContent"]["active_version"] >= 1

        r_audit = _rpc(
            client,
            "tools/call",
            {"name": "get_audit_and_members", "arguments": {"view": "audit", "limit": 10}},
            headers=auth_headers,
        )
        assert r_audit.status_code == 200
        records = r_audit.json()["result"]["structuredContent"]["records"]
        assert any(rec["operator_name"] == "企微AI员工" and rec["action"] == "generate_script" for rec in records)

        # 7. 验证普通 HTTP 接口带 X-API-Key 也具备管理员权限（来自局域网 IP）
        r_http_admin = client.get(
            "/api/audit/logs",
            headers={
                "X-API-Key": test_key,
                "X-Real-Client-IP": "192.168.61.88",
                "X-Forwarded-Host": "192.168.61.213:3088",
            },
        )
        assert r_http_admin.status_code == 200
        assert len(r_http_admin.json()["records"]) >= 1

        # 8. 验证 5 分钟同题防抖去重：立刻用相同参数再次调 generate_script，0 扣费直接复用成稿且不增加调用次数
        status_before = _rpc(
            client, "tools/call", {"name": "get_mcp_guard_status", "arguments": {}}, headers=auth_headers
        ).json()["result"]["structuredContent"]
        assert status_before["daily_budget_cny"] == 20.0
        assert status_before["daily_call_limit"] == 30
        assert status_before["max_concurrent_jobs"] == 5
        assert status_before["dedup_window_seconds"] == 300
        assert status_before["today_calls"] == 1

        r_gen_dup = _rpc(
            client,
            "tools/call",
            {
                "name": "generate_script",
                "arguments": {
                    "topic": "美元跌到6块7，去美国留学真省钱了？",
                    "architecture_id": "onion_four_layers",
                    "hot_news_id": news_id,
                    "save_to_history": True,
                    "mode": "mock",
                },
            },
            headers=auth_headers,
        )
        assert r_gen_dup.status_code == 200
        dup_data = r_gen_dup.json()["result"]["structuredContent"]
        assert dup_data["deduplicated"] is True
        assert dup_data["cost_cny"] == 0.0
        assert dup_data["title"] == gen_data["title"]

        status_after = _rpc(
            client, "tools/call", {"name": "get_mcp_guard_status", "arguments": {}}, headers=auth_headers
        ).json()["result"]["structuredContent"]
        assert status_after["today_calls"] == 1

        # 9. 验证 MCP 规则提炼 extract_and_publish 与 RuleEvolutionAgent.extract 对齐可用
        r_extract = _rpc(
            client,
            "tools/call",
            {
                "name": "manage_writing_rules",
                "arguments": {
                    "action": "extract_and_publish",
                    "original_title": "英国申请",
                    "original_body": "这是一段带有维度穿透力书面词的测试正文。",
                    "feedback_comment": "去掉书面词「维度穿透力」，改用大白话",
                    "auto_publish": False,
                    "mode": "mock",
                },
            },
            headers=auth_headers,
        )
        assert r_extract.status_code == 200
        assert r_extract.json()["result"]["isError"] is False
        ext_data = r_extract.json()["result"]["structuredContent"]
        assert ext_data["ok"] is True
        assert ext_data["proposal_id"]
        assert len(ext_data["operations"]) >= 1

        # 10. 验证全量其余工具：revise_script、save_history_script、list_history_scripts、delete_history_script、get_platform_catalog、search_knowledge_base、members
        r_catalog = _rpc(client, "tools/call", {"name": "get_platform_catalog", "arguments": {}}, headers=auth_headers)
        assert r_catalog.status_code == 200
        assert r_catalog.json()["result"]["isError"] is False
        assert len(r_catalog.json()["result"]["structuredContent"]["architectures"]) == 5

        r_revise = _rpc(
            client,
            "tools/call",
            {
                "name": "revise_script",
                "arguments": {
                    "title": gen_data["title"],
                    "body": gen_data["body"],
                    "instruction": "把开头改得更简洁直接一点",
                    "mode": "mock",
                },
            },
            headers=auth_headers,
        )
        assert r_revise.status_code == 200
        assert r_revise.json()["result"]["isError"] is False
        assert r_revise.json()["result"]["structuredContent"]["body"]

        r_save = _rpc(
            client,
            "tools/call",
            {
                "name": "save_history_script",
                "arguments": {
                    "title": "MCP手工保存测试稿",
                    "body": "为什么同样均分85，有人被秒拒有人拿名校？今天一条讲透背后的核心逻辑。",
                    "countries": ["UK"],
                },
            },
            headers=auth_headers,
        )
        assert r_save.status_code == 200
        assert r_save.json()["result"]["isError"] is False
        saved_id = r_save.json()["result"]["structuredContent"]["id"]
        assert saved_id

        r_list_hist = _rpc(
            client,
            "tools/call",
            {"name": "list_history_scripts", "arguments": {"keyword": "MCP手工保存"}},
            headers=auth_headers,
        )
        assert r_list_hist.status_code == 200
        assert r_list_hist.json()["result"]["structuredContent"]["total"] == 1

        r_del = _rpc(
            client,
            "tools/call",
            {"name": "delete_history_script", "arguments": {"script_id": saved_id}},
            headers=auth_headers,
        )
        assert r_del.status_code == 200
        assert r_del.json()["result"]["structuredContent"]["deleted"] is True

        r_kb = _rpc(
            client,
            "tools/call",
            {"name": "search_knowledge_base", "arguments": {"query": "英国", "limit": 3}},
            headers=auth_headers,
        )
        assert r_kb.status_code == 200
        assert r_kb.json()["result"]["isError"] is False

        r_members = _rpc(
            client,
            "tools/call",
            {"name": "get_audit_and_members", "arguments": {"view": "members"}},
            headers=auth_headers,
        )
        assert r_members.status_code == 200
        assert r_members.json()["result"]["isError"] is False

        # 11. 验证 revise_script 独立修改标题、保留正文不变（不把新标题拼进 body 首行）
        orig_body = "第一句测试正文。\n第二句测试正文。"
        r_title_only = _rpc(
            client,
            "tools/call",
            {
                "name": "revise_script",
                "arguments": {
                    "title": "原标题测试",
                    "body": orig_body,
                    "instruction": "只修改标题为「均分85申港硕值不值？」，保留正文不变",
                    "mode": "mock",
                },
            },
            headers=auth_headers,
        )
        assert r_title_only.status_code == 200
        assert r_title_only.json()["result"]["isError"] is False
        title_data = r_title_only.json()["result"]["structuredContent"]
        assert title_data["title"] == "均分85申港硕值不值？"
        assert title_data["body"] == orig_body
        assert title_data["title_chars"] == len("均分85申港硕值不值？")

        # 12. 验证边界异常全部返回可读结构化错误（不抛出笼统的 Error executing tool）
        edge_calls = [
            ("generate_script", {"topic": "测试热点错误", "hot_news_id": "nonexistent_news", "mode": "mock"}),
            ("start_batch_scripts", {"topic": "空架构测试", "architecture_ids": [], "mode": "mock"}),
            ("get_batch_scripts_status", {"job_id": "nonexistent_job"}),
            ("get_history_script", {"script_id": "nonexistent_script"}),
            ("delete_history_script", {"script_id": "nonexistent_script"}),
            ("read_knowledge_document", {"category_id": "study_library", "relative_path": "missing_file.txt"}),
            ("manage_writing_rules", {"action": "delete_l1", "rule_id": "L1-999"}),
            ("manage_writing_rules", {"action": "toggle_l1", "rule_id": "L1-999", "enabled": False}),
            ("manage_writing_rules", {"action": "rollback", "version": 999}),
        ]
        for tool_name, tool_args in edge_calls:
            resp = _rpc(client, "tools/call", {"name": tool_name, "arguments": tool_args}, headers=auth_headers)
            assert resp.status_code == 200
            payload = resp.json()["result"]
            assert payload["isError"] is False, f"{tool_name} 不应抛出未捕获异常"
            assert payload["structuredContent"]["ok"] is False
            assert payload["structuredContent"]["error"]

        # 13. 验证 extract_and_publish 在仅传 feedback_comment（未传 original_body）时可直接提炼通用规则
        r_direct_rule = _rpc(
            client,
            "tools/call",
            {
                "name": "manage_writing_rules",
                "arguments": {
                    "action": "extract_and_publish",
                    "feedback_comment": "以后写澳洲留学稿，去掉「维度穿透力」这种书面词",
                    "auto_publish": False,
                    "mode": "mock",
                },
            },
            headers=auth_headers,
        )
        assert r_direct_rule.status_code == 200
        assert r_direct_rule.json()["result"]["isError"] is False
        assert r_direct_rule.json()["result"]["structuredContent"]["ok"] is True


def test_normalize_revised_script_separates_title_and_body():
    orig_title = "原标题"
    orig_body = "第一句原正文。\n第二句原正文。"

    # 1. 结构化正常分离
    r1 = normalize_revised_script("新标题测试", orig_body, orig_title, orig_body)
    assert r1.title == "新标题测试"
    assert r1.body == orig_body

    # 2. 模型把「标题：新标题」拼到了正文首行且 title 仍为原标题 -> 自动提取到 title 并从正文剥离
    r2 = normalize_revised_script(orig_title, f"标题：英国硕士避坑指南\n\n{orig_body}", orig_title, orig_body)
    assert r2.title == "英国硕士避坑指南"
    assert r2.body == orig_body

    # 3. 模型既更新了 title 又在 body 首行重复了一遍新标题 -> 从正文首行剥离重复标题
    r3 = normalize_revised_script("英国硕士避坑指南", f"英国硕士避坑指南\n\n{orig_body}", orig_title, orig_body)
    assert r3.title == "英国硕士避坑指南"
    assert r3.body == orig_body

    # 4. 仅改正文时保留原标题
    r4 = normalize_revised_script("标题：原标题", "改写后的第一句。\n改写后的第二句。", orig_title, orig_body)
    assert r4.title == orig_title
    assert r4.body == "改写后的第一句。\n改写后的第二句。"


def test_mcp_guard_unit_limits_persistence_and_kill_switch(tmp_path: Path, monkeypatch):
    ledger = tmp_path / "guard_ledger.json"

    # 1. 并发上限（5）+ 运行中同题防重
    guard = McpCostGuard(
        ledger_path=ledger,
        daily_budget_cny=20.0,
        daily_call_limit=30,
        max_concurrent_jobs=5,
        dedup_window_seconds=300.0,
        max_calls_per_minute=20,
    )
    dk = guard.make_dedup_key("generate_script", {"topic": "并发测试"})
    assert guard.acquire(call_units=1, dedup_key=dk) is None
    # 相同选题正在运行中，立即拦截提示等待，不占并发槽
    in_prog = guard.acquire(call_units=1, dedup_key=dk)
    assert in_prog is not None and in_prog["deduplicated"] is True and in_prog["status"] == "in_progress"
    assert guard.get_status()["active_jobs"] == 1

    # 再占 4 个并发达到 5/5 上限
    for i in range(4):
        assert guard.acquire(call_units=1, dedup_key=f"other_{i}") is None
    assert guard.get_status()["active_jobs"] == 5

    # 第 6 个并发触发硬熔断
    with pytest.raises(McpGuardBlockedError) as exc_conc:
        guard.acquire(call_units=1, dedup_key="other_6")
    assert exc_conc.value.code == "MCP_CONCURRENCY_LIMIT_EXCEEDED"

    # 释放并记录 ¥20.50 花费 -> 触发每日预算熔断，且重启重读不丢账
    guard.release(call_units=1, cost_cny=20.5, dedup_key=dk, result={"title": "ok", "body": "done"}, succeeded=True)
    for i in range(4):
        guard.release(call_units=1, cost_cny=0.0, dedup_key=f"other_{i}", succeeded=True)

    reloaded = McpCostGuard(
        ledger_path=ledger,
        daily_budget_cny=20.0,
        daily_call_limit=30,
        max_concurrent_jobs=5,
        dedup_window_seconds=300.0,
    )
    assert reloaded.get_status()["today_cost_cny"] == 20.5
    assert reloaded.get_status()["today_calls"] == 5
    with pytest.raises(McpGuardBlockedError) as exc_budget:
        reloaded.acquire(call_units=1)
    assert exc_budget.value.code == "MCP_DAILY_BUDGET_EXCEEDED"

    # 2. 每日次数熔断 + 每分钟限流
    guard2 = McpCostGuard(
        ledger_path=tmp_path / "guard_calls.json",
        daily_budget_cny=100.0,
        daily_call_limit=2,
        max_concurrent_jobs=5,
        max_calls_per_minute=10,
    )
    guard2.acquire(call_units=2)
    guard2.release(call_units=2, cost_cny=0.5, succeeded=True)
    with pytest.raises(McpGuardBlockedError) as exc_calls:
        guard2.acquire(call_units=1)
    assert exc_calls.value.code == "MCP_DAILY_CALL_LIMIT_EXCEEDED"

    # 3. 紧急总开关 MCP_ENABLED=false 返回 503
    test_key = "link_mcp_kill_switch_key"
    monkeypatch.setenv("MCP_API_KEY", test_key)
    monkeypatch.setenv("MCP_ENABLED", "false")
    app = create_app(
        history_path=tmp_path / "h2.json",
        audit_path=tmp_path / "a2.json",
        accounts_path=tmp_path / "m2.json",
        rules_path=tmp_path / "r2.json",
        proposals_path=tmp_path / "p2.json",
        hot_news_path=tmp_path / "n2.json",
        hot_news_fetcher=_StubNewsFetcher(),
        mcp_guard_path=tmp_path / "g2.json",
    )
    with TestClient(app) as client:
        r_off = _rpc(client, "tools/list", {}, headers={"Authorization": f"Bearer {test_key}"})
        assert r_off.status_code == 503

