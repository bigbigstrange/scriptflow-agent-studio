"""今日热点借势模块：融合 SocialDataX 全网社媒热榜（小红书/抖音/微博/今日头条/知乎/快手）与 Gemini 全领域联网新闻，按日共享缓存并生成 3-1-6 借势写稿提示。"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field

from app.pipeline.cost_tracker import UsageTracker

_LOG = logging.getLogger(__name__)
_BEIJING_TZ = timezone(timedelta(hours=8))

HotNewsCategory = str

HOT_NEWS_CATEGORY_LABELS: dict[str, str] = {
    "finance_jobs": "财经职场",
    "ai_tech": "AI科技",
    "study_policy": "留学政策",
    "social_hot": "社会热点",
    "consumer_life": "消费生活",
    "culture_edu": "文化教育",
    "global_news": "国际时事",
}

HotNewsPlatform = Literal[
    "xiaohongshu",
    "douyin",
    "weibo",
    "toutiao",
    "zhihu",
    "kuaishou",
    "web_news",
]

HOT_NEWS_PLATFORM_LABELS: dict[str, str] = {
    "xiaohongshu": "小红书",
    "douyin": "抖音",
    "weibo": "微博",
    "toutiao": "今日头条",
    "zhihu": "知乎",
    "kuaishou": "快手",
    "web_news": "全网新闻",
}

SOCIALDATAX_BASE_URL = "https://mcp.socialdatax.com"
SOCIALDATAX_HOT_ENDPOINTS: tuple[tuple[str, str, str], ...] = (
    ("xiaohongshu", "小红书", "/socialdatax/api/v1/xhs/hot/search/list"),
    ("douyin", "抖音", "/socialdatax/api/v1/douyin/hot/search/list"),
    ("weibo", "微博", "/socialdatax/api/v1/weibo/hot/search/list"),
    ("toutiao", "今日头条", "/socialdatax/api/v1/toutiao/hot/search/list"),
    ("zhihu", "知乎", "/socialdatax/api/v1/zhihu/hot/list"),
    ("kuaishou", "快手", "/socialdatax/api/v1/kuaishou/hot/search/list"),
)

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


def _format_hot_value(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    if isinstance(raw, (int, float)):
        num = float(raw)
        if num >= 100_000_000:
            return f"{num / 100_000_000:.1f}亿"
        if num >= 10_000:
            return f"{num / 10_000:.0f}万"
        return str(int(num))
    return str(raw).strip()[:24]


class HotNewsItem(BaseModel):
    id: str = Field(default_factory=lambda: f"news_{uuid4().hex[:8]}")
    platform: str = "web_news"
    platform_label: str = "全网新闻"
    category: str = "social_hot"
    category_label: str = "社会热点"
    date: str = Field(default_factory=_today_beijing)
    headline: str = Field(min_length=2, max_length=80)
    source: str = ""
    hot_value: str = ""
    summary: str = Field(min_length=4, max_length=360)
    bridge_angle: str = Field(min_length=4, max_length=180)
    suggested_topic: str = Field(min_length=4, max_length=80)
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
    platforms_fetched: list[str] = Field(default_factory=list)


class HotNewsContext(BaseModel):
    """写稿请求携带的已选中热点新闻上下文（可选）。"""
    news_id: str = ""
    platform: str = ""
    platform_label: str = ""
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


def _normalize_platform(raw_platform: Any, source: str = "") -> tuple[str, str]:
    p = str(raw_platform or "").strip().lower()
    alias = {
        "xhs": "xiaohongshu",
        "小红书": "xiaohongshu",
        "rednote": "xiaohongshu",
        "抖音": "douyin",
        "微博": "weibo",
        "今日头条": "toutiao",
        "头条": "toutiao",
        "知乎": "zhihu",
        "快手": "kuaishou",
        "权威媒体": "web_news",
        "全网新闻": "web_news",
        "google": "web_news",
    }
    p = alias.get(p, p)
    if p in HOT_NEWS_PLATFORM_LABELS:
        return p, HOT_NEWS_PLATFORM_LABELS[p]
    for label_key, label_zh in HOT_NEWS_PLATFORM_LABELS.items():
        if label_zh in source:
            return label_key, label_zh
    return "web_news", HOT_NEWS_PLATFORM_LABELS["web_news"]


def _normalize_news_items(
    raw_items: list[dict[str, Any]],
    date_str: str,
    *,
    max_items: int = 18,
) -> list[HotNewsItem]:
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

        source = str(row.get("source") or "").strip()[:40]
        platform, platform_label = _normalize_platform(row.get("platform"), source)
        if not source:
            source = platform_label

        raw_cat = str(row.get("category") or "social_hot").strip()
        raw_cat_label = str(row.get("category_label") or "").strip()
        if raw_cat in HOT_NEWS_CATEGORY_LABELS:
            category = raw_cat
            category_label = raw_cat_label or HOT_NEWS_CATEGORY_LABELS[raw_cat]
        else:
            category = re.sub(r"[^a-zA-Z0-9_]", "_", raw_cat)[:24] or "social_hot"
            category_label = raw_cat_label[:12] or HOT_NEWS_CATEGORY_LABELS.get(category, "全网热点")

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
        hot_value = _format_hot_value(row.get("hot_value"))
        try:
            items.append(HotNewsItem(
                id=f"news_{date_str.replace('-', '')}_{len(items) + 1:02d}",
                platform=platform,
                platform_label=platform_label,
                category=category,
                category_label=category_label,
                date=item_date,
                headline=headline[:80],
                source=source,
                hot_value=hot_value,
                summary=summary[:360],
                bridge_angle=bridge_angle[:180],
                suggested_topic=suggested_topic[:80],
                target_countries=countries[:3],
                recommended_architecture=arch,
            ))
        except Exception:
            continue
        if len(items) >= max_items:
            break
    return items


class SocialDataXHotListFetcher:
    """并发抓取 SocialDataX 多平台实时热榜（小红书/抖音/微博/今日头条/知乎/快手），单平台失败隔离。"""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = SOCIALDATAX_BASE_URL,
        timeout: float = 35.0,
        per_platform_limit: int = 12,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("SOCIALDATAX_API_KEY", "")).strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.per_platform_limit = per_platform_limit

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _fetch_one(self, platform: str, label: str, path: str) -> list[dict[str, Any]]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-API-Key": self.api_key,
            "X-Request-ID": str(uuid4()),
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}{path}", headers=headers, json={})
        if resp.status_code != 200:
            raise RuntimeError(f"{label} HTTP {resp.status_code}")
        data = resp.json()
        if isinstance(data.get("code"), int):
            raise RuntimeError(f"{label} 业务错误({data.get('code')}): {data.get('message')}")
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        raw_list = body.get("items") or body.get("hot_items") or body.get("list") or []
        results: list[dict[str, Any]] = []
        for idx, row in enumerate(raw_list[: self.per_platform_limit], start=1):
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or row.get("keyword") or "").strip()
            if not title:
                continue
            results.append({
                "platform": platform,
                "platform_label": label,
                "rank": row.get("rank") or idx,
                "title": title[:100],
                "hot_value": _format_hot_value(row.get("hot_value") or row.get("heat")),
                "summary": str(row.get("summary") or "").strip()[:180],
            })
        return results

    def fetch_raw(self) -> tuple[list[dict[str, Any]], list[str]]:
        if not self.configured:
            return [], []
        all_rows: list[dict[str, Any]] = []
        succeeded_platforms: list[str] = []
        # 严格控制并发 <= 3，避免触发 SocialDataX 5 req/s 限流
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {
                pool.submit(self._fetch_one, platform, label, path): (platform, label)
                for platform, label, path in SOCIALDATAX_HOT_ENDPOINTS
            }
            for future in as_completed(futures):
                platform, label = futures[future]
                try:
                    rows = future.result()
                    if rows:
                        all_rows.extend(rows)
                        succeeded_platforms.append(platform)
                except Exception as exc:
                    _LOG.warning("SocialDataX %s 热榜抓取失败（已容错跳过）: %s", label, exc)
        return all_rows, succeeded_platforms


class GeminiHotNewsFetcher:
    """复用 Gemini Grounded Search（Google 实时联网），抓取全领域权威热点新闻。"""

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
            "不再局限于单一行业，挑选 **8～10 条**全网高关注度热点新闻（涵盖社会民生、商业消费、AI科技、财经职场、国际时事、文化教育、留学政策等多元领域），"
            "并为每条设计最自然的「热点借势 → 留学/成长规划口播」切入角度。\n\n"
            "严格要求：\n"
            "- 必须是最近 1～7 天内有权威媒体或官方出处的真实新闻，严禁编造假新闻或拿去年的旧闻凑数；\n"
            "- summary 与 bridge_angle 一律用大白话写清核心数字和影响，严禁堆砌晦涩金融/政策术语；\n"
            "- suggested_topic 写成 15～26 字可直接用来生成口播稿的强反差选题；\n"
            "- platform 固定写 \"web_news\"；\n"
            "- category 可选 social_hot / finance_jobs / ai_tech / consumer_life / culture_edu / global_news / study_policy，category_label 写对应 4 字中文；\n"
            "- target_countries 只能从 ['US','UK','HK','SG','AU','NZ','CA','MO','EU_CH_ASIA'] 选 0～2 个最相关的；\n"
            "- recommended_architecture 只能从 ['onion_four_layers','evolution_blocks','detective_flashback','ideal_model_plus_friction','multi_entity_comparison'] 选 1 个。\n\n"
            "仅输出一个合法 JSON 数组（不要输出任何额外解释文字），每项字段如下：\n"
            '[{"platform":"web_news","category":"social_hot","category_label":"社会热点","date":"YYYY-MM-DD",'
            '"headline":"20字内精炼新闻标题","source":"来源媒体或官网名","hot_value":"",'
            '"summary":"2句大白话新闻事实+关键数字","bridge_angle":"1句话说明怎么丝滑切入留学选校/专业/视野/预算",'
            '"suggested_topic":"可直接写稿的借势选题","target_countries":["UK"],"recommended_architecture":"onion_four_layers"}]'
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

        items = _normalize_news_items(raw_items, date_str, max_items=10)
        if not items:
            raise RuntimeError("实时热点拉取结果为空，请稍后重试")
        return items, round(tracker.summary().cost_cny, 4)


class CompositeHotNewsFetcher:
    """全平台热点融合引擎：SocialDataX 6 大社媒热榜 + Gemini 全领域权威新闻 -> Flash 一次去噪编排。"""

    def __init__(
        self,
        *,
        social_fetcher: SocialDataXHotListFetcher | None = None,
        gemini_fetcher: GeminiHotNewsFetcher | None = None,
        gemini_api_key: str | None = None,
        gemini_model: str | None = None,
    ) -> None:
        self.social_fetcher = social_fetcher or SocialDataXHotListFetcher()
        self.gemini_fetcher = gemini_fetcher or GeminiHotNewsFetcher(api_key=gemini_api_key, model=gemini_model)
        self.api_key = gemini_api_key or self.gemini_fetcher.api_key
        self.model = gemini_model or self.gemini_fetcher.model

    def fetch(self, date_str: str) -> tuple[list[HotNewsItem], float]:
        if not self.social_fetcher.configured:
            return self.gemini_fetcher.fetch(date_str)

        social_rows: list[dict[str, Any]] = []
        web_items: list[HotNewsItem] = []
        total_cost = 0.0

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_social = pool.submit(self.social_fetcher.fetch_raw)
            f_web = pool.submit(self.gemini_fetcher.fetch, date_str)
            try:
                social_rows, _ = f_social.result()
            except Exception as exc:
                _LOG.warning("SocialDataX 汇总抓取失败，自动降级为纯 Gemini 热点: %s", exc)
            try:
                web_items, web_cost = f_web.result()
                total_cost += web_cost
            except Exception as exc:
                _LOG.warning("Gemini 权威新闻抓取失败，继续使用社媒热榜: %s", exc)

        if not social_rows:
            if web_items:
                return web_items, round(total_cost, 4)
            raise RuntimeError("全平台热点拉取均失败，请检查网络连接或 API Key 配置")

        curated_social, curate_cost = self._curate_social_rows(social_rows, date_str)
        total_cost += curate_cost

        # 融合社媒热榜精选（最多 12 条，覆盖各平台）+ Gemini 全网权威热闻（最多 4 条），跨平台按标题去重
        merged_dicts: list[dict[str, Any]] = [item.model_dump() for item in curated_social]
        merged_dicts.extend(item.model_dump() for item in web_items[:4])
        final_items = _normalize_news_items(merged_dicts, date_str, max_items=16)
        if not final_items:
            final_items = web_items
        return final_items, round(total_cost, 4)

    def _curate_social_rows(
        self,
        social_rows: list[dict[str, Any]],
        date_str: str,
    ) -> tuple[list[HotNewsItem], float]:
        if not self.api_key:
            # 无 Gemini Key 时直接用确定性兜底包装，保证纯 SocialDataX 也能展示
            fallback = [
                {
                    "platform": r["platform"],
                    "category": "social_hot",
                    "category_label": "全网热点",
                    "date": date_str,
                    "headline": r["title"],
                    "source": r["platform_label"],
                    "hot_value": r.get("hot_value", ""),
                    "summary": r.get("summary") or f"{r['platform_label']}今日热榜上榜话题：{r['title']}。",
                    "bridge_angle": f"借{r['platform_label']}当下高关注度话题破圈，自然引出成长与规划思考。",
                    "suggested_topic": f"都在热议「{r['title'][:16]}」，普通人该怎么看？",
                    "target_countries": [],
                    "recommended_architecture": "onion_four_layers",
                }
                for r in social_rows[:12]
            ]
            return _normalize_news_items(fallback, date_str, max_items=12), 0.0

        from google import genai
        from google.genai import types

        tracker = UsageTracker()
        compact_rows = json.dumps(social_rows, ensure_ascii=False)
        prompt = (
            f"今天是 {date_str}（北京时间）。以下是刚刚从 **小红书、抖音、微博、今日头条、知乎、快手** 实时拉取的原始热榜数据。\n"
            "请从中做专业选题筛选与大白话改写，产出 **12 条**高质量跨平台热点（**确保每个有数据的平台至少入选 2 条**）：\n\n"
            "筛选与编写纪律：\n"
            "1. **不限领域**：社会民生、职场就业、消费价格、AI科技、生活方式、文化教育、政策变动都可以选；\n"
            "2. **剔除噪音**：坚决过滤纯娱乐明星八卦、毫无讨论价值的打卡拍照水贴、敏感社会负面案件或低俗话题；\n"
            "3. **真实不编造**：严格基于原始热榜标题与摘要写 summary（2 句大白话），保留原始 platform 与 hot_value，不要凭空编造原文没有的数字；\n"
            "4. **自然借势切入（bridge_angle）**：写 1 句自然不生硬的切入角度，说明自媒体口播如何借这个全网热梗自然过渡到视野提升、求职竞争力、家庭教育或留学规划；\n"
            "5. **suggested_topic**：写成 15～26 字有网感、有反差的口播选题；\n"
            "6. **platform** 必须严格保留输入中的值（xiaohongshu / douyin / weibo / toutiao / zhihu / kuaishou）；\n"
            "7. **category** 可自由归类为 social_hot / finance_jobs / ai_tech / consumer_life / culture_edu / global_news / study_policy，category_label 写对应 4 字中文；\n"
            "8. **target_countries** 仅在确实强相关时从 ['US','UK','HK','SG','AU','NZ','CA','MO','EU_CH_ASIA'] 选 1～2 个，泛热点可留空 []；\n"
            "9. **recommended_architecture** 从 ['onion_four_layers','evolution_blocks','detective_flashback','ideal_model_plus_friction','multi_entity_comparison'] 选 1 个。\n\n"
            "仅输出合法 JSON 数组（不要输出任何解释文字），字段结构：\n"
            '[{"platform":"xiaohongshu","category":"consumer_life","category_label":"消费生活","date":"YYYY-MM-DD",'
            '"headline":"精炼热点标题","source":"小红书热榜","hot_value":"947万",'
            '"summary":"2句大白话事实摘要","bridge_angle":"1句话自然借势切入角",'
            '"suggested_topic":"可直接写稿的强反差口播选题","target_countries":[],"recommended_architecture":"onion_four_layers"}]\n\n'
            f"原始热榜数据：\n{compact_rows[:16000]}"
        )
        with genai.Client(api_key=self.api_key, http_options=types.HttpOptions(timeout=45000)) as client:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            tracker.record(self.model, getattr(response, "usage_metadata", None))
            raw_items = _extract_json_array(response.text or "")

        return _normalize_news_items(raw_items, date_str, max_items=12), round(tracker.summary().cost_cny, 4)


def format_hot_news_bridge_prompt(hot_news: HotNewsContext | None) -> str:
    """构建「3-1-6 热点借势 + 专业词通俗化」提示块；普通写稿返回空字符串。"""
    if hot_news is None:
        return ""
    platform_note = f"（平台：{hot_news.platform_label}）" if hot_news.platform_label else ""
    lines = [
        "【今日热点借势模式（严格按 3-1-6 节奏把热门新闻丝滑引入口播）】",
        f"- 热点事件：{hot_news.headline}"
        + platform_note
        + (f"（日期：{hot_news.date}）" if hot_news.date else "")
        + (f"（来源：{hot_news.source}）" if hot_news.source else ""),
    ]
    if hot_news.summary:
        lines.append(f"- 热点核心事实：{hot_news.summary}")
    if hot_news.bridge_angle:
        lines.append(f"- 推荐借势切入点：{hot_news.bridge_angle}")
    lines.extend([
        "执行铁律：",
        "1) 前 25%～30%（借势破圈）：开头前 3 句直接抛出这条热门新闻/热搜里最直观的数字或反差画面，拉住泛大众和观望期观众，严禁一开始就硬念专业术语；",
        "2) 中间 1 句自然转折（严禁硬广生拐）：用一句大白话点出这条热点背后直接砸到目标家庭/学生身上的真实影响，丝滑拐进选校、专业、求职或预算账；",
        "3) 后 60%（硬核拆解与收口）：严格结合上方官网核验事实与本地知识库讲透解法与避坑，结尾按一题一收尾紧扣本篇核心纠结点自然引导私信留资；",
        "4) 专业知识彻底通俗化：把新闻与政策里的所有金融、签证、留学术语和英文缩写都翻译成普通人一听就秒懂的大白话，必要保留名词当场用半句生活类比讲透。",
    ])
    return "\n".join(lines)


class HotNewsStore:
    """按北京时间每日缓存 1 份今日全平台热点，支持并发防重拉与异常优雅降级。"""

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
        return self._fetcher if self._fetcher is not None else CompositeHotNewsFetcher()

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
            platforms = list(dict.fromkeys(it.platform for it in cached.items))
            return cached.model_copy(update={
                "cached": True,
                "source_mode": "cache",
                "notice": "",
                "platforms_fetched": platforms,
            })
        if not auto_fetch:
            if cached is not None and cached.items:
                platforms = list(dict.fromkeys(it.platform for it in cached.items))
                return cached.model_copy(update={"cached": True, "source_mode": "cache", "platforms_fetched": platforms})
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
                    platforms = list(dict.fromkeys(it.platform for it in rechecked.items))
                    return rechecked.model_copy(update={
                        "cached": True,
                        "source_mode": "cache",
                        "notice": "",
                        "platforms_fetched": platforms,
                    })
            try:
                items, cost_cny = self._get_fetcher().fetch(today)
                platforms = list(dict.fromkeys(it.platform for it in items))
                feed = HotNewsFeed(
                    date=today,
                    updated_at=_now_iso(),
                    items=items,
                    cached=False,
                    cost_cny=cost_cny,
                    source_mode="live",
                    notice="",
                    platforms_fetched=platforms,
                )
                self._write_cache(feed)
                return feed
            except Exception as exc:
                if fallback is not None and fallback.items:
                    platforms = list(dict.fromkeys(it.platform for it in fallback.items))
                    return fallback.model_copy(update={
                        "cached": True,
                        "source_mode": "cache",
                        "notice": f"实时刷新暂不可用（{exc}），已保留最近缓存热点",
                        "platforms_fetched": platforms,
                    })
                return HotNewsFeed(
                    date=today,
                    updated_at=_now_iso(),
                    items=[],
                    cached=False,
                    source_mode="empty",
                    notice=str(exc),
                )
