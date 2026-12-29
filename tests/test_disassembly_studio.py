"""阶段 3 冲刺 A 全链路单元测试与 API 集成测试：链接采集 + FunASR 缓存 + Skill 同源拆解 + 个人/共享知识库双写隔离。"""

import json
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from team_client import login_headers

from app.disassembly_studio import (
    CreatorInfo,
    CreatorSampleBundle,
    CreatorSampleItem,
    load_skill_methodology_files,
    validate_style_pack_model,
)
from app.server import create_app
from app.socialdatax_collector import extract_profile_url_and_platform
from app.style_packs import StylePackRegistry

MEMBER_A_HEADERS, MEMBER_B_HEADERS, ADMIN_HEADERS = {}, {}, {}


class _FakeSocialDataXCollector:
    def __init__(self, asr_cache_dir: Path, scenario: str = "default"):
        self.asr_cache_dir = asr_cache_dir
        self.scenario = scenario

    def collect_creator(
        self,
        raw_profile_url: str,
        *,
        limit: int = 20,
        sort_by: str = "likes",
        explicit_platform: str = "auto",
        creator_nickname_override: str = "",
        progress_callback: Any = None,
    ):
        url, platform = extract_profile_url_and_platform(raw_profile_url, explicit_platform)
        if progress_callback:
            progress_callback("模拟按点赞降序抓取 Top N 视频")

        if self.scenario == "caption_rejected":
            bundle = CreatorSampleBundle(
                source_adapter="socialdatax",
                creator=CreatorInfo(
                    platform=platform,
                    creator_id="xhs_shared_demo",
                    nickname=creator_nickname_override or "测试共享博主",
                    profile_url=url,
                ),
                samples=[
                    CreatorSampleItem(
                        note_id="v_no_transcript",
                        note_type="video",
                        title="无逐字稿视频",
                        caption_body="这是一段很长的配文但没有转写逐字稿，绝不能拿来冒充口播稿。" * 4,
                        transcript=None,
                        like_count=9999,
                    ),
                    CreatorSampleItem(
                        note_id="v_good_1",
                        note_type="video",
                        title="有效高赞口播",
                        transcript=(
                            "打算买电车的听我一句劝！别再被销售忽悠了。什么？你说大家都买这台，应该没问题？"
                            "别自己骗自己！你以为标600公里冬天就能跑600？大错特错！今天直截了当说，"
                            "电池衰减和质保条款白纸黑字写在那儿，千万别踩坑，回去先查这三项再交定金。"
                        ),
                        like_count=3200,
                    ),
                ],
            )
            return bundle, {"platform": platform, "scanned_total": 10, "selected_count": 2, "limit_requested": limit, "sort_by": sort_by}

        if self.scenario == "cache_hit":
            bundle = CreatorSampleBundle(
                source_adapter="socialdatax",
                creator=CreatorInfo(
                    platform=platform,
                    creator_id="xhs_cache_demo",
                    nickname=creator_nickname_override or "猎头案例博主",
                    profile_url=url,
                ),
                samples=[
                    CreatorSampleItem(
                        note_id="cached_video_001",
                        note_type="video",
                        title="候选人谈薪反常识复盘",
                        video_url="https://example.com/demo.mp4",
                        transcript=None,
                        like_count=5600,
                    ),
                ],
            )
            return bundle, {"platform": platform, "scanned_total": 12, "selected_count": 1, "limit_requested": limit, "sort_by": sort_by}

        bundle = CreatorSampleBundle(
            source_adapter="socialdatax",
            creator=CreatorInfo(
                platform=platform,
                creator_id="xhs_demo_001",
                nickname=creator_nickname_override or "板儿姐聊电车",
                profile_url=url,
            ),
            samples=[
                CreatorSampleItem(
                    note_id="sdx_top_1",
                    note_type="video",
                    title="电车冬季续航真相",
                    transcript=(
                        "想买电车的听我一句劝！别再被销售忽悠了。什么？你说大家都买这台，应该没问题？"
                        "别自己骗自己！你以为续航标600公里冬天就能跑600？大错特错！我是板儿姐聊电车，"
                        "今天直截了当说，电池衰减和三电质保白纸黑字写在那儿，千万别踩坑，回去先查这三项！"
                    ),
                    like_count=18500,
                    collect_count=6200,
                ),
                CreatorSampleItem(
                    note_id="sdx_top_2",
                    note_type="video",
                    title="买新能源千万别碰的坑",
                    transcript=(
                        "预算十五万想买新能源先停一下！听我一句劝，这笔账你算清了吗？"
                        "别听外面瞎吹保录包过或加我微信领内部名额，醒醒吧，市场只看结果不看面子。"
                        "你就死盯一条：把保险账单和首任车主质保条款摊开算清，再决定交不交定金！"
                    ),
                    like_count=9400,
                    collect_count=3100,
                ),
            ],
        )
        return bundle, {"platform": platform, "scanned_total": 40, "selected_count": 2, "limit_requested": limit, "sort_by": sort_by}


def _make_isolated_client(tmp_path: Path, scenario: str = "default") -> tuple[TestClient, Path, Path, Path]:
    packs_dir = tmp_path / "style_packs"
    src_xiaolin = Path(__file__).resolve().parents[1] / "style_packs" / "xiaolin"
    shutil.copytree(src_xiaolin, packs_dir / "xiaolin")
    asr_cache_dir = tmp_path / "asr_cache"
    creator_kb_dir = tmp_path / "creator_kb_docs"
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
        creator_kb_dir=creator_kb_dir,
        asr_cache_dir=asr_cache_dir,
        socialdatax_collector_factory=lambda: _FakeSocialDataXCollector(asr_cache_dir, scenario=scenario),
    )
    MEMBER_A_HEADERS.update(login_headers(api, "alice"))
    MEMBER_B_HEADERS.update(login_headers(api, "bob"))
    ADMIN_HEADERS.update(login_headers(api, "testadmin", "admin"))
    return TestClient(api), packs_dir, asr_cache_dir, creator_kb_dir


def test_url_disassembly_member_isolation_and_dual_write_handbook(tmp_path: Path):
    client, _, _, creator_kb_dir = _make_isolated_client(tmp_path)

    resp = client.post(
        "/api/disassembly/jobs/from-url",
        headers=MEMBER_A_HEADERS,
        json={
            "profile_url": "复制打开小红书 https://www.xiaohongshu.com/user/profile/6419bc4d00000000120100e5 查看主页",
            "limit": 15,
            "sort_by": "likes",
            "visibility": "shared",  # 非管理员即使传 shared 也必须强制降级为 personal
            "mode": "mock",
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["visibility"] == "personal"
    assert job["requested_limit"] == 15

    deadline = time.monotonic() + 15
    while job["status"] in {"queued", "collecting", "transcribing", "diagnosing", "extracting"} and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/disassembly/jobs/{job['job_id']}", headers=MEMBER_A_HEADERS).json()

    assert job["status"] == "awaiting_confirmation", job
    checkup = job["checkup"]
    assert checkup["skill_source_loaded"] is True
    assert checkup["recommended_archetype"] == "short_sharp_pain"
    assert checkup["recommended_format_type"] == "solo_teleprompter"
    assert len(checkup["selected_samples"]) == 2
    assert checkup["selected_samples"][0]["like_count"] == 18500
    assert len(checkup["stripped_risk_findings"]) >= 1
    assert "板儿姐聊电车" in checkup["suggested_forbidden_terms"]

    pub_resp = client.post(
        f"/api/disassembly/jobs/{job['job_id']}/publish",
        headers=MEMBER_A_HEADERS,
        json={
            "pack_id": "alice_ev_pack",
            "display_name": "板儿姐｜电车避坑",
            "public_persona_label": "硬核工程嘴替",
            "visibility": "shared",
            "forbidden_identity_terms": ["板儿姐聊电车", "板儿姐"],
        },
    )
    assert pub_resp.status_code == 200, pub_resp.text
    pub = pub_resp.json()
    assert pub["style_pack"]["visibility"] == "personal"
    assert pub["style_pack"]["owner_key"] == client.get("/api/auth/me", headers=MEMBER_A_HEADERS).json()["account_id"]
    assert pub["style_pack"]["public_persona_label"] == "硬核工程嘴替"
    assert pub["handbook_path"]
    handbook_file = creator_kb_dir / pub["handbook_path"]
    assert handbook_file.is_file()
    handbook_text = handbook_file.read_text(encoding="utf-8")
    assert "isolation: structure_only" in handbook_text
    assert "电车冬季续航真相" in handbook_text

    packs_a = [p["pack_id"] for p in client.get("/api/style-packs", headers=MEMBER_A_HEADERS).json()["style_packs"]]
    packs_b = [p["pack_id"] for p in client.get("/api/style-packs", headers=MEMBER_B_HEADERS).json()["style_packs"]]
    packs_admin = [p["pack_id"] for p in client.get("/api/style-packs", headers=ADMIN_HEADERS).json()["style_packs"]]
    assert "alice_ev_pack" in packs_a
    assert "alice_ev_pack" not in packs_b
    assert "alice_ev_pack" in packs_admin

    assert client.get("/api/disassembly/handbooks/alice_ev_pack", headers=MEMBER_A_HEADERS).status_code == 200
    assert client.get("/api/disassembly/handbooks/alice_ev_pack", headers=MEMBER_B_HEADERS).status_code == 403
    assert client.delete("/api/style-packs/alice_ev_pack", headers=MEMBER_B_HEADERS).status_code == 403

    del_a = client.delete("/api/style-packs/alice_ev_pack", headers=MEMBER_A_HEADERS)
    assert del_a.status_code == 200
    assert not handbook_file.exists()


def test_admin_shared_pack_visible_to_all_members_and_video_caption_rejected(tmp_path: Path):
    client, _, _, _ = _make_isolated_client(tmp_path, scenario="caption_rejected")

    resp = client.post(
        "/api/disassembly/jobs/from-url",
        headers=ADMIN_HEADERS,
        json={
            "profile_url": "https://www.xiaohongshu.com/user/profile/6419bc4d00000000120100e5",
            "limit": 10,
            "visibility": "shared",
            "mode": "mock",
        },
    )
    assert resp.status_code == 200
    job = resp.json()
    deadline = time.monotonic() + 15
    while job["status"] in {"queued", "collecting", "transcribing", "diagnosing", "extracting"} and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/disassembly/jobs/{job['job_id']}", headers=ADMIN_HEADERS).json()

    assert job["status"] == "awaiting_confirmation"
    assert job["checkup"]["sample_filtered_out"] == 1
    assert any("配文替代" in f["reason"] for f in job["checkup"]["filtered_samples"])

    pub = client.post(
        f"/api/disassembly/jobs/{job['job_id']}/publish",
        headers=ADMIN_HEADERS,
        json={"pack_id": "team_shared_demo", "visibility": "shared"},
    )
    assert pub.status_code == 200
    assert pub.json()["style_pack"]["visibility"] == "shared"

    packs_b = [p["pack_id"] for p in client.get("/api/style-packs", headers=MEMBER_B_HEADERS).json()["style_packs"]]
    assert "team_shared_demo" in packs_b
    assert client.delete("/api/style-packs/team_shared_demo", headers=MEMBER_B_HEADERS).status_code == 403
    assert client.delete("/api/style-packs/team_shared_demo", headers=ADMIN_HEADERS).status_code == 200
    assert client.delete("/api/style-packs/xiaolin", headers=ADMIN_HEADERS).status_code == 403


def test_url_disassembly_uses_funasr_cache_and_skill_files_exist(tmp_path: Path):
    client, _, asr_cache_dir, _ = _make_isolated_client(tmp_path, scenario="cache_hit")
    from app.workspace import digest
    asr_cache_dir /= digest(client.get("/api/auth/me", headers=MEMBER_A_HEADERS).json()["account_id"])
    asr_cache_dir.mkdir(parents=True, exist_ok=True)
    cached_transcript = (
        "前几天有位候选人条件很好，拿着大厂经历急着问我能不能直接去谈薪？"
        "听到这儿我直接叫停了他。没有冒犯的意思，但站在招聘方对面看一眼，你这个顺序反了。"
        "上周复盘过一个类似案例，条件其实不差，可偏偏前期没核对岗位真实门槛，结果连着几轮都没推进。"
        "把顺序调一下，先把核心匹配度对齐，少一点想当然的假设，主动权才在你手里。"
    )
    (asr_cache_dir / "cached_video_001.json").write_text(
        json.dumps({"note_id": "cached_video_001", "transcript": cached_transcript, "speaker_segments": []}, ensure_ascii=False),
        encoding="utf-8",
    )

    resp = client.post(
        "/api/disassembly/jobs/from-url",
        headers=MEMBER_A_HEADERS,
        json={
            "profile_url": "https://www.douyin.com/user/MS4wLjABAAAAfGQaOagaBXe1i_wzZ2xzITZdyg08laclhypzTmLJkPq3nyoZ_iv0sCe210JEnCC9",
            "limit": 5,
            "mode": "mock",
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()

    deadline = time.monotonic() + 15
    while job["status"] in {"queued", "collecting", "transcribing", "diagnosing", "extracting"} and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/disassembly/jobs/{job['job_id']}", headers=MEMBER_A_HEADERS).json()

    assert job["status"] == "awaiting_confirmation", job
    assert job["checkup"]["transcribed_count"] == 1
    assert job["checkup"]["asr_cache_hits"] == 1
    assert job["checkup"]["recommended_archetype"] == "story_dialogue_reversal"
    assert job["checkup"]["recommended_format_type"] == "solo_teleprompter"

    skill_docs = load_skill_methodology_files()
    assert skill_docs["skill_md"] and skill_docs["archetypes_md"] and skill_docs["schemas_md"]

    registry = StylePackRegistry()
    for pack in registry.list_packs():
        errors, _ = validate_style_pack_model(pack)
        assert errors == [], f"{pack.pack_id} 校验失败: {errors}"
        assert pack.manifest.public_persona_label
        assert pack.manifest.industry_agnostic is True


def test_disassembly_three_category_traffic_classification():
    from app.disassembly_studio import _clean_and_dedup_samples, classify_sample_traffic_type

    pure_text = (
        "前几天有位客户急匆匆问我能不能跨申热门方向？听到这儿我直接叫停了他。"
        "站在审核方对面看一眼，你的成绩单和核心先修课压根没对齐。"
        "把顺序调一下，前期把规则核对透，少一点想当然的假设，结果自然稳很多。"
    )
    soft_hook_text = (
        "预算只有四五十万的普通家庭听我一句劝！选专业第一步就是先戒掉名校光环。"
        "什么？你说发朋友圈有面子？市场只看结果不看面子。"
        "如果还有拿不准的地方，可以在评论区评论或者私信问我。"
    )
    paid_ad_text = (
        "今天给大家推荐一款超好用的限时秒杀好物，点击下方链接直接领专属优惠券下单立减！"
        "原价999今天直播间拍只要199，赶紧冲小黄车！"
    )

    assert classify_sample_traffic_type(pure_text)[0] == "organic_pure"
    assert classify_sample_traffic_type(soft_hook_text)[0] == "organic_soft_hook"
    assert classify_sample_traffic_type(paid_ad_text)[0] == "paid_ad"

    samples = [
        CreatorSampleItem(note_id="n1", title="纯自然流", transcript=pure_text, like_count=5000),
        CreatorSampleItem(note_id="n2", title="自然流轻钩子", transcript=soft_hook_text, like_count=4000),
        CreatorSampleItem(note_id="n3", title="纯信息流广告", transcript=paid_ad_text, like_count=9999),
    ]
    kept, filtered = _clean_and_dedup_samples(samples)
    assert [item.note_id for item, _ in kept] == ["n1", "n2"]
    assert len(filtered) == 1
    assert filtered[0].note_id == "n3"
    assert "第3类·纯信息流/广告" in filtered[0].reason


def test_extract_risk_and_identity_ignores_generic_phrases():
    from app.disassembly_studio import _extract_risk_and_identity

    creator = CreatorInfo(nickname="测试博主")
    samples = [
        (
            CreatorSampleItem(note_id="g1", title="职场干货"),
            "大家好，我是测试博主。最近很多人都在关注这个话题，也总在关注你的老板怎么想，其实打工人的核心是能力迁移。",
        )
    ]
    _, forbidden = _extract_risk_and_identity(creator, samples)
    assert "测试博主" in forbidden
    assert "这个话题" not in forbidden
    assert "你的老板" not in forbidden
    assert "打工" not in forbidden
