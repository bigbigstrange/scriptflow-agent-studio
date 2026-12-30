"""按国家、院校检索来源，将有出处的实时值交给知识库裁决。"""

import concurrent.futures
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlsplit

from app.assets_loader import KnowledgeBase, OfficialResearchTargets, ResolvedFactResult, load_knowledge_base
from app.kb_repository import LocalKBRepository
from app.pipeline.cost_tracker import UsageTracker
from app.pipeline.models import (
    LiveOfficialEvidence, LiveSearchCategory, LocalKBFactReference, MergedResearchBundle, TopicRequest,
)

_ADMISSIONS = "university_official_admissions"
_POLICY = "government_immigration_and_education_policy"
_NEWS = "study_abroad_breaking_news"
_IND_DATA = "industry_authoritative_data"
_IND_NEWS = "industry_breaking_news"
_COUNTRY_TERMS = {
    "UK": ("英国", "英本", "英硕"), "HK": ("香港", "港硕", "港大", "港三"),
    "SG": ("新加坡", "新二"), "AU": ("澳洲", "澳大利亚", "土澳"), "NZ": ("新西兰",),
    "US": ("美国", "美本", "美硕", "藤校"), "MO": ("澳门",), "CA": ("加拿大",),
    "EU_CH_ASIA": ("瑞士", "德国", "法国", "意大利", "荷兰", "日韩", "日本", "韩国", "马来西亚", "欧盟"),
}


class LiveSearchBackend(Protocol):
    def search(
        self, query: str, allowed_domains: list[str] | None = None,
        category: LiveSearchCategory = _POLICY, max_results: int = 5,
    ) -> list[LiveOfficialEvidence]: ...


class MockLiveSearchBackend:
    def __init__(
        self, evidences: list[LiveOfficialEvidence] | None = None,
        raise_error: Exception | None = None,
    ):
        self.evidences = list(evidences or [])
        self.raise_error = raise_error
        self.recorded_calls: list[dict[str, Any]] = []

    def search(
        self, query: str, allowed_domains: list[str] | None = None,
        category: LiveSearchCategory = _POLICY, max_results: int = 5,
    ) -> list[LiveOfficialEvidence]:
        self.recorded_calls.append(dict(query=query, allowed_domains=allowed_domains,
                                        category=category, max_results=max_results))
        if self.raise_error is not None:
            raise self.raise_error
        return [item for item in self.evidences if item.category == category][:max_results]


class GeminiGroundedSearchBackend:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 usage_tracker: UsageTracker | None = None):
        self.usage_tracker = usage_tracker
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.model = model or os.getenv("GEMINI_SEARCH_MODEL") or os.getenv("GEMINI_MODEL") or "gemini-3.5-flash"

    def search(
        self, query: str, allowed_domains: list[str] | None = None,
        category: LiveSearchCategory = _POLICY, max_results: int = 5,
    ) -> list[LiveOfficialEvidence]:
        if not self.api_key:
            raise RuntimeError("官网联网检索需要 GEMINI_API_KEY 或 GOOGLE_API_KEY")
        from google import genai
        from google.genai import types

        sites = " OR ".join(f"site:{domain}" for domain in allowed_domains or [])
        site_line = f"\n站点约束：{sites}" if sites else ""
        if category in (_IND_DATA, _IND_NEWS):
            example = '{"field":"price_or_policy","value":"具体官方数字或标准","summary":"权威来源给出的客观事实摘要"}'
        else:
            example = '{"field":"tuition","value":"HK$468,000","summary":"项目页面列出的学费为 HK$468,000"}'
        prompt = (
            f"检索 {category}，最多 {max_results} 条。{query}{site_line}\n"
            f"每行仅输出一条有权威来源支持的 JSON 事实，如 {example}。保留单位、适用范围及年份。"
        )
        with genai.Client(api_key=self.api_key, http_options=types.HttpOptions(timeout=25000)) as client:
            response = client.models.generate_content(
                model=self.model, contents=prompt, config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                ),
            )
        if self.usage_tracker is not None:
            self.usage_tracker.record(self.model, getattr(response, "usage_metadata", None))
        if not response.candidates:
            return []
        candidate = response.candidates[0]
        grounding = candidate.grounding_metadata
        if not grounding:
            return []
        # Grounding offsets are UTF-8 byte positions relative to each response part.
        parts = candidate.content.parts if candidate.content else []
        fragments: dict[int, list[str]] = {}
        facts: dict[int, dict[str, str]] = {}
        for support in grounding.grounding_supports or []:
            segment = support.segment
            if segment is None:
                continue
            part_index = segment.part_index or 0
            raw = (parts[part_index].text or "").encode() if part_index < len(parts or []) else b""
            start, end = segment.start_index or 0, segment.end_index
            cited = segment.text or raw[start:end].decode(errors="replace")
            for index in support.grounding_chunk_indices or []:
                fragments.setdefault(index, []).append(cited)
                # Accept a value only if it actually occurs in this cited segment.
                line_start = raw.rfind(b"\n", 0, start) + 1
                line_end = raw.find(b"\n", end) if end is not None else -1
                rows = raw[line_start:line_end if line_end >= 0 else None]
                for line in (rows or cited.encode()).splitlines():
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and isinstance(row.get("field"), str):
                        value = row.get("value")
                        if isinstance(value, str) and value and value in cited:
                            facts.setdefault(index, {})[row["field"]] = value
        timestamp = datetime.now(timezone.utc).isoformat()
        results = []
        for index, chunk in enumerate(grounding.grounding_chunks or []):
            web = chunk.web
            if not web or not web.uri:
                continue
            host = (urlsplit(web.uri).hostname or "").lower()
            domain = host
            if host == "vertexaisearch.cloud.google.com":
                domain = (web.domain or web.title or "").strip().lower()
            if allowed_domains is not None and not any(
                domain == d or domain.endswith("." + d) for d in allowed_domains
            ):
                continue
            results.append(LiveOfficialEvidence(
                title=web.title or domain, url=web.uri, domain=domain, category=category,
                snippet="\n".join(fragments.get(index, [])), retrieved_at=timestamp,
                extracted_facts=facts.get(index, {}),
            ))
        return results[:max_results]


def _first_match(text: str, names: tuple[str, ...]) -> int | None:
    positions = []
    for name in names:
        if name.isascii():
            match = re.search(r"\b" + re.escape(name) + r"\b", text, re.ASCII | re.IGNORECASE)
            if match:
                positions.append(match.start())
        elif name in text:
            positions.append(text.index(name))
    return min(positions, default=None)


def _magnet(topic: str, countries: list[str], schools: list[str]) -> str:
    if "ucl" in schools:
        return "MAGNET-03"
    if "HK" in countries and re.search("截止|ddl", topic, re.I):
        return "MAGNET-05"
    if re.search(r"QS\s*50\s*[-–—至]\s*100", topic, re.I):
        return "MAGNET-02"
    if re.search("留服|DIY|网站", topic, re.I):
        return "MAGNET-06"
    if "HK" in countries:
        return "MAGNET-04"
    return "MAGNET-01" if "UK" in countries else "MAGNET-06"


class LiveOfficialResearcher:
    def __init__(
        self, kb: KnowledgeBase | None = None, search_backend: LiveSearchBackend | None = None,
        local_kb_repo: LocalKBRepository | None = None,
    ):
        self.kb = kb if kb is not None else load_knowledge_base()
        self.search_backend = search_backend
        self.local_kb_repo = local_kb_repo

    def detect_countries_and_schools(self, request: TopicRequest) -> tuple[list[str], list[str]]:
        countries: dict[str, None] = {}
        schools: dict[str, None] = {}
        for text in [*request.target_countries, *request.target_schools, request.topic]:
            matches = []
            for country in self.kb.facts.countries:
                code = country.country_code
                names = (code, country.name_zh, country.name_en, *_COUNTRY_TERMS[code])
                pos = _first_match(text, names)
                if pos is not None:
                    matches.append((pos, code, ""))
                for school in country.universities:
                    names = (school.school_id, school.name_zh, school.name_en, *school.aliases)
                    pos = _first_match(text, names)
                    if pos is not None:
                        matches.append((pos, code, school.school_id))
            for _, code, school_id in sorted(matches, key=lambda match: match[0]):
                countries[code] = None
                if school_id:
                    schools[school_id] = None
        return list(countries), list(schools)

    def local_references(self, request, countries, schools):
        if request.industry != "study_abroad" and not getattr(self.local_kb_repo, "approved_only", False):
            return []
        local_kb_refs: list[LocalKBFactReference] = []
        if self.local_kb_repo is not None:
            country_terms = [*countries]
            for code in countries:
                country = self.kb.get_country(code)
                country_terms.append(country.name_zh)
            school_terms = [*schools]
            for sid in schools:
                _, school = self.kb.get_university(sid)
                school_terms.extend([school.name_zh, *school.aliases[:2]])
            kwargs = {"limit": 5}
            if getattr(self.local_kb_repo, "supports_request", False):
                kwargs["request"] = request
            local_kb_refs = [
                LocalKBFactReference.model_validate(item)
                for item in self.local_kb_repo.retrieve_fact_snippets(
                    request.topic, country_terms, school_terms, **kwargs,
                )
            ]
        return local_kb_refs

    def _run_budgeted_live_search(
        self,
        cache_key: str,
        topic_norm: str,
        region: str,
        year: str,
        searches: tuple,
        run_fn,
        notes: list[str],
    ) -> tuple[list[LiveOfficialEvidence], bool]:
        """四级省额度漏斗第 2/3 级：优先命中公开缓存（0 Search），其次检查团队 Search 预算，超额优雅降级。"""
        kb_ev = self.local_kb_repo
        has_budget_api = hasattr(kb_ev, "get_search_budget") and hasattr(kb_ev, "get_search_cache")
        if has_budget_api and isinstance(self.search_backend, GeminiGroundedSearchBackend):
            cached = kb_ev.get_search_cache(cache_key)
            if cached:
                kb_ev.record_search_metric("cache_hit")
                evidences = [LiveOfficialEvidence.model_validate(item) for item in cached["payload"].get("evidences", [])]
                notes.append("命中团队公开官方事实缓存（0 Search 额度消耗）。")
                return evidences, True
            budget = kb_ev.get_search_budget()
            if budget.degraded:
                notes.append(f"已达团队 Search 额度上限（今日 {budget.today_used}/{budget.daily_limit}，本月 {budget.month_used}/{budget.monthly_limit}），本次仅使用本地已核验知识库（0 联网搜索消耗）。")
                return [], True

        evidence: list[LiveOfficialEvidence] = []
        succeeded = True
        if isinstance(self.search_backend, GeminiGroundedSearchBackend):
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, max(1, len(searches)))) as pool:
                outcomes = list(pool.map(run_fn, searches))
        else:
            outcomes = list(map(run_fn, searches))
        for results, error in outcomes:
            evidence.extend(results)
            if error is not None:
                notes.append(error)
                succeeded = False

        if has_budget_api and isinstance(self.search_backend, GeminiGroundedSearchBackend):
            kb_ev.record_search_metric("search", delta=len(searches))
            if evidence:
                urls = list(dict.fromkeys(e.url for e in evidence if e.url))
                kb_ev.put_search_cache(
                    cache_key, topic_norm, region, year,
                    {"evidences": [e.model_dump(mode="json") for e in evidence]},
                    urls, ttl_days=14,
                )
        return evidence, succeeded

    def _research_universal_domain(
        self, request: TopicRequest, local_fact_overrides: dict[str, Any] | None = None,
    ) -> MergedResearchBundle:
        """非留学领域通用权威事实检索：严格跳过留学 9 国 61 校本地库，按当前 IP 行业检索权威公开信源。"""
        ip_ctx = request.ip_context or {}
        industry_label = str(ip_ctx.get("industry_label") or request.industry or "相关领域").strip()
        trusted_domains = [
            str(d).strip().lower() for d in (ip_ctx.get("trusted_domains") or []) if str(d).strip()
        ]
        targets = OfficialResearchTargets(
            country_codes=[],
            policy_domains=trusted_domains,
            university_domains={},
            admissions_urls={},
            live_search_categories=[_IND_DATA, _IND_NEWS],
            conflict_resolution_rule="official_live_overrides_local",
        )
        notes: list[str] = []
        evidence: list[LiveOfficialEvidence] = []
        succeeded = self.search_backend is not None

        if self.search_backend is not None:
            news_intent = (
                f"{request.hot_news_context.headline} 最新权威媒体报道与客观影响"
                if request.hot_news_context is not None
                else f"{request.topic} 最新权威评测、市场数据与消费者真实反馈"
            )
            searches = (
                (_IND_DATA, trusted_domains or None, f"{industry_label}领域权威数据、官方参数、政策标准与真实价格"),
                (_IND_NEWS, None, news_intent),
            )

            def search_one(search):
                category, domains, intent = search
                try:
                    results = self.search_backend.search(
                        f"{request.topic} {intent}",
                        allowed_domains=domains,
                        category=category,
                    )
                    return results, None
                except Exception as exc:
                    return [], f"{category}: {exc}"

            import hashlib
            years = re.findall(r"20\d{2}", request.topic)
            cache_key = hashlib.sha256(f"uni:{industry_label}:{request.topic.strip().casefold()}".encode()).hexdigest()[:24]
            evidence, succeeded = self._run_budgeted_live_search(
                cache_key, request.topic.strip().casefold(), industry_label, years[0] if years else "",
                searches, search_one, notes,
            )
        else:
            notes.append("当前未启用联网检索，将基于当前 IP 私有资料与常识谨慎成稿。")

        resolved: list[ResolvedFactResult] = []
        seen_fields: set[str] = set()
        for item in evidence:
            for key, value in item.extracted_facts.items():
                if key in seen_fields or not value:
                    continue
                seen_fields.add(key)
                resolved.append(self.kb.resolve_fact_with_official_live(
                    key, value, value, item.url, item.retrieved_at,
                ))
        for key, value in (local_fact_overrides or {}).items():
            if key not in seen_fields:
                seen_fields.add(key)
                resolved.append(self.kb.resolve_fact_with_official_live(
                    key, value, None, None, None,
                ))

        return MergedResearchBundle(
            topic=request.topic,
            country_codes=[],
            school_ids=[],
            official_targets=targets,
            live_evidences=evidence,
            resolved_facts=resolved,
            conflicts_found=[],
            matched_case_ids=[],
            matched_insight_ids=[],
            recommended_magnet_id=None,
            live_search_succeeded=succeeded,
            domain_mode=request.industry or "general",
            local_kb_references=self.local_references(request, [], []),
            research_notes=notes,
        )

    def research(
        self, request: TopicRequest, local_fact_overrides: dict[str, Any] | None = None,
    ) -> MergedResearchBundle:
        if (request.industry or "study_abroad") != "study_abroad":
            return self._research_universal_domain(request, local_fact_overrides)
        countries, schools = self.detect_countries_and_schools(request)
        targets = self.kb.get_official_research_targets(countries or None, schools or None)
        local = {}
        for country in self.kb.facts.countries:
            if country.country_code in countries:
                local.update({p.policy_id: p.summary for p in country.national_policies})
            for school in country.universities:
                if school.school_id in schools and school.annual_cost_cny != "详见官网或国家区间":
                    local[f"{school.school_id}_annual_cost"] = school.annual_cost_cny
        local.update(local_fact_overrides or {})
        notes = []
        evidence: list[LiveOfficialEvidence] = []
        succeeded = self.search_backend is not None
        if self.search_backend is not None:
            sites = list(dict.fromkeys(d for ds in targets.university_domains.values() for d in ds))
            context = " ".join([request.topic, *countries, *schools])
            fields = ", ".join(local)
            news_intent = (
                f"{request.hot_news_context.headline} 最新权威报道及对留学影响"
                if request.hot_news_context is not None
                else "最新留学政策与新闻"
            )
            searches = (
                (_ADMISSIONS, sites, "最新院校招生要求及费用"),
                (_POLICY, targets.policy_domains, "最新政府移民与教育政策"),
                (_NEWS, None, news_intent),
            )

            def search_one(search):
                category, domains, intent = search
                try:
                    results = self.search_backend.search(
                        f"{context} {intent}。适用时复用以下字段名：{fields}",
                        allowed_domains=domains, category=category,
                    )
                    return results, None
                except Exception as exc:
                    return [], f"{category}: {exc}"

            import hashlib
            years = re.findall(r"20\d{2}", request.topic)
            cache_key = hashlib.sha256(f"sa:{','.join(sorted(countries))}:{request.topic.strip().casefold()}".encode()).hexdigest()[:24]
            evidence, succeeded = self._run_budgeted_live_search(
                cache_key, request.topic.strip().casefold(), ",".join(countries), years[0] if years else "",
                searches, search_one, notes,
            )
        else:
            notes.append("未配置联网检索后端，本地事实待官网核验。")
        priority = {_POLICY: 0, _ADMISSIONS: 1, _NEWS: 2}
        live = {}
        for item in sorted(evidence, key=lambda ev: priority[ev.category]):
            for key, value in item.extracted_facts.items():
                live.setdefault(key, (value, item.url, item.retrieved_at))
        resolved = []
        for key in dict.fromkeys([*local, *live]):
            value, url, timestamp = live.get(key, (None, None, None))
            resolved.append(self.kb.resolve_fact_with_official_live(
                key, local.get(key, value), value, url, timestamp,
            ))
        local_kb_refs = self.local_references(request, countries, schools)
        return MergedResearchBundle(
            topic=request.topic, country_codes=countries, school_ids=schools,
            official_targets=targets, live_evidences=evidence, resolved_facts=resolved,
            conflicts_found=[f.conflict_record for f in resolved if f.conflict_detected and f.conflict_record],
            matched_case_ids=[c.case_id for c in self.kb.get_cases() if c.country_code in countries][:3],
            matched_insight_ids=[i.insight_id for i in self.kb.get_contrarian_insights()
                                 if any(c in countries for c in i.country_codes)][:5],
            recommended_magnet_id=_magnet(request.topic, countries, schools) if request.include_lead_magnet else None,
            live_search_succeeded=succeeded, local_kb_references=local_kb_refs, research_notes=notes,
        )
