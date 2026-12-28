"""阶段 3 博主拆解工坊（Disassembly Studio）全链路单元测试与 API 集成测试。"""

import hashlib
import json
import shutil
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.disassembly_studio import (
    CreatorInfo,
    CreatorSampleBundle,
    CreatorSampleItem,
    parse_pasted_or_json_samples,
    validate_style_pack_model,
)
from app.server import create_app
from app.style_packs import StylePackRegistry

MEMBER_HEADERS = {"X-Real-Client-Ip": "192.168.1.99", "X-Operator-Name": "member_test"}
ADMIN_HEADERS = {"X-Real-Client-Ip": "127.0.0.1", "X-Operator-Name": "admin_test"}


def _make_isolated_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    packs_dir = tmp_path / "style_packs"
    src_xiaolin = Path(__file__).resolve().parents[1] / "style_packs" / "xiaolin"
    shutil.copytree(src_xiaolin, packs_dir / "xiaolin")
    asr_cache_dir = tmp_path / "asr_cache"
    api = create_app(
        history_path=tmp_path / "history.json",
        kb_dir=tmp_path / "kb",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=tmp_path / "rules.json",
        proposals_path=tmp_path / "proposals.json",
        hot_news_path=tmp_path / "hot_news.json",
        mcp_guard_path=tmp_path / "mcp_guard.json",
        style_packs_dir=packs_dir,
        disassembly_jobs_path=tmp_path / "disassembly_jobs.json",
        disassembly_uploads_dir=tmp_path / "disassembly_uploads",
        asr_cache_dir=asr_cache_dir,
    )
    return TestClient(api), packs_dir, asr_cache_dir


def test_parse_pasted_transcripts_and_reject_video_caption_substitute(tmp_path: Path):
    client, _, _ = _make_isolated_client(tmp_path)
    bundle_json = json.dumps({
        "schema_version": "1.0",
        "source_adapter": "browser",
        "creator": {"platform": "xiaohongshu", "nickname": "板儿姐测试"},
        "samples": [
            {
                "note_id": "v_no_transcript",
                "note_type": "video",
                "title": "无逐字稿视频",
                "caption_body": "这是一段很长的视频配文但没有真实转写逐字稿，按照工程底线绝对不能拿来冒充口播稿。" * 4,
                "transcript": None,
                "like_count": 9999,
            },
            {
                "note_id": "v_good_1",
                "note_type": "video",
                "title": "买电车避坑1",
                "transcript": (
                    "打算买电车的听我一句劝！别再被销售忽悠了。什么？你说大家都买这台，应该没问题？"
                    "别自己骗自己！你以为续航标600公里冬天就能跑600？大错特错！我是板儿姐测试，今天直截了当说，"
                    "电池衰减和保修条款白纸黑字写在那儿，千万别踩坑，回去先查这三项再交定金。"
                ),
                "like_count": 3200,
            },
            {
                "note_id": "v_good_2",
                "note_type": "video",
                "title": "高危词样本2",
                "transcript": (
                    "预算十五万想买新能源先停一下！听我一句劝，这笔账你算清了吗？"
                    "别听外面瞎吹什么保录包过或者加我微信领内部名额，醒醒吧，市场只看结果不看面子。"
                    "你就死盯一条：把三电质保和保险账单摊开算清，再决定买不买！"
                ),
                "like_count": 2800,
            },
        ],
    }, ensure_ascii=False)

    # 非管理员无权访问拆解工坊
    denied = client.get("/api/disassembly/jobs", headers=MEMBER_HEADERS)
    assert denied.status_code == 403

    resp = client.post(
        "/api/disassembly/jobs/from-text",
        headers=ADMIN_HEADERS,
        json={
            "creator_nickname": "板儿姐测试",
            "raw_text": bundle_json,
            "preferred_format_type": "solo_teleprompter",
            "mode": "mock",
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()

    deadline = time.monotonic() + 15
    while job["status"] in {"queued", "transcribing", "diagnosing", "extracting"} and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/disassembly/jobs/{job['job_id']}", headers=ADMIN_HEADERS).json()

    assert job["status"] == "awaiting_confirmation", job
    checkup = job["checkup"]
    assert checkup["sample_total"] == 3
    assert checkup["sample_selected"] == 2
    assert checkup["sample_filtered_out"] == 1
    assert any("配文替代" in f["reason"] for f in checkup["filtered_samples"])
    assert checkup["recommended_archetype"] == "short_sharp_pain"
    assert checkup["recommended_format_type"] == "solo_teleprompter"
    assert len(checkup["stripped_risk_findings"]) >= 1
    assert "板儿姐测试" in checkup["suggested_forbidden_terms"]
    assert checkup["validation_errors"] == []

    # 管理员 HITL 确认一键上线至创作中心
    pub_resp = client.post(
        f"/api/disassembly/jobs/{job['job_id']}/publish",
        headers=ADMIN_HEADERS,
        json={
            "pack_id": "banerjie_demo",
            "display_name": "板儿姐｜短平快避坑",
            "format_type": "solo_teleprompter",
            "forbidden_identity_terms": ["板儿姐测试", "板儿姐", "电车工程师"],
            "overwrite": False,
        },
    )
    assert pub_resp.status_code == 200, pub_resp.text
    pub_data = pub_resp.json()
    assert pub_data["job"]["status"] == "published"
    assert pub_data["style_pack"]["pack_id"] == "banerjie_demo"

    # 验证热加载：立刻出现在 /api/style-packs 并可直接用于写稿生成
    packs_resp = client.get("/api/style-packs")
    assert packs_resp.status_code == 200
    pack_ids = [p["pack_id"] for p in packs_resp.json()["style_packs"]]
    assert "banerjie_demo" in pack_ids

    arch_id = pub_data["style_pack"]["architectures"][0]["id"]
    batch_resp = client.post(
        "/api/generate-batch",
        headers=ADMIN_HEADERS,
        json={
            "topic": "低GPA如何冲英国G5",
            "target_countries": ["UK"],
            "style_pack_id": "banerjie_demo",
            "architecture_ids": [arch_id],
            "mode": "mock",
        },
    )
    assert batch_resp.status_code == 200, batch_resp.text
    assert batch_resp.json()["style_pack_id"] == "banerjie_demo"

    # 默认基准 xiaolin 受保护不可删除；自定义包可下线删除
    del_xiaolin = client.delete("/api/style-packs/xiaolin", headers=ADMIN_HEADERS)
    assert del_xiaolin.status_code == 400

    del_custom = client.delete("/api/style-packs/banerjie_demo", headers=ADMIN_HEADERS)
    assert del_custom.status_code == 200
    assert "banerjie_demo" not in [p["pack_id"] for p in del_custom.json()["style_packs"]]


def test_media_upload_uses_funasr_cache_and_completes_pipeline(tmp_path: Path):
    client, _, asr_cache_dir = _make_isolated_client(tmp_path)
    fake_mp4 = b"fake-mp4-binary-payload-for-cache-test-001"
    note_id = f"media_{hashlib.sha256(fake_mp4).hexdigest()[:16]}"
    asr_cache_dir.mkdir(parents=True, exist_ok=True)
    cached_transcript = (
        "前几天有位候选人条件很好，拿着大厂经历急着问我能不能直接去谈薪？"
        "听到这儿我直接叫停了他。没有冒犯的意思，但站在招聘方对面看一眼，你这个顺序反了。"
        "上周复盘过一个类似案例，条件其实不差，可偏偏前期没核对岗位真实门槛，结果连着几轮都没推进。"
        "把顺序调一下，先把核心匹配度对齐，少一点想当然的假设，主动权才在你手里。"
    )
    (asr_cache_dir / f"{note_id}.json").write_text(
        json.dumps({"note_id": note_id, "transcript": cached_transcript, "speaker_segments": []}, ensure_ascii=False),
        encoding="utf-8",
    )

    resp = client.post(
        "/api/disassembly/jobs/from-media",
        headers=ADMIN_HEADERS,
        data={
            "creator_nickname": "猎头案例博主",
            "platform": "xiaohongshu",
            "preferred_format_type": "solo_teleprompter",
            "mode": "mock",
        },
        files=[("files", ("demo_case.mp4", fake_mp4, "video/mp4"))],
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()

    deadline = time.monotonic() + 15
    while job["status"] in {"queued", "transcribing", "diagnosing", "extracting"} and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/disassembly/jobs/{job['job_id']}", headers=ADMIN_HEADERS).json()

    assert job["status"] == "awaiting_confirmation", job
    assert job["checkup"]["transcribed_count"] == 1
    assert job["checkup"]["asr_cache_hits"] == 1
    assert job["checkup"]["recommended_archetype"] == "story_dialogue_reversal"


def test_parse_pasted_markdown_blocks_and_validate_builtin_packs():
    text = (
        "=== 避坑第一篇 ===\n"
        "预算有限千万别盲目冲热门商科，先把课表和就业出口算清楚，别自己骗自己！\n\n"
        "=== 避坑第二篇 ===\n"
        "均分八十出头别硬撞大池子，回头看看交叉专业，竞争直接少一半，听我一句劝先查官网。"
    )
    bundle = parse_pasted_or_json_samples(creator_nickname="避坑测试号", raw_text=text)
    assert len(bundle.samples) == 2
    assert bundle.samples[0].title == "避坑第一篇"

    registry = StylePackRegistry()
    for pack in registry.list_packs():
        errors, _ = validate_style_pack_model(pack)
        assert errors == [], f"{pack.pack_id} 校验失败: {errors}"
