"""今日热点借势模块与专业知识通俗化规则测试。"""

from pathlib import Path

from team_client import SignedClient as TestClient

from app.hot_news import (
    HotNewsContext,
    HotNewsItem,
    HotNewsStore,
    _today_beijing,
    format_hot_news_bridge_prompt,
)
from app.pipeline.writing_rules import build_v14_python_writing_rules
from app.rule_store import DEFAULT_L1_GLOBAL_RULES
from app.server import create_app


class _FakeHotNewsFetcher:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def fetch(self, date_str: str) -> tuple[list[HotNewsItem], float]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("模拟网络抖动")
        return [
            HotNewsItem(
                id=f"news_{self.calls}_01",
                category="finance_jobs",
                category_label="财经职场",
                date=date_str,
                headline="美元汇率跌到6块7",
                source="中国外汇交易中心",
                summary="相比前两年7.2高位，换10万美元账面少花五六万人民币。",
                bridge_angle="汇率省下的钱别在选校和签证坑里全吐回去。",
                suggested_topic="美元跌到6块7，去美国留学真省钱了？",
                target_countries=["US"],
                recommended_architecture="onion_four_layers",
            ),
            HotNewsItem(
                id=f"news_{self.calls}_02",
                category="ai_tech",
                category_label="AI科技",
                date=date_str,
                headline="AI加速替代传统初级岗位",
                source="行业媒体",
                summary="纯机械执行类初级岗位缩减，复合型技术人才更吃香。",
                bridge_angle="选专业别再只看名校光环，要盯准抗替代方向。",
                suggested_topic="AI抢饭碗时代，留学选什么专业最抗打？",
                target_countries=["US", "UK"],
                recommended_architecture="evolution_blocks",
            ),
        ], 0.03


def test_plain_language_rule_solidified():
    v14 = "\n".join(build_v14_python_writing_rules())
    assert "专业知识通俗化" in v14
    l1_10 = next(r for r in DEFAULT_L1_GLOBAL_RULES if r["id"] == "L1-10")
    assert "专业知识通俗化" in l1_10["text"]
    assert "大白话" in l1_10["text"]


def test_hot_news_store_daily_cache_refresh_and_fallback(tmp_path: Path):
    cache_path = tmp_path / "hot_news_cache.json"
    fetcher = _FakeHotNewsFetcher()
    store = HotNewsStore(cache_path=cache_path, fetcher=fetcher)

    first = store.get_today_feed(auto_fetch=True)
    assert first.source_mode == "live"
    assert first.cached is False
    assert len(first.items) == 2
    assert fetcher.calls == 1

    # 同日二次读取直接命中缓存，不重复调 fetcher
    second = store.get_today_feed(auto_fetch=True)
    assert second.source_mode == "cache"
    assert second.cached is True
    assert len(second.items) == 2
    assert fetcher.calls == 1

    # 强制刷新触发 fetcher
    refreshed = store.refresh_today_feed()
    assert refreshed.source_mode == "live"
    assert fetcher.calls == 2

    # 刷新失败时优雅回退到缓存
    fetcher.fail = True
    degraded = store.refresh_today_feed()
    assert degraded.source_mode == "cache"
    assert len(degraded.items) == 2
    assert "缓存" in degraded.notice


def test_format_hot_news_bridge_prompt():
    assert format_hot_news_bridge_prompt(None) == ""
    ctx = HotNewsContext(
        news_id="n1",
        category="finance_jobs",
        date=_today_beijing(),
        headline="美元汇率跌到6块7",
        source="中新网",
        summary="换10万美元少花五六万。",
        bridge_angle="汇率省下的钱别在选校坑里吐回去。",
    )
    block = format_hot_news_bridge_prompt(ctx)
    assert "3-1-6" in block
    assert "美元汇率跌到6块7" in block
    assert "大白话" in block


def test_hot_news_api_and_batch_context(tmp_path: Path):
    fetcher = _FakeHotNewsFetcher()
    app = create_app(
        history_path=tmp_path / "history.json",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=tmp_path / "rules.json",
        proposals_path=tmp_path / "proposals.json",
        hot_news_path=tmp_path / "hot_news.json",
        hot_news_fetcher=fetcher,
    )
    client = TestClient(app)

    res = client.get("/api/hot-news")
    assert res.status_code == 200
    body = res.json()
    assert len(body["items"]) == 2
    assert body["items"][0]["category_label"] == "财经职场"

    res_cached = client.get("/api/hot-news")
    assert res_cached.status_code == 200
    assert res_cached.json()["cached"] is True
    assert fetcher.calls == 1

    res_refresh = client.post("/api/hot-news/refresh")
    assert res_refresh.status_code == 200
    assert fetcher.calls == 2

    # 验证 /api/generate-batch 接受 hot_news_context 且 mock 模式下正常创建任务
    batch_res = client.post(
        "/api/generate-batch",
        json={
            "topic": "美元跌到6块7，去美国留学真省钱了？",
            "target_countries": ["US"],
            "architecture_ids": ["onion_four_layers"],
            "mode": "mock",
            "hot_news_context": {
                "news_id": "news_1_01",
                "category": "finance_jobs",
                "date": _today_beijing(),
                "headline": "美元汇率跌到6块7",
                "source": "中国外汇交易中心",
                "summary": "换10万美元少花五六万。",
                "bridge_angle": "别把汇率红利吐回给选校坑。",
            },
        },
    )
    assert batch_res.status_code == 200
    assert batch_res.json()["job_id"]
