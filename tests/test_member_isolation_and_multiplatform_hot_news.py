"""验证：1) 全平台热点融合与容错；2) 知识库严格仅管理员可见；3) 历史文稿按人隔离；4) 成员规则完全隔离与管理员全局管理/提升。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from team_client import sign_in

from app.hot_news import CompositeHotNewsFetcher, HotNewsItem, HotNewsStore
from app.pipeline.writing_rules import select_prompt_rules
from app.rule_store import DynamicRuleStore, RuleOperation
from app.server import create_app


class _StubSocialFetcher:
    configured = True

    def fetch_raw(self):
        return [
            {"platform": "xiaohongshu", "platform_label": "小红书", "rank": 1, "title": "2026毕业求职新趋势", "hot_value": "940万", "summary": ""},
            {"platform": "douyin", "platform_label": "抖音", "rank": 1, "title": "多城地铁新线开通通勤大提速", "hot_value": "1100万", "summary": ""},
            {"platform": "weibo", "platform_label": "微博", "rank": 3, "title": "我国日均token调用量突破1200万亿", "hot_value": "62万", "summary": ""},
        ], ["xiaohongshu", "douyin", "weibo"]


class _StubWebFetcher:
    api_key = ""
    model = "gemini-3.5-flash"

    def fetch(self, date_str: str):
        return [
            HotNewsItem(
                id="news_web_01",
                platform="web_news",
                platform_label="全网新闻",
                category="global_news",
                category_label="国际时事",
                date=date_str,
                headline="多国更新高技能人才签证政策",
                source="权威媒体",
                summary="多个发达经济体调整技术类工签门槛。",
                bridge_angle="直接影响毕业后留当地工作的成功率。",
                suggested_topic="多国工签门槛大改，留学生还能留下来吗？",
                target_countries=["UK"],
                recommended_architecture="onion_four_layers",
            ),
        ], 0.05


def test_composite_hot_news_multi_platform_merge(tmp_path: Path):
    fetcher = CompositeHotNewsFetcher(
        social_fetcher=_StubSocialFetcher(),  # type: ignore[arg-type]
        gemini_fetcher=_StubWebFetcher(),  # type: ignore[arg-type]
        gemini_api_key="",
    )
    store = HotNewsStore(cache_path=tmp_path / "hot.json", fetcher=fetcher)
    feed = store.get_today_feed(auto_fetch=True)
    assert feed.source_mode == "live"
    platforms = {it.platform for it in feed.items}
    assert {"xiaohongshu", "douyin", "weibo", "web_news"}.issubset(platforms)
    assert set(feed.platforms_fetched) == platforms


def _lan_headers(ip: str) -> dict[str, str]:
    return {
        "X-Real-Client-IP": ip,
        "X-Forwarded-Host": "192.168.61.213:3088",
    }


def test_rbac_kb_history_and_member_rule_isolation(tmp_path: Path):
    app = create_app(
        history_path=tmp_path / "history.json",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=tmp_path / "rules.json",
        proposals_path=tmp_path / "proposals.json",
        hot_news_path=tmp_path / "hot_news.json",
        mcp_guard_path=tmp_path / "mcp_guard.json",
    )

    with TestClient(app) as admin_client:
        sign_in(admin_client)
        # 管理员创建两位普通成员 Alice 和 Bob
        r_a = admin_client.post(
            "/api/admin/members",
            json={"username": "alice", "display_name": "爱丽丝", "password": "password123", "role": "member"},
        )
        assert r_a.status_code == 200
        r_b = admin_client.post(
            "/api/admin/members",
            json={"username": "bob", "display_name": "鲍勃", "password": "password123", "role": "member"},
        )
        assert r_b.status_code == 200

        # 管理员可正常访问知识库
        assert admin_client.get("/api/kb/categories").status_code == 200

    with TestClient(app) as alice, TestClient(app) as bob, TestClient(app) as admin:
        sign_in(admin)
        alice_id, bob_id = r_a.json()["id"], r_b.json()["id"]
        h_alice = _lan_headers("192.168.61.101")
        h_bob = _lan_headers("192.168.61.102")

        assert alice.post("/api/auth/member-login", json={"username": "alice", "password": "password123"}, headers=h_alice).status_code == 200
        assert bob.post("/api/auth/member-login", json={"username": "bob", "password": "password123"}, headers=h_bob).status_code == 200

        # 1. 普通成员访问知识库一律 403
        assert alice.get("/api/kb/categories", headers=h_alice).status_code == 403
        assert alice.get("/api/kb/search?q=英国", headers=h_alice).status_code == 403
        assert bob.get("/api/kb/categories", headers=h_bob).status_code == 403

        # 2. 历史文稿按人严格隔离，仅管理员看全部
        s_alice = alice.post(
            "/api/history",
            headers=h_alice,
            json={
                "id": "script-alice-1",
                "title": "爱丽丝的专属稿件",
                "paragraphs": [{"id": "p1", "label": "正文", "text": "这是爱丽丝写的内容。"}],
            },
        )
        assert s_alice.status_code == 200
        assert s_alice.json()["ownerKey"] == alice_id

        s_bob = bob.post(
            "/api/history",
            headers=h_bob,
            json={
                "id": "script-bob-1",
                "title": "鲍勃的专属稿件",
                "paragraphs": [{"id": "p1", "label": "正文", "text": "这是鲍勃写的内容。"}],
            },
        )
        assert s_bob.status_code == 200

        alice_ids = [item["id"] for item in alice.get("/api/history", headers=h_alice).json()]
        bob_ids = [item["id"] for item in bob.get("/api/history", headers=h_bob).json()]
        admin_ids = [item["id"] for item in admin.get("/api/history").json()]

        assert alice_ids == ["script-alice-1"]
        assert bob_ids == ["script-bob-1"]
        assert "script-alice-1" in admin_ids and "script-bob-1" in admin_ids

        # 鲍勃不能删或改爱丽丝的稿件
        assert bob.delete("/api/history/script-alice-1", headers=h_bob).status_code == 403
        assert bob.post(
            "/api/history",
            headers=h_bob,
            json={"id": "script-alice-1", "title": "恶意篡改", "paragraphs": [{"id": "p1", "label": "正文", "text": "x"}]},
        ).status_code == 403

        # 3. 成员规则沉淀：直接仅对本人隔离生效，成员之间互不可见，且看不见管理员全局规则
        op_alice = RuleOperation(
            op_type="upsert_l1_rule",
            target_scope="l1",
            new_text="爱丽丝专属铁律：结尾必须用一句反问引导家长算预算账。",
            tags=["all"],
        )
        submit_res = alice.post(
            "/api/rule-agent/proposals",
            headers=h_alice,
            json={
                "source_mode": "direct_edit",
                "source_topic": "英国选校",
                "original_title": "英国选校",
                "original_body": "原稿内容",
                "revised_title": "英国选校",
                "revised_body": "改后内容",
                "summary": "结尾加反问预算引导",
                "operations": [op_alice.model_dump()],
                "conflict_report": {},
            },
        )
        assert submit_res.status_code == 200
        body = submit_res.json()
        assert body["applied_directly"] is True
        assert body["scope"] == "member_isolated"

        # 爱丽丝调用 /api/rules/my 和 /api/rules/active：能看见自己的规则，看不见全局 L1
        alice_my = alice.get("/api/rules/my", headers=h_alice).json()
        assert len(alice_my["rules"]) == 1
        assert "爱丽丝专属铁律" in alice_my["rules"][0]["text"]
        alice_active = alice.get("/api/rules/active", headers=h_alice).json()
        assert alice_active["l1_global_rules"] == []

        # 鲍勃完全看不见爱丽丝的规则
        bob_my = bob.get("/api/rules/my", headers=h_bob).json()
        assert bob_my["rules"] == []
        # 鲍勃无权访问管理员成员规则列表
        assert bob.get("/api/rules/admin/members", headers=h_bob).status_code == 403

        # 写稿规则路由验证：仅爱丽丝生效，鲍勃完全不受影响
        bundle = DynamicRuleStore(tmp_path / "rules.json").load()
        selected_alice = select_prompt_rules(bundle, country_codes=["UK"], operator_key=alice_id)
        selected_bob = select_prompt_rules(bundle, country_codes=["UK"], operator_key=bob_id)
        assert any("爱丽丝专属铁律" in line for line in selected_alice["l3_lines"])
        assert not any("爱丽丝专属铁律" in line for line in selected_bob["l3_lines"])

        # 4. 管理员可以查看，未经提交不得提升成员规则
        admin_members = admin.get("/api/rules/admin/members").json()["members"]
        assert len(admin_members) == 1
        assert admin_members[0]["operator_key"] == alice_id
        rule_id = admin_members[0]["rules"][0]["id"]

        before_global_count = len(admin.get("/api/rules/active").json()["l1_global_rules"])
        prom = admin.post(f"/api/rules/admin/members/{alice_id}/rules/{rule_id}/promote")
        assert prom.status_code == 403
        after_global_count = len(admin.get("/api/rules/active").json()["l1_global_rules"])
        assert after_global_count == before_global_count

        # 爱丽丝可以启停与删除自己的规则
        assert alice.patch(f"/api/rules/my/{rule_id}", headers=h_alice, json={"enabled": False}).status_code == 200
        assert alice.delete(f"/api/rules/my/{rule_id}", headers=h_alice).status_code == 200
        assert alice.get("/api/rules/my", headers=h_alice).json()["rules"] == []
