"""今日热点借势模块：每日联网抓取财经职场/AI科技/留学政策权威热闻，本地缓存全团队共享，并生成 3-1-6 热点借势写稿提示。"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, Field

from app.pipeline.cost_tracker import UsageTracker

_BEIJING_TZ = timezone(timedelta(hours=8))
HotNewsCategory = Literal["finance_jobs", "ai_tech", "study_policy"]

HOT_NEWS_CATEGORY_LABELS: dict[HotNewsCategory, str] = {
    "finance_jobs": "财经职场",
    "ai_tech": "AI科技",
    "study_policy": "留学政策",
}

_VALID_COUNTRY_CODES = frozenset({"UK", "US", "HK", "SG", "AU", "NZ", "CA", "MO", "EU_CH_ASIA"})
_VALID_ARCHITECTURES = frozenset({
    "evolution_blocks",
    "detective_flashback",
    "ideal_model_plus_friction",
    "onion_four_layers",
    "multi_entity_comparison",
})


def _today_beijing() -> str:
    return datetime.now(_BEIJING_TZ).strftime("%Y-%m-%d")


def _now_iso() -> str:
    return datetime.now(_BEIJING_TZ).isoformat()


class HotNewsItem(BaseModel):
    id: str = Field(default_factory=lambda: f"news_{uuid4().hex[:8]}")
    category: HotNewsCategory = "finance_jobs"
    category_label: str = "财经职场"
    date: str = Field(default_factory=_today_beijing)
    headline: str = Field(min_length=4, max_length=60)
    source: str = ""
    summary: str = Field(min_length=6, max_length=320)
    bridge_angle: str = Field(min_length=4, max_length=160)
    suggested_topic: str = Field(min_length=4, max_length=60)
    target_countries: list[str] = Field(default_factory=list)
    recommended_architecture: str = "onion_four_layers"


class HotNewsFeed(BaseModel):
    date: str = Field(default_factory=_today_beijing)
    updated_at: str = Field(default_factory=_now_iso)
    items: list[HotNewsItem] = Field(default_factory=list)
    cached: bool = False
    cost_cny: float = 0.0
    source_mode: Literal["live", "cache", "empty"] = "empty"
    notice: str = ""


class HotNewsContext(BaseModel):
    """写稿请求携带的已选中热点新闻上下文（可选）。"""
    news_id: str = ""
    category: str = ""
    date: str = ""
    headline: str = Field(min_length=2, max_length=120)
    source: str = ""
    summary: str = Field(default="", max_length=500)
    bridge_angle: str = Field(default="", max_length=240)


class HotNewsFetcher(Protocol):
    def fetch(self, date_str: str) -> tuple[list[HotNewsItem], float]: ...


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    fenced = re.search(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", cleaned, re.IGNORECASE)
    candidate = fenced.group(1) if fenced else cleaned
    if not candidate.startswith("["):
        start = candidate.find("[")
        end = candidate.rfind("]")
        if start != -1 and end > start:
            candidate = candidate[start:end + 1]
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return []
    return [row for row in parsed if isinstance(row, dict)] if isinstance(parsed, list) else []


def _normalize_news_items(raw_items: list[dict[str, Any]], date_str: str) -> list[HotNewsItem]:
    items: list[HotNewsItem] = []
    seen_headlines: set[str] = set()
    for idx, row in enumerate(raw_items):
        headline = str(row.get("headline") or row.get("title") or "").strip()
        summary = str(row.get("summary") or "").strip()
        bridge_angle = str(row.get("bridge_angle") or "").strip()
        suggested_topic = str(row.get("suggested_topic") or "").strip()
        if not headline or not summary or not bridge_angle or not suggested_topic:
            continue
        key = re.sub(r"\s+", "", headline).casefold()
        if key in seen_headlines:
            continue
        seen_headlines.add(key)

        raw_cat = str(row.get("category") or "finance_jobs").strip()
        category: HotNewsCategory = (
            raw_cat if raw_cat in HOT_NEWS_CATEGORY_LABELS else "finance_jobs"  # type: ignore[assignment]
        )
        raw_countries = row.get("target_countries") or []
        countries = [
            str(c).strip().upper()
            for c in (raw_countries if isinstance(raw_countries, list) else [raw_countries])
            if str(c).strip().upper() in _VALID_COUNTRY_CODES
        ]
        arch = str(row.get("recommended_architecture") or "onion_four_layers").strip()
        if arch not in _VALID_ARCHITECTURES:
            arch = "onion_four_layers"

        item_date = str(row.get("date") or date_str).strip()[:10] or date_str
        source = str(row.get("source") or "权威媒体").strip()[:40]
        try:
            items.append(HotNewsItem(
                id=f"news_{date_str.replace('-', '')}_{idx + 1:02d}",
                category=category,
                category_label=HOT_NEWS_CATEGORY_LABELS[category],
                date=item_date,
                headline=headline[:60],
                source=source,
                summary=summary[:320],
                bridge_angle=bridge_angle[:160],
                suggested_topic=suggested_topic[:60],
                target_countries=countries[:3],
                recommended_architecture=arch,
            ))
        except Exception:
            continue
        if len(items) >= 8:
            break
    return items


class GeminiHotNewsFetcher:
    """复用现有 Gemini Grounded Search（Google 实时联网），每天抓 6～8 条权威近期热闻。"""

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
        self.model = model or os.getenv("GEMINI_HOT_NEWS_MODEL") or os.getenv("GEMINI_SEARCH_MODEL") or "gemini-3.5-flash"

    def fetch(self, date_str: str) -> tuple[list[HotNewsItem], float]:
        if not self.api_key:
            raise RuntimeError("未配置 GEMINI_API_KEY，暂无法联网拉取今日热点")
        from google import genai
        from google.genai import types

        tracker = UsageTracker()
        prompt = (
            f"今天是 {date_str}（北京时间）。请通过 Google 实时联网检索最近 1～7 天内的真实权威热闻，"
            "筛选出最适合高端留学顾问账号做「热点借势 → 引流留学规划」的 **7 条**新闻，严格覆盖以下 3 个分类：\n"
            "1) finance_jobs（财经职场，2～3条）：人民币/美元/英镑/澳元汇率变动、国内就业与薪资、名企招聘或宏观消费经济；\n"
            "2) ai_tech（AI科技，2条）：AI大模型与科技大厂裁员/扩招、AI对传统岗位冲击、STEM/前沿科技行业新动态；\n"
            "3) study_policy（留学政策，2～3条）：英/美/港/新/澳等高校最新学费、招生名额、工签或签证新政。\n\n"
            "严格要求：\n"
            "- 必须是最近 1～7 天内有权威媒体或官方出处的真实新闻，严禁编造假新闻或拿去年的旧闻凑数；\n"
            "- summary 与 bridge_angle 一律用大白话写清核心数字和影响，严禁堆砌晦涩金融/政策术语；\n"
            "- suggested_topic 写成 15～26 字可直接用来生成留学口播稿的强反差选题；\n"
            "- target_countries 只能从 ['US','UK','HK','SG','AU','NZ','CA','MO','EU_CH_ASIA'] 选 1～2 个最相关的；\n"
            "- recommended_architecture 只能从 ['onion_four_layers','evolution_blocks','detective_flashback','ideal_model_plus_friction','multi_entity_comparison'] 选 1 个。\n\n"
            "仅输出一个合法 JSON 数组（不要输出任何额外解释文字），每项字段如下：\n"
            '[{"category":"finance_jobs","date":"YYYY-MM-DD","headline":"20字内精炼新闻标题","source":"来源媒体或官网名",'
            '"summary":"2句大白话新闻事实+关键数字","bridge_angle":"1句话说明怎么丝滑拐到留学选校/选专业/预算",'
            '"suggested_topic":"可直接写稿的留学借势选题","target_countries":["US"],"recommended_architecture":"onion_four_layers"}]'
        )
        with genai.Client(api_key=self.api_key, http_options=types.HttpOptions(timeout=45000)) as client:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                ),
            )
            tracker.record(self.model, getattr(response, "usage_metadata", None))
            text = (response.text or "").strip()
            raw_items = _extract_json_array(text)
            if not raw_items and text:
                # 兜底：若首轮返回非纯 JSON，用一次无搜索快速结构化整理
                fix_resp = client.models.generate_content(
                    model=self.model,
                    contents=(
                        "将以下实时新闻整理结果严格转为合法 JSON 数组（仅输出 JSON 数组，保留原事实和数字，不要编造）：\n"
                        + text[:8000]
                    ),
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
                tracker.record(self.model, getattr(fix_resp, "usage_metadata", None))
                raw_items = _extract_json_array(fix_resp.text or "")

        items = _normalize_news_items(raw_items, date_str)
        if not items:
            raise RuntimeError("实时热点拉取结果为空，请稍后重试")
        return items, round(tracker.summary().cost_cny, 4)


def format_hot_news_bridge_prompt(hot_news: HotNewsContext | None) -> str:
    """构建「3-1-6 热点借势 + 专业词通俗化」提示块；普通写稿返回空字符串。"""
    if hot_news is None:
        return ""
    lines = [
        "【今日热点借势模式（严格按 3-1-6 节奏把热门新闻丝滑引入留学口播）】",
        f"- 热点事件：{hot_news.headline}"
        + (f"（日期：{hot_news.date}）" if hot_news.date else "")
        + (f"（来源：{hot_news.source}）" if hot_news.source else ""),
    ]
    if hot_news.summary:
        lines.append(f"- 热点核心事实：{hot_news.summary}")
    if hot_news.bridge_angle:
        lines.append(f"- 推荐留学切入点：{hot_news.bridge_angle}")
    lines.extend([
        "执行铁律：",
        "1) 前 25%～30%（借势破圈）：开头前 3 句直接抛出这条热门新闻里最直观的数字或反差画面，拉住泛大众和观望期家长，严禁一开始就硬念专业术语；",
        "2) 中间 1 句自然转折（严禁硬广生拐）：用一句大白话点出这条新闻背后直接砸到留学家庭身上的真实影响，丝滑拐进留学选校、选专业或预算账；",
        "3) 后 60%（硬核留学拆解与收口）：严格结合上方官网核验事实与本地知识库讲透解法与避坑，结尾按一题一收尾紧扣本篇核心纠结点自然引导私信留资；",
        "4) 专业知识彻底通俗化：把新闻与政策里的所有金融、签证、留学术语和英文缩写都翻译成没出过国的爸妈一听就秒懂的大白话，必要保留名词当场用半句生活类比讲透。",
    ])
    return "\n".join(lines)


class HotNewsStore:
    """按北京时间每日缓存 1 份今日热点，支持并发防重拉与异常优雅降级。"""

    def __init__(
        self,
        cache_path: Path | None = None,
        fetcher: HotNewsFetcher | None = None,
    ) -> None:
        if cache_path is None:
            cache_path = Path(__file__).resolve().parents[1] / ".local_data" / "hot_news_cache.json"
        self.path = Path(cache_path)
        self._fetcher = fetcher
        self._io_lock = threading.RLock()
        self._refresh_lock = threading.Lock()

    def _get_fetcher(self) -> HotNewsFetcher:
        return self._fetcher if self._fetcher is not None else GeminiHotNewsFetcher()

    def _read_cache(self) -> HotNewsFeed | None:
        with self._io_lock:
            if not self.path.is_file():
                return None
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                return HotNewsFeed.model_validate(data)
            except Exception:
                return None

    def _write_cache(self, feed: HotNewsFeed) -> None:
        payload = feed.model_dump_json(indent=2)
        with self._io_lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{uuid4().hex[:8]}.tmp")
            tmp.write_text(payload, encoding="utf-8")
            last_err: Exception | None = None
            for attempt in range(5):
                try:
                    os.replace(tmp, self.path)
                    return
                except PermissionError as exc:
                    last_err = exc
                    time.sleep(0.05 * (attempt + 1))
            tmp.unlink(missing_ok=True)
            if last_err is not None:
                raise last_err

    def get_today_feed(self, *, auto_fetch: bool = True) -> HotNewsFeed:
        today = _today_beijing()
        cached = self._read_cache()
        if cached is not None and cached.date == today and cached.items:
            return cached.model_copy(update={"cached": True, "source_mode": "cache", "notice": ""})
        if not auto_fetch:
            if cached is not None and cached.items:
                return cached.model_copy(update={"cached": True, "source_mode": "cache"})
            return HotNewsFeed(date=today, items=[], cached=False, source_mode="empty")
        return self._fetch_and_cache(today, fallback=cached, force=False)

    def refresh_today_feed(self) -> HotNewsFeed:
        today = _today_beijing()
        cached = self._read_cache()
        return self._fetch_and_cache(today, fallback=cached, force=True)

    def _fetch_and_cache(
        self,
        today: str,
        *,
        fallback: HotNewsFeed | None,
        force: bool,
    ) -> HotNewsFeed:
        with self._refresh_lock:
            if not force:
                rechecked = self._read_cache()
                if rechecked is not None and rechecked.date == today and rechecked.items:
                    return rechecked.model_copy(update={"cached": True, "source_mode": "cache", "notice": ""})
            try:
                items, cost_cny = self._get_fetcher().fetch(today)
                feed = HotNewsFeed(
                    date=today,
                    updated_at=_now_iso(),
                    items=items,
                    cached=False,
                    cost_cny=cost_cny,
                    source_mode="live",
                    notice="",
                )
                self._write_cache(feed)
                return feed
            except Exception as exc:
                if fallback is not None and fallback.items:
                    return fallback.model_copy(update={
                        "cached": True,
                        "source_mode": "cache",
                        "notice": f"实时刷新暂不可用（{exc}），已保留最近缓存热点",
                    })
                return HotNewsFeed(
                    date=today,
                    updated_at=_now_iso(),
                    items=[],
                    cached=False,
                    source_mode="empty",
                    notice=str(exc),
                )
