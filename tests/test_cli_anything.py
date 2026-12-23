"""CLI-Anything ScriptFlow Harness 端到端测试（真实后端路由 + --json + Undo/Redo + 真实 .docx 校验 + REPL）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

from click.testing import CliRunner
from docx import Document
from fastapi.testclient import TestClient

from app.hot_news import HotNewsItem
from app.server import create_app
from cli_anything.scriptflow.client import ScriptFlowClient
from cli_anything.scriptflow.main import CliContext, cli
from cli_anything.scriptflow.session import SessionStore


class _StubNewsFetcher:
    def fetch(self, date_str: str) -> tuple[list[HotNewsItem], float]:
        return [
            HotNewsItem(
                id="news_cli_01",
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


def _make_ctx(test_client: TestClient, api_key: str, session_path: Path, *, json_mode: bool = True) -> CliContext:
    sf_client = ScriptFlowClient(
        base_url="http://testserver",
        api_key=api_key,
        operator="CLI测试员",
        http_client=test_client,
    )
    return CliContext(client=sf_client, session=SessionStore(session_path), json_mode=json_mode)


def test_cli_anything_full_e2e_json_undo_redo_and_docx_export(tmp_path: Path, monkeypatch):
    test_key = "link_mcp_cli_anything_test_key"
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
    runner = CliRunner()
    session_file = tmp_path / "cli_session.json"

    with TestClient(app) as tc:
        # 1. catalog + guard + news list（--json 结构化输出）
        res_cat = runner.invoke(cli, ["--json", "catalog"], obj=_make_ctx(tc, test_key, session_file))
        assert res_cat.exit_code == 0, res_cat.output
        cat = json.loads(res_cat.output)
        assert len(cat["architectures"]) == 5

        res_guard = runner.invoke(cli, ["--json", "guard"], obj=_make_ctx(tc, test_key, session_file))
        assert res_guard.exit_code == 0, res_guard.output
        assert json.loads(res_guard.output)["daily_budget_cny"] == 20.0

        res_news = runner.invoke(cli, ["--json", "news", "list"], obj=_make_ctx(tc, test_key, session_file))
        assert res_news.exit_code == 0, res_news.output
        news_id = json.loads(res_news.output)["items"][0]["id"]
        assert news_id == "news_cli_01"

        # 2. script generate（绑定热点 + 自动写入有状态会话）
        res_gen = runner.invoke(
            cli,
            [
                "--json",
                "script",
                "generate",
                "美元跌到6块7，去美国留学真省钱了？",
                "--hot-news-id",
                news_id,
                "--mode",
                "mock",
            ],
            obj=_make_ctx(tc, test_key, session_file),
        )
        assert res_gen.exit_code == 0, res_gen.output
        gen_data = json.loads(res_gen.output)
        orig_title = gen_data["title"]
        orig_body = gen_data["body"]
        assert orig_title and orig_body and gen_data["history_id"]

        # 3. script revise（直接复用当前会话文稿，只改标题保留正文）
        res_rev = runner.invoke(
            cli,
            [
                "--json",
                "script",
                "revise",
                "只修改标题为「美元破6块7真省钱？」，保留正文不变",
                "--mode",
                "mock",
            ],
            obj=_make_ctx(tc, test_key, session_file),
        )
        assert res_rev.exit_code == 0, res_rev.output
        rev_data = json.loads(res_rev.output)
        assert rev_data["title"] == "美元破6块7真省钱？"
        assert rev_data["body"] == orig_body

        # 4. 有状态会话 Undo / Redo
        res_status = runner.invoke(cli, ["--json", "session", "status"], obj=_make_ctx(tc, test_key, session_file))
        assert json.loads(res_status.output)["undo_depth"] == 1

        res_undo = runner.invoke(cli, ["--json", "session", "undo"], obj=_make_ctx(tc, test_key, session_file))
        assert res_undo.exit_code == 0, res_undo.output
        assert json.loads(res_undo.output)["current"]["title"] == orig_title

        res_redo = runner.invoke(cli, ["--json", "session", "redo"], obj=_make_ctx(tc, test_key, session_file))
        assert res_redo.exit_code == 0, res_redo.output
        assert json.loads(res_redo.output)["current"]["title"] == "美元破6块7真省钱？"

        # 5. 导出真实 Word (.docx) 并校验 ZIP/DOCX 魔数与文档正文内容
        out_docx = tmp_path / "exported_script.docx"
        res_exp = runner.invoke(
            cli,
            ["--json", "script", "export", str(out_docx)],
            obj=_make_ctx(tc, test_key, session_file),
        )
        assert res_exp.exit_code == 0, res_exp.output
        exp_data = json.loads(res_exp.output)
        assert exp_data["ok"] is True
        raw_bytes = out_docx.read_bytes()
        assert raw_bytes[:4] == b"PK\x03\x04"
        doc = Document(io.BytesIO(raw_bytes))
        all_text = "\n".join(p.text for p in doc.paragraphs)
        assert "美元破6块7真省钱？" in all_text

        # 6. history + kb + rules + audit 命令组全链路验证
        res_hlist = runner.invoke(cli, ["--json", "history", "list"], obj=_make_ctx(tc, test_key, session_file))
        assert res_hlist.exit_code == 0 and json.loads(res_hlist.output)["total"] >= 1

        res_kb = runner.invoke(cli, ["--json", "kb", "search", "英国", "--limit", "2"], obj=_make_ctx(tc, test_key, session_file))
        assert res_kb.exit_code == 0

        res_rules = runner.invoke(cli, ["--json", "rules", "overview"], obj=_make_ctx(tc, test_key, session_file))
        assert res_rules.exit_code == 0 and json.loads(res_rules.output)["active_version"] >= 1

        res_ext = runner.invoke(
            cli,
            ["--json", "rules", "extract", "--comment", "写澳洲留学去掉「维度穿透力」", "--mode", "mock"],
            obj=_make_ctx(tc, test_key, session_file),
        )
        assert res_ext.exit_code == 0 and json.loads(res_ext.output)["ok"] is True

        res_audit = runner.invoke(cli, ["--json", "audit", "logs", "--limit", "5"], obj=_make_ctx(tc, test_key, session_file))
        assert res_audit.exit_code == 0
        assert any(rec["operator_name"] == "CLI测试员" for rec in json.loads(res_audit.output)["records"])

        # 7. 交互式 REPL 模式验证
        res_repl = runner.invoke(
            cli,
            [],
            input="guard\nsession status\nexit\n",
            obj=_make_ctx(tc, test_key, session_file, json_mode=False),
        )
        assert res_repl.exit_code == 0, res_repl.output
        assert "CLI-Anything REPL" in res_repl.output
        assert "今日费用:" in res_repl.output
        assert "美元破6块7真省钱？" in res_repl.output
