"""阶段 2 多原型博主风格包（Style Pack）注册表、质检红线、API 与历史库兼容测试。"""

import io
import json
import shutil
import time
from pathlib import Path

from docx import Document
from team_client import SignedClient as TestClient

from app.assets_loader import load_knowledge_base
from app.history_store import HistoryStore
from app.pipeline.critic import ScriptCritic
from app.pipeline.critic_models import ScriptDraftInput
from app.server import create_app
from app.style_packs import DEFAULT_STYLE_PACK_ID, StylePackRegistry


def _make_client(tmp_path: Path) -> TestClient:
    api = create_app(
        history_path=tmp_path / "history.json",
        kb_dir=tmp_path / "kb",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=tmp_path / "rules.json",
        proposals_path=tmp_path / "proposals.json",
        hot_news_path=tmp_path / "hot_news.json",
        mcp_guard_path=tmp_path / "mcp_guard.json",
    )
    return TestClient(api)


def test_style_pack_registry_loads_three_packs_and_orders_default_first():
    registry = StylePackRegistry()
    packs = registry.list_packs()
    pack_ids = [p.pack_id for p in packs]
    assert pack_ids[0] == DEFAULT_STYLE_PACK_ID
    assert {"xiaolin", "bubugao", "yuanzhongxiaoxu"} <= set(pack_ids)

    bubugao = registry.find_pack("bubugao")
    assert bubugao is not None
    assert bubugao.manifest.archetype == "story_dialogue_reversal"
    assert bubugao.manifest.format_type == "solo_teleprompter"
    assert len(bubugao.patterns.architectures) >= 3

    xiaoxu = registry.find_pack("yuanzhongxiaoxu")
    assert xiaoxu is not None
    assert xiaoxu.manifest.archetype == "short_sharp_pain"
    assert xiaoxu.manifest.length_policy.target_max_chars <= 500
    assert registry.find_pack("nonexistent_pack") is None


def test_style_pack_registry_hot_reloads_on_mtime_change(tmp_path: Path):
    src_pack = Path(__file__).resolve().parents[1] / "style_packs" / "yuanzhongxiaoxu"
    dst_pack = tmp_path / "yuanzhongxiaoxu"
    shutil.copytree(src_pack, dst_pack)

    registry = StylePackRegistry(tmp_path)
    pack_v1 = registry.get_pack("yuanzhongxiaoxu", fallback_default=False)
    assert "冤种小徐" in pack_v1.display_name

    manifest_path = dst_pack / "manifest.yaml"
    updated_text = manifest_path.read_text(encoding="utf-8").replace(pack_v1.display_name, "热更新测试风格包")
    time.sleep(0.02)
    manifest_path.write_text(updated_text, encoding="utf-8")

    pack_v2 = registry.get_pack("yuanzhongxiaoxu", fallback_default=False)
    assert pack_v2.display_name == "热更新测试风格包"


def test_critic_enforces_style_pack_identity_leak_and_format_and_length():
    kb = load_knowledge_base()
    registry = StylePackRegistry()
    critic = ScriptCritic(kb)

    xiaoxu = registry.get_pack("yuanzhongxiaoxu")
    leak_draft = ScriptDraftInput(
        title="申UCL别再选错专业了",
        body="你以为申UCL就看均分？我跟你说，你别学人家买鸡蛋灌饼，先把官网门槛看清。你就死盯一条：别自己骗自己！把均分私信发我，直接帮你划重点。",
    )
    report = critic.evaluate(leak_draft, style_pack=xiaoxu)
    codes = {v.code for v in report.violations}
    assert "STYLE_PACK_IDENTITY_LEAK" in codes
    assert not report.passed

    bubugao = registry.get_pack("bubugao")
    multi_role_draft = ScriptDraftInput(
        title="双非申英国G5别乱交表",
        body="[学生] 老师我均分83能直接冲UCL吗？\n[顾问] 等等，先把节奏停一下，站到审核方对面看看你的课程匹配度。",
    )
    format_report = critic.evaluate(multi_role_draft, style_pack=bubugao)
    assert "MULTI_ROLE_TAG_IN_SOLO_SCRIPT" in {v.code for v in format_report.violations}

    # 短平快风格包 360 字不触发偏短警告；950 字触发超长警告
    short_clean = ScriptDraftInput(
        title="2028英国留学别白多花钱",
        body=(
            "申英国的同学听我一句劝！别再稀里糊涂往坑里撞了。我直截了当说，先把底线账算清。\n"
            "官网白纸黑字写了2028年后的学费核算口径，很多中介压根不提这笔隐性成本。\n"
            "什么？你说大家都这么申，应该没问题？别自己骗自己！市场只看结果，不看面子。\n"
            "去年有位均分83的同学，差点冲进水专业，还好提前查了课表和就业出口，转申核心交叉项目，省下大笔冤枉钱。\n"
            "你就死盯一条：先查选课自由度和毕业去向，再决定交不交申请费。\n"
            "把你的本科院校、均分和预算私信发我，我直接帮你把坑划掉。"
        ),
    )
    short_report = critic.evaluate(short_clean, style_pack=xiaoxu)
    assert short_report.passed
    assert "BODY_TOO_SHORT" not in {v.code for v in short_report.violations}


def test_api_style_packs_and_multi_creator_batch_generation(tmp_path: Path):
    client = _make_client(tmp_path)

    sp_resp = client.get("/api/style-packs")
    assert sp_resp.status_code == 200
    sp_data = sp_resp.json()
    assert sp_data["default_pack_id"] == "xiaolin"
    pack_ids = [p["pack_id"] for p in sp_data["style_packs"]]
    assert pack_ids[0] == "xiaolin"
    assert {"xiaolin", "bubugao", "yuanzhongxiaoxu"} <= set(pack_ids)

    meta_resp = client.get("/api/meta")
    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["default_style_pack_id"] == "xiaolin"
    assert len(meta["architectures"]) == 5
    assert len(meta["style_packs"]) >= 3

    # 使用冤种小徐风格包跑批量生成（离线 mock）
    job_resp = client.post(
        "/api/generate-batch",
        json={
            "topic": "低GPA如何冲英国G5",
            "target_countries": ["UK"],
            "style_pack_id": "yuanzhongxiaoxu",
            "architecture_ids": ["slap_rebuttal_move"],
            "mode": "mock",
        },
    )
    assert job_resp.status_code == 200, job_resp.text
    job = job_resp.json()
    assert job["style_pack_id"] == "yuanzhongxiaoxu"

    deadline = time.monotonic() + 15
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/generate-batch/{job['job_id']}").json()
    assert job["status"] == "done", job
    item = job["items"][0]
    assert item["status"] == "done"
    assert item["script"]["style_pack_id"] == "yuanzhongxiaoxu"
    assert item["script"]["architecture_id"] == "slap_rebuttal_move"
    assert item["script"]["format_type"] == "solo_teleprompter"

    # 不存在的风格包或跨包非法架构应返回 400
    bad_pack = client.post(
        "/api/generate-batch",
        json={"topic": "英国留学", "style_pack_id": "does_not_exist", "architecture_ids": ["onion_four_layers"], "mode": "mock"},
    )
    assert bad_pack.status_code == 404

    bad_arch = client.post(
        "/api/generate-batch",
        json={"topic": "英国留学", "style_pack_id": "yuanzhongxiaoxu", "architecture_ids": ["onion_four_layers"], "mode": "mock"},
    )
    assert bad_arch.status_code == 400


def test_api_check_redlines_and_export_docx_with_style_pack(tmp_path: Path):
    client = _make_client(tmp_path)

    redline_resp = client.post(
        "/api/check-redlines",
        json={
            "title": "英国申请别踩坑",
            "body": "别像卖鸡蛋灌饼那样乱凑材料，把底线账算清楚。",
            "style_pack_id": "yuanzhongxiaoxu",
        },
    )
    assert redline_resp.status_code == 200
    report = redline_resp.json()
    assert not report["passed"]
    assert any(v["code"] == "STYLE_PACK_IDENTITY_LEAK" for v in report["violations"])

    assert client.post("/api/history", json={"id": "docx", "title": "双非逆袭UCL复盘",
                                             "stylePackId": "bubugao"}).status_code == 200
    docx_resp = client.post(
        "/api/export/docx",
        json={
            "script_id": "docx", "title": "双非逆袭UCL复盘",
            "topic": "低GPA如何冲英国G5",
            "architecture_id": "scene_freeze_reversal",
            "style_pack_id": "bubugao",
            "paragraphs": [{"id": "p1", "label": "开头", "text": "前几天有位双非同学急着问我，这样交表行不行？听到这儿我直接叫停了他。", "locked": False}],
        },
    )
    assert docx_resp.status_code == 200
    doc = Document(io.BytesIO(docx_resp.content))
    table_text = "\n".join(cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    assert "布布糕" in table_text
    assert "单人口播提词器" in table_text


def test_history_store_backward_compatible_with_legacy_records(tmp_path: Path):
    history_file = tmp_path / "legacy_history.json"
    legacy_payload = [
        {
            "id": "legacy-001",
            "title": "旧版小Lin历史稿",
            "country": "UK",
            "updatedAt": "2026-04-01T10:00:00Z",
            "architectureId": "onion_four_layers",
            "paragraphs": [{"id": "p1", "label": "开头", "text": "旧版正文内容。", "locked": False}],
        }
    ]
    history_file.write_text(json.dumps(legacy_payload, ensure_ascii=False), encoding="utf-8")

    store = HistoryStore(history_file)
    records = store.list_scripts()
    assert len(records) == 1
    assert records[0].stylePackId == "xiaolin"
    assert records[0].tenantId == "default"
    assert records[0].industryId == "study_abroad"


def test_pure_organic_vs_soft_hook_traffic_mode_and_critic_veto(tmp_path: Path):
    kb = load_knowledge_base()
    registry = StylePackRegistry()
    critic = ScriptCritic(kb)
    xiaoxu = registry.get_pack("yuanzhongxiaoxu")

    # 1) 纯自然流（无钩子）模式：末尾出现私信/留资话术直接 VETO 拦截
    leaked_draft = ScriptDraftInput(
        title="预算50万别乱冲水硕",
        body=(
            "预算有限的家庭听我一句劝！选专业先戒掉名校光环。\n"
            "官网白纸黑字写清了就业去向，别光看排名。\n"
            "把你的预算、背景和想申的专业私信发我，我帮你把坑划掉。"
        ),
    )
    pure_report = critic.evaluate(leaked_draft, style_pack=xiaoxu, traffic_mode="pure_organic")
    assert not pure_report.passed
    assert "PURE_ORGANIC_HOOK_LEAK" in {v.code for v in pure_report.violations}

    # 同稿在轻互动钩子模式下不触发 PURE_ORGANIC_HOOK_LEAK
    soft_report = critic.evaluate(leaked_draft, style_pack=xiaoxu, traffic_mode="organic_soft_hook")
    assert "PURE_ORGANIC_HOOK_LEAK" not in {v.code for v in soft_report.violations}

    # 2) 纯自然流批量生成（mock）应自动收尾无私信词，且默认 L1 规则数未增加
    from app.rule_store import DEFAULT_L1_GLOBAL_RULES
    assert len(DEFAULT_L1_GLOBAL_RULES) == 10
    assert any(r["id"] == "L1-08" and "纯自然流" in r["text"] for r in DEFAULT_L1_GLOBAL_RULES)

    client = _make_client(tmp_path)
    resp = client.post(
        "/api/generate-batch",
        json={
            "topic": "低GPA如何冲英国G5",
            "target_countries": ["UK"],
            "style_pack_id": "bubugao",
            "architecture_ids": ["scene_freeze_reversal"],
            "traffic_mode": "pure_organic",
            "mode": "mock",
        },
    )
    assert resp.status_code == 200
    job = resp.json()
    deadline = time.monotonic() + 15
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/generate-batch/{job['job_id']}").json()
    assert job["status"] == "done"
    body = job["items"][0]["script"]["body"]
    assert "私信" not in body and "评论区" not in body
    assert job["items"][0]["script"]["critic_report"]["passed"] is True
