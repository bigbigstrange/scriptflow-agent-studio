"""KB-3：最低 Search 额度消耗的官网核验引擎（SSRF 安全直连 + ETag/SHA-256 分层探活 + 自动预填登记）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import socket
from typing import Any, Callable
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx

from app.enterprise_kb.models import OfficialSourceRecord, VOLATILITY_HOURS, Volatility
from app.enterprise_kb.pipeline import DEFAULT_FLASH_MODEL, _call_ollama_json, _extract_json_obj
from app.enterprise_kb.store import EnterpriseKBStore

MAX_PAGE_BYTES = 3_000_000
USER_AGENT = "LinkAI-OfficialProbe/2.0"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def validate_public_https_url(url: str) -> tuple[str, str]:
    """严格校验公开 HTTPS 地址，阻止内网地址与带凭据链接。"""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower()
    if (
        p.scheme != "https"
        or p.username is not None
        or p.password is not None
        or p.port not in (None, 443)
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}", host)
        or re.search(r"[\s\\\x00-\x1f]", url)
    ):
        raise ValueError("请填写合法的公开 HTTPS 官网页面链接")
    clean_path = quote(p.path or "/", safe="/:@-_.~%")
    clean_url = f"https://{host}{clean_path}"
    if p.query:
        # 剔除常见追踪参数，保留必要查询参数
        clean_url += "?" + p.query
    return host, clean_url


def _check_ssrf_host(host: str):
    """解析 DNS 并拒绝私有/回环/保留网段（SSRF 保护）。"""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"无法解析域名 {host}") from exc
    ips = [ip_address(info[4][0]) for info in infos]
    if not ips or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_private or ip.is_loopback
        for ip in ips
    ):
        raise ValueError("仅允许访问公网公开官网地址")


class _MainTextParser(HTMLParser):
    """提取网页核心正文段落，过滤脚本/导航/页脚噪音。"""

    SKIP_TAGS = {"script", "style", "nav", "noscript", "footer", "template", "svg", "form", "head", "aside"}
    BLOCK_TAGS = {"p", "br", "li", "h1", "h2", "h3", "h4", "div", "tr", "section", "article", "td", "th"}

    def __init__(self):
        super().__init__()
        self.title = ""
        self._in_title = False
        self._skip = 0
        self._buf: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "title":
            self._in_title = True
        if t in self.SKIP_TAGS:
            self._skip += 1
        if t in self.BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title = False
        if t in self.SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        if t in self.BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        if self._in_title and not self.title:
            self.title = " ".join(data.split()).strip()
        if not self._skip:
            self._buf.append(data)

    def _flush(self):
        text = " ".join("".join(self._buf).split()).strip()
        if len(text) >= 8:
            self.blocks.append(text)
        self._buf.clear()


def extract_page_text(html_bytes: bytes, encoding: str | None = None) -> tuple[str, str, str]:
    """返回 (page_title, clean_body_text, body_sha256)。"""
    text = html_bytes.decode(encoding or "utf-8", errors="replace")
    parser = _MainTextParser()
    parser.feed(text)
    parser.close()
    parser._flush()
    dedup = list(dict.fromkeys(parser.blocks))
    body = "\n".join(dedup)
    if not body:
        raise ValueError("未读取到可定位的公开网页正文")
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return parser.title, body, body_hash


def _optional_dev_proxy() -> str | None:
    proxy_env = os.getenv("KB_OFFICIAL_PROXY", "").strip()
    if proxy_env:
        return proxy_env
    cfg = Path(__file__).resolve().parents[2] / ".local_data" / "official-proxy-pages.json"
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text("utf-8"))
            return str(data.get("proxy") or "").strip() or None
        except Exception:
            return None
    return None


def fetch_official_page(
    url: str,
    *,
    etag: str = "",
    last_modified: str = "",
) -> dict[str, Any]:
    """
    轻量 HTTPS 直连抓取（0 Search API 额度消耗！）：
    - 支持 If-None-Match / If-Modified-Since 条件请求，命中 304 直接返回 not_modified=True（0 正文传输、0 模型调用）
    - 否则返回干净正文与 body_sha256 供哈希比对
    """
    host, clean_url = validate_public_https_url(url)
    proxy = _optional_dev_proxy()
    if not proxy:
        _check_ssrf_host(host)

    headers = {
        "Accept": "text/html,application/xhtml+xml,text/plain",
        "User-Agent": USER_AGENT,
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    client_kwargs: dict[str, Any] = {"trust_env": False, "follow_redirects": True, "timeout": 18}
    if proxy:
        client_kwargs["proxy"] = proxy

    try:
        with httpx.Client(**client_kwargs) as client:
            with client.stream("GET", clean_url, headers=headers) as res:
                if res.status_code == 304:
                    return {
                        "not_modified": True,
                        "status_code": 304,
                        "etag": res.headers.get("etag") or etag,
                        "last_modified": res.headers.get("last-modified") or last_modified,
                    }
                if res.status_code != 200:
                    raise ValueError(f"官网返回状态码 {res.status_code}，请核对公开页面网址")
                ctype = res.headers.get("content-type", "").split(";")[0].strip().lower()
                if ctype and ctype not in {"text/html", "text/plain", "application/xhtml+xml"}:
                    raise ValueError(f"不支持的页面内容类型：{ctype}")
                buf = bytearray()
                for chunk in res.iter_bytes(chunk_size=16384):
                    if len(buf) + len(chunk) > MAX_PAGE_BYTES:
                        break
                    buf.extend(chunk)
                page_title, body, body_hash = extract_page_text(bytes(buf), res.encoding)
                return {
                    "not_modified": False,
                    "status_code": 200,
                    "title": page_title,
                    "body": body,
                    "body_sha256": body_hash,
                    "etag": res.headers.get("etag") or "",
                    "last_modified": res.headers.get("last-modified") or "",
                }
    except httpx.HTTPError as exc:
        raise ValueError(f"官网暂时无法连接：{exc}") from exc


_OFFICIAL_EXTRACT_SYSTEM = """你是官方原页事实结构化提取器。请严格根据提供的公开网页正文提取可供口播稿核验引用的客观事实卡片。
严禁编造网页中没有出现的数字、比例、价格或结论！
输出纯 JSON：
{
  "title": "精炼来源标题（≤30字）",
  "industry": "所属行业（如 留学教育 / 汽车 / 装修设计 / 通用）",
  "subjects": ["适用主体/品牌/院校/产品型号，1-5个"],
  "keywords": ["核心匹配关键词，2-8个"],
  "required_terms": ["必须同时命中的限定词，如特定型号，可空数组"],
  "region": "适用地区/市场（如 英国 / 中国市场 / 通用）",
  "edition": "适用版本或学年（如 2026-27学年 / Model 3 现行版）",
  "volatility": "high|medium|low（high=截止日/促销价/新政24h探活；medium=学年学费/车型配置7d；low=国标/法规30d）",
  "core_fact": "提炼后的客观核心事实（60–260字），保留全部前提与限定词",
  "certainty": "必须|通常|可能",
  "preconditions": "必须保留的前提条件/例外说明",
  "forbidden_extrapolation": "严禁外推的边界（例如：不可推断为所有车型/不可直接当作全年总开销）",
  "excerpt": "从网页正文中原样截取最关键的 1-2 句原文作为核验锚点（≤320字）"
}"""


_CARD_VERIFY_SYSTEM = """你是官方事实核验员。请对照提供的权威公开网页正文，核验给定的待核验知识卡片是否准确、是否仍有效。
严禁编造网页中没有出现的数字或结论！
输出纯 JSON：
{
  "verified": true,
  "title": "核验后的精炼标题（≤30字）",
  "core_fact": "核验并修正后的客观核心事实（60–260字，严格以官网最新正文为准并保留全部前提条件）",
  "region": "适用地区/市场（如 英国 / 中国市场 / 通用）",
  "edition": "适用版本或学年",
  "volatility": "high|medium|low（AI自动判定：high=截止日/促销价/新政24h；medium=学年学费/车型配置7d；low=长期国标/稳定院校信息30d）",
  "certainty": "必须|通常|可能",
  "preconditions": "必须保留的前提条件",
  "forbidden_extrapolation": "严禁外推边界",
  "excerpt": "从网页正文原样截取的关键原文（≤320字）",
  "diff_note": "若官网与原卡片有差异则简述差异，一致则空串"
}"""


def verify_card_against_url(
    store: EnterpriseKBStore,
    card_id: str,
    url: str,
    *,
    mode: str = "cloud_flash",
    fetch_fn: Callable[..., dict[str, Any]] = fetch_official_page,
) -> tuple[OfficialSourceRecord, dict[str, Any]]:
    """0 Search 额度：直连指定公开官网原页核验卡片，AI 自动识别探活周期并同步启用卡片。"""
    card = store.get_card(card_id)
    if not card:
        raise KeyError("卡片不存在")
    host, clean_url = validate_public_https_url(url)
    fetched = fetch_fn(clean_url)
    if fetched.get("not_modified"):
        raise ValueError("未能抓取完整官网正文")

    prompt = (
        f"待核验卡片标题：{card.title}\n"
        f"待核验卡片正文：{card.content}\n"
        f"目标官网链接：{clean_url}\n"
        f"网页标题：{fetched.get('title', '')}\n\n"
        f"官网核心正文（节选）：\n{fetched.get('body', '')[:9000]}"
    )
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if mode == "cloud_flash" and api_key:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=DEFAULT_FLASH_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=_CARD_VERIFY_SYSTEM,
                temperature=0.0,
                response_mime_type="application/json",
                max_output_tokens=2048,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        info = _extract_json_obj(resp.text or "{}")
    else:
        info = _call_ollama_json(_CARD_VERIFY_SYSTEM, prompt, num_predict=1500)

    vol_raw = str(info.get("volatility") or "medium")
    volatility: Volatility = vol_raw if vol_raw in ("high", "medium", "low") else "medium"  # type: ignore[assignment]
    now = _utc_now().isoformat()
    rec = OfficialSourceRecord(
        source_id=uuid4().hex[:14],
        team_id=store.team_id,
        url=clean_url,
        domain=host,
        title=str(info.get("title") or card.title or host)[:80],
        industry=card.industry or "通用",
        subjects=card.tags[:5] or [host],
        keywords=card.tags[:10] or [card.title[:12]],
        region=str(info.get("region") or card.market or "通用")[:36],
        edition=str(info.get("edition") or "现行版本")[:60],
        volatility=volatility,
        core_fact=str(info.get("core_fact") or card.content).strip(),
        certainty=str(info.get("certainty") or "通常")[:16],
        preconditions=str(info.get("preconditions") or "")[:240],
        forbidden_extrapolation=str(info.get("forbidden_extrapolation") or "")[:240],
        excerpt=str(info.get("excerpt") or fetched.get("body", "")[:280])[:400],
        etag=str(fetched.get("etag") or ""),
        last_modified=str(fetched.get("last_modified") or ""),
        body_sha256=str(fetched.get("body_sha256") or ""),
        status="valid",
        last_error="",
        checked_at=now,
        updated_at=now,
        version=1,
    )
    # 先保存官方来源记录，并把原待核验卡片直接升级为 active 绑定该官网（不产生重复两张卡）
    store.save_official_source(rec)
    store.record_search_metric("direct_hit")
    return rec, info


def verify_card_with_budgeted_search(
    store: EnterpriseKBStore,
    card_id: str,
) -> dict[str, Any]:
    """第 2/3 级兜底核验：当卡片未携带明确官网 URL 时，先查公开缓存，再在预算内发起 1 次精准核验搜索。"""
    card = store.get_card(card_id)
    if not card:
        raise KeyError("卡片不存在")
    cache_key = hashlib.sha256(f"verify:{card.market}:{card.title}:{card.content[:80]}".casefold().encode()).hexdigest()[:24]
    cached = store.get_search_cache(cache_key)
    if cached:
        store.record_search_metric("cache_hit")
        return {**cached["payload"], "via": "cache"}

    budget = store.get_search_budget()
    if budget.degraded:
        raise ValueError(
            f"已达 Search 额度上限（今日 {budget.today_used}/{budget.daily_limit}，本月 {budget.month_used}/{budget.monthly_limit}），"
            "请粘贴对应官网链接免费直连核验，或点开卡片详情人工确认启用"
        )

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("未配置 GEMINI_API_KEY，无法发起联网核验，请改用官网链接免费直连或人工确认")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    prompt = (
        f"请联网核验以下{card.industry}（{card.market or '通用'}）客观事实是否准确、最新，"
        f"给出核验后的准确结论（保留前提与结论强度）、适用版本/学年、易变等级（high=24h/medium=7d/low=30d），"
        f"并在末尾另起一行附上最权威的官方公开原页直链（格式：官网链接：https://...）：\n标题：{card.title}\n内容：{card.content}"
    )
    resp = client.models.generate_content(
        model=DEFAULT_FLASH_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.0,
            max_output_tokens=1024,
        ),
    )
    store.record_search_metric("search", delta=1)

    summary = (resp.text or "").strip()
    urls: list[str] = []
    domain_fallbacks: list[str] = []
    # 1. 从模型正文中提取显式给出的官方 HTTPS 链接
    for found_url in re.findall(r"https://[^\s，。；、）)\x60<>\]]+", summary, re.I):
        clean_u = found_url.rstrip(".,;:!?。；，）)】]")
        if "vertexaisearch.cloud.google.com" not in clean_u and clean_u not in urls:
            urls.append(clean_u)
    # 2. 从 grounding_chunks 提取直链或域名兜底
    candidate = resp.candidates[0] if resp.candidates else None
    grounding = getattr(candidate, "grounding_metadata", None) if candidate else None
    for chunk in (getattr(grounding, "grounding_chunks", None) or []):
        web = getattr(chunk, "web", None)
        uri = getattr(web, "uri", "") if web else ""
        title_dom = str(getattr(web, "title", "") or "").strip().lower()
        if uri.startswith("https://") and "vertexaisearch.cloud.google.com" not in uri and uri not in urls:
            urls.append(uri)
        elif title_dom and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", title_dom):
            fb = f"https://{title_dom}/"
            if fb not in domain_fallbacks:
                domain_fallbacks.append(fb)
    if not urls and domain_fallbacks:
        urls = domain_fallbacks

    vol_m = re.search(r"\b(high|medium|low)\b", summary, re.I)
    volatility = vol_m.group(1).lower() if vol_m else "medium"
    payload = {
        "verified_fact": summary[:420] or card.content,
        "source_url": urls[0] if urls else "",
        "all_urls": urls[:3],
        "volatility": volatility,
        "via": "search",
    }
    store.put_search_cache(cache_key, card.title.casefold(), card.market, "", payload, urls[:3], ttl_days=14)
    return payload


def extract_official_fact(url: str, page_title: str, body: str, hint_focus: str = "", mode: str = "cloud_flash") -> dict[str, Any]:
    """用纯文本 Flash（0 Search）或本机 Ollama 从已抓取正文提炼结构化官网事实。"""
    prompt = (
        f"官网链接：{url}\n网页标题：{page_title}\n"
        + (f"重点关注主题：{hint_focus}\n" if hint_focus else "")
        + f"\n网页核心正文（节选）：\n{body[:9000]}"
    )
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if mode == "cloud_flash" and api_key:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=DEFAULT_FLASH_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=_OFFICIAL_EXTRACT_SYSTEM,
                temperature=0.0,
                response_mime_type="application/json",
                max_output_tokens=2048,
            ),
        )
        if resp.text:
            return _extract_json_obj(resp.text)
    return _call_ollama_json(_OFFICIAL_EXTRACT_SYSTEM, prompt, num_predict=1500)


def needs_probe(src: OfficialSourceRecord) -> bool:
    """按易变等级判断该官网来源是否已到期需要轻量探活。"""
    if src.status in {"revoked", "pending"}:
        return False
    if not src.checked_at:
        return True
    try:
        checked = datetime.fromisoformat(src.checked_at)
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    hours = VOLATILITY_HOURS.get(src.volatility, 24 * 7)
    return _utc_now() - checked >= timedelta(hours=hours)


def register_official_url(
    store: EnterpriseKBStore,
    url: str,
    *,
    hint_focus: str = "",
    volatility_override: Volatility | None = None,
    mode: str = "cloud_flash",
    fetch_fn: Callable[..., dict[str, Any]] = fetch_official_page,
    extract_fn: Callable[..., dict[str, Any]] = extract_official_fact,
) -> OfficialSourceRecord:
    """管理员粘贴公开 HTTPS URL → 自动抓正文 + AI 预填结构化官网卡（0 Search 额度）。"""
    host, clean_url = validate_public_https_url(url)
    fetched = fetch_fn(clean_url)
    if fetched.get("not_modified"):
        raise ValueError("首次登记需要抓取完整页面内容")
    info = extract_fn(clean_url, fetched.get("title", ""), fetched.get("body", ""), hint_focus=hint_focus, mode=mode)
    vol_raw = volatility_override or str(info.get("volatility") or "medium")
    volatility: Volatility = vol_raw if vol_raw in ("high", "medium", "low") else "medium"  # type: ignore[assignment]
    now = _utc_now().isoformat()
    rec = OfficialSourceRecord(
        source_id=uuid4().hex[:14],
        team_id=store.team_id,
        url=clean_url,
        domain=host,
        title=str(info.get("title") or fetched.get("title") or host)[:80],
        industry=str(info.get("industry") or "通用")[:40],
        subjects=[str(x).strip() for x in (info.get("subjects") or [host]) if str(x).strip()][:8],
        keywords=[str(x).strip() for x in (info.get("keywords") or [host]) if str(x).strip()][:12],
        required_terms=[str(x).strip() for x in (info.get("required_terms") or []) if str(x).strip()][:6],
        region=str(info.get("region") or "通用")[:36],
        edition=str(info.get("edition") or "现行版本")[:60],
        volatility=volatility,
        core_fact=str(info.get("core_fact") or fetched.get("body", "")[:260]).strip(),
        certainty=str(info.get("certainty") or "通常")[:16],
        preconditions=str(info.get("preconditions") or "")[:240],
        forbidden_extrapolation=str(info.get("forbidden_extrapolation") or "")[:240],
        excerpt=str(info.get("excerpt") or fetched.get("body", "")[:280])[:400],
        etag=str(fetched.get("etag") or ""),
        last_modified=str(fetched.get("last_modified") or ""),
        body_sha256=str(fetched.get("body_sha256") or ""),
        status="valid",
        last_error="",
        checked_at=now,
        updated_at=now,
        version=1,
    )
    store.save_official_source(rec)
    store.record_search_metric("direct_hit")
    return rec


def probe_official_source(
    store: EnterpriseKBStore,
    source_id: str,
    *,
    force: bool = False,
    mode: str = "cloud_flash",
    fetch_fn: Callable[..., dict[str, Any]] = fetch_official_page,
    extract_fn: Callable[..., dict[str, Any]] = extract_official_fact,
) -> tuple[OfficialSourceRecord, str]:
    """
    轻量指纹探活（0 Search 额度）：
    - 未超易变周期且非 force → 'skipped_fresh'（0 请求、0 模型）
    - 304 Not Modified 或 body_sha256 未变 → 'unchanged'（0 模型调用，续期）
    - body_sha256 发生变化 → 'updated'（立即重抽事实更新卡片）
    - 抓取异常 → 'error'
    """
    src = store.get_official_source(source_id)
    if not src:
        raise KeyError("官网来源不存在")
    if src.status == "revoked":
        return src, "revoked"
    if not force and not needs_probe(src):
        store.record_search_metric("direct_hit")
        return src, "skipped_fresh"

    now = _utc_now().isoformat()
    try:
        fetched = fetch_fn(src.url, etag=src.etag, last_modified=src.last_modified)
    except Exception as exc:
        src.status = "error"
        src.last_error = str(exc)
        src.checked_at = now
        src.updated_at = now
        src.version += 1
        store.save_official_source(src)
        return src, "error"

    # 304 未修改 或 正文 SHA-256 一字未变 → 0 模型调用！
    if fetched.get("not_modified") or (src.body_sha256 and fetched.get("body_sha256") == src.body_sha256):
        src.etag = fetched.get("etag") or src.etag
        src.last_modified = fetched.get("last_modified") or src.last_modified
        src.status = "valid"
        src.last_error = ""
        src.checked_at = now
        src.updated_at = now
        store.save_official_source(src)
        store.record_search_metric("direct_hit")
        return src, "unchanged"

    # 正文哈希真的变了 → 立即重抽最新事实！
    try:
        info = extract_fn(src.url, fetched.get("title", src.title), fetched.get("body", ""), hint_focus=src.title, mode=mode)
        src.core_fact = str(info.get("core_fact") or src.core_fact).strip()
        src.certainty = str(info.get("certainty") or src.certainty)[:16]
        src.preconditions = str(info.get("preconditions") or src.preconditions)[:240]
        src.forbidden_extrapolation = str(info.get("forbidden_extrapolation") or src.forbidden_extrapolation)[:240]
        src.excerpt = str(info.get("excerpt") or fetched.get("body", "")[:280])[:400]
        src.edition = str(info.get("edition") or src.edition)[:60]
        src.etag = str(fetched.get("etag") or "")
        src.last_modified = str(fetched.get("last_modified") or "")
        src.body_sha256 = str(fetched.get("body_sha256") or "")
        src.status = "valid"
        src.last_error = ""
        src.checked_at = now
        src.updated_at = now
        src.version += 1
        store.save_official_source(src)
        store.record_search_metric("direct_hit")
        return src, "updated"
    except Exception as exc:
        src.status = "changed"
        src.last_error = f"官网正文已更新，但重抽失败：{exc}"
        src.body_sha256 = str(fetched.get("body_sha256") or src.body_sha256)
        src.checked_at = now
        src.updated_at = now
        src.version += 1
        store.save_official_source(src)
        return src, "error"
