"""KB-3：双路混合智能选材（BM25 + 本地免费语义向量）、按架构配额装配、写稿契约简报与双轨引用防错核查。"""

from __future__ import annotations

from collections import Counter
import math
import re
from typing import Any, Callable

import numpy as np

from app.enterprise_kb.models import ASSET_USAGE_RULES, AssetKind, KBCard
from app.enterprise_kb.pipeline import embed_texts_local
from app.enterprise_kb.store import EnterpriseKBStore
from app.kb_repository import _extract_search_tokens

_SECTORS = {
    "study_abroad": ("留学", "院校", "雅思", "选校", "硕士", "文书", "托福", "签证", "ucl", "申请季", "英国", "港新", "留位费"),
    "automotive": ("汽车", "试驾", "新能源车", "纯电", "增程", "混动", "购车", "电车", "车型", "续航", "特斯拉", "model 3"),
    "real_estate": ("家装", "装修", "房产", "柜体", "房贷", "全屋定制", "水电", "增项"),
    "business": ("企业咨询", "组织管理", "电商", "退换货", "店铺", "企业管理", "crm"),
    "health_beauty": ("医疗", "护肤", "健康", "美业", "诊疗"),
    "finance": ("财经", "财税", "理财", "投资"),
    "law": ("法律", "合规", "劳动法", "律师", "诉讼"),
    "career": ("职场", "猎头", "求职"),
}

_REGIONS = {
    "美国": ("美国", "美版", "美国市场", "美国版"),
    "中国": ("中国", "国行", "中国市场", "中国版", "中国大陆"),
    "英国": ("英国", "英版", "英国市场", "英格兰", "ucl", "牛津", "剑桥"),
    "欧洲": ("欧洲", "欧版", "欧陆"),
    "澳洲": ("澳洲", "澳大利亚"),
    "香港": ("香港", "港三", "港八"),
    "新加坡": ("新加坡", "港新", "新二"),
}

_GENERIC_WORDS = frozenset({
    "预算", "项目", "费用", "条件", "规划", "材料", "申请", "方法", "流程", "服务",
    "价格", "产品", "时间", "比较", "选择", "家长", "行业", "建议", "企业", "方案",
    "避坑", "攻略", "技巧", "问题", "成本", "报价", "怎么", "如何", "为什么",
})

_INTENT_BOOST = {
    "客户痛点": re.compile(r"为什么|痛点|误区|坑|避坑|困扰|担心|反常识|疑问|千万别", re.I),
    "专业经验": re.compile(r"怎么|如何|建议|准备|步骤|预算|清单|对比|方法|攻略|核对|算账", re.I),
    "真实案例": re.compile(r"案例|故事|复盘|经历|反转|客户|业主|学员|真实", re.I),
    "企业与产品": re.compile(r"服务|产品|全包|验收|方案|流程|透明|介绍|优势", re.I),
    "表达素材": re.compile(r"结构|开场|钩子|反转|叙事|节奏", re.I),
}


def _contains_term(text: str, term: str) -> bool:
    if term.isascii():
        return bool(re.search(r"\b" + re.escape(term) + r"\b", text, re.ASCII | re.I))
    return term in text


def _sector_of(industry_text: str) -> str:
    low = (industry_text or "").casefold()
    for code, words in _SECTORS.items():
        if low == code or any(w in low for w in words):
            return code
    return ""


def _industry_compatible(card_industry: str, topic_low: str, req_industry: str, ip_context: dict[str, Any] | None = None) -> bool:
    if not card_industry or card_industry in {"通用", "general", "全领域通用"}:
        return True
    card_sector = _sector_of(card_industry)
    if req_industry in {"", "general", "通用", "全领域通用"}:
        explicit_sectors = {code for code, words in _SECTORS.items() if any(w in topic_low for w in words)}
        return not card_sector or not explicit_sectors or card_sector in explicit_sectors or card_industry.casefold() in topic_low
    if req_industry == "custom":
        ctx = ip_context or {}
        combined = (str(ctx.get("industry_label", "")) + " " + str(ctx.get("business_scope", "")) + " " + topic_low).casefold()
        return not card_sector or card_industry.casefold() in combined or any(w in combined for w in _SECTORS[card_sector])
    req_sector = _sector_of(req_industry) or req_industry
    return not card_sector or card_sector == req_sector


def _market_year_compatible(card: KBCard, topic_low: str, countries: list[str]) -> bool:
    # 市场隔离：选题明确提到某地区/市场时，拒绝冲突市场的卡片
    topic_regions = {r for r, words in _REGIONS.items() if any(w in topic_low for w in words)}
    for c in countries:
        c_low = c.casefold()
        for r, words in _REGIONS.items():
            if any(w in c_low for w in words):
                topic_regions.add(r)

    card_market = (card.market or str(card.structured.get("region") or "")).casefold()
    if card_market and card_market not in {"通用", "全球", ""}:
        card_regions = {r for r, words in _REGIONS.items() if any(w in card_market for w in words)}
        if topic_regions and card_regions and topic_regions.isdisjoint(card_regions):
            return False
        # 特定市场的官方卡，选题未提及该市场也未命中该卡主体时，不硬套
        if card.kind == "官方与行业" and card_regions and not topic_regions:
            subjects = [str(s).casefold() for s in (card.structured.get("subjects") or [])]
            if not any(_contains_term(topic_low, s) for s in subjects if len(s) >= 2):
                return False

    # 年份隔离：选题和卡片都明确带年份时，年份不交集则排除
    asked_years = set(re.findall(r"20\d{2}", topic_low))
    edition = str(card.structured.get("edition") or card.section_path or "")
    card_years = set(re.findall(r"20\d{2}", edition))
    if asked_years and card_years and asked_years.isdisjoint(card_years):
        return False
    return True


def _arch_profile(architecture: str) -> tuple[str, int, dict[AssetKind, int]]:
    """按口播架构类型动态分配卡片总配额与各类上限。"""
    arch = (architecture or "").casefold()
    if any(k in arch for k in ("slap", "pain", "short", "避坑", "反常识", "毒舌", "犀利")):
        return (
            "反常识避坑（短平快）",
            3,
            {"客户痛点": 1, "官方与行业": 2, "专业经验": 2, "真实案例": 0, "企业与产品": 1, "表达素材": 0},
        )
    if any(k in arch for k in ("reversal", "story", "case", "反转", "案例", "bubugao")):
        return (
            "真实案例反转",
            4,
            {"真实案例": 1, "官方与行业": 2, "专业经验": 2, "客户痛点": 1, "企业与产品": 1, "表达素材": 0},
        )
    return (
        "深度算账 / 专业拆解",
        5,
        {"官方与行业": 3, "专业经验": 2, "企业与产品": 1, "客户痛点": 1, "真实案例": 1, "表达素材": 0},
    )


def select_cards(
    store: EnterpriseKBStore,
    *,
    topic: str,
    ip_id: str = "",
    industry: str = "general",
    architecture: str = "",
    intent: str = "",
    target_audience: str = "",
    countries: list[str] | None = None,
    schools: list[str] | None = None,
    ip_context: dict[str, Any] | None = None,
    commercial_mode: str = "balanced",  # pure_dry | balanced | conversion
    limit: int | None = None,
    embed_fn: Callable[[list[str]], dict[int, list[float]]] = embed_texts_local,
) -> dict[str, Any]:
    """
    四级智能选材漏斗：
    1. 权限与 active 状态硬过滤
    2. 行业、市场与年份硬过滤
    3. BM25 词法 + 本地语义向量 RRF 双路混合召回 + 最低相关性截断
    4. 按口播架构配额装配 + 生成结构化《写稿证据简报》
    """
    countries = countries or []
    schools = schools or []
    topic_clean = topic.strip()
    topic_low = topic_clean.casefold()
    arch_label, default_cap, quotas = _arch_profile(architecture)
    max_total = min(limit or default_cap, 8)
    if commercial_mode == "pure_dry":
        quotas["企业与产品"] = 0

    # Stage 1: 权限硬过滤（只取已启用且当前 IP 有权使用的卡片）
    active_cards = store.list_cards(status="active", limit=1500)
    permitted = [
        c for c in active_cards
        if c.company_wide or (ip_id and ip_id in c.allowed_ip_ids)
    ]

    # Stage 2: 行业、市场与年份硬过滤
    candidates = [
        c for c in permitted
        if _industry_compatible(c.industry, topic_low, industry, ip_context)
        and _market_year_compatible(c, topic_low, countries)
    ]
    if not candidates or not topic_clean:
        return {
            "architecture_profile": arch_label,
            "selected": [],
            "dropped_count": len(permitted),
            "briefing": "",
            "used_vector": False,
        }

    # Stage 3A: 词法打分（BM25 近似 + 专名加权）
    query_terms = [t for t in _extract_search_tokens([topic_clean, *schools, *countries, intent]) if len(t) >= 2]
    audience_terms = _extract_search_tokens([target_audience])[:12]
    purpose_text = f"{topic_clean} {intent} {architecture}"

    doc_tokens: dict[str, str] = {}
    df: Counter[str] = Counter()
    for c in candidates:
        indexed = " ".join([c.title, c.content, c.section_path, " ".join(c.tags)]).casefold()
        doc_tokens[c.card_id] = indexed
        for t in set(query_terms):
            if _contains_term(indexed, t):
                df[t] += 1

    n_docs = max(len(candidates), 1)
    lex_scores: dict[str, float] = {}
    for c in candidates:
        indexed = doc_tokens[c.card_id]
        hits = [t for t in query_terms if _contains_term(indexed, t)]
        # 通用 IP 防止只凭单个泛词把特定行业卡片拉进来
        if industry in {"", "general", "通用", "全领域通用"} and c.industry not in {"", "通用"}:
            if hits and all(h in _GENERIC_WORDS for h in hits):
                hits = []
        if not hits:
            lex_scores[c.card_id] = 0.0
            continue
        score = 0.0
        for t in hits:
            idf = math.log(1.0 + (n_docs + 0.5) / (df[t] + 0.5))
            weight = 2.0 if _contains_term(c.title.casefold() + " " + " ".join(c.tags).casefold(), t) else 1.0
            score += idf * min(len(t), 8) * weight
        score += 0.5 * sum(1 for a in audience_terms if _contains_term(indexed, a))
        if c.kind in _INTENT_BOOST and _INTENT_BOOST[c.kind].search(purpose_text):
            score += 2.5
        if c.kind == "官方与行业":
            score += 1.5
        lex_scores[c.card_id] = score

    # Stage 3B: 本机语义向量余弦相似度（qwen3-embedding:0.6b，0 API 费）
    vec_scores: dict[str, float] = {}
    used_vector = False
    stored_vecs = store.load_vectors([c.card_id for c in candidates])
    if stored_vecs:
        q_vecs = embed_fn([f"{topic_clean} {intent}".strip()])
        if 0 in q_vecs:
            q_arr = np.asarray(q_vecs[0], dtype=np.float32)
            q_norm = float(np.linalg.norm(q_arr))
            if q_norm > 0:
                q_arr = q_arr / q_norm
                used_vector = True
                for c in candidates:
                    v = stored_vecs.get(c.card_id)
                    if v is not None and v.shape == q_arr.shape:
                        vec_scores[c.card_id] = float(np.dot(q_arr, v))

    # RRF 双路融合 + 最低相关性门槛截断（宁缺毋滥）
    lex_rank = {cid: r for r, (cid, sc) in enumerate(sorted(lex_scores.items(), key=lambda x: -x[1]), 1) if sc > 0}
    vec_rank = {cid: r for r, (cid, sc) in enumerate(sorted(vec_scores.items(), key=lambda x: -x[1]), 1) if sc >= 0.42}

    fused: list[tuple[float, float, float, KBCard]] = []
    for c in candidates:
        lr = lex_rank.get(c.card_id)
        vr = vec_rank.get(c.card_id)
        ls = lex_scores.get(c.card_id, 0.0)
        vs = vec_scores.get(c.card_id, 0.0)
        if lr is None and vr is None:
            continue
        # 门槛：词法必须命中有效词（>= 1.2），或语义相似度高（>= 0.56）
        if ls < 1.2 and vs < 0.56:
            continue
        rrf = (1.0 / (25 + lr) if lr else 0.0) + (1.0 / (25 + vr) if vr else 0.0)
        if c.kind == "官方与行业":
            rrf *= 1.15
        fused.append((rrf, ls, vs, c))

    fused.sort(key=lambda item: (-item[0], -item[1], -item[2]))

    # Stage 4: 按架构配额装配
    selected: list[dict[str, Any]] = []
    kind_counts: Counter[str] = Counter()
    seen_contents: set[str] = set()
    for rrf, ls, vs, card in fused:
        if len(selected) >= max_total:
            break
        cap = quotas.get(card.kind, 1)
        if cap <= 0 or kind_counts[card.kind] >= cap:
            continue
        key_text = card.content[:80]
        if key_text in seen_contents:
            continue
        seen_contents.add(key_text)
        kind_counts[card.kind] += 1
        selected.append({
            "card": card,
            "score": round(rrf, 4),
            "lexical_score": round(ls, 2),
            "vector_score": round(vs, 3),
            "usage_rule": ASSET_USAGE_RULES.get(card.kind, ""),
        })

    briefing = build_writing_briefing([s["card"] for s in selected])
    return {
        "architecture_profile": arch_label,
        "selected": selected,
        "dropped_count": len(candidates) - len(selected),
        "briefing": briefing,
        "used_vector": used_vector,
    }


def build_writing_briefing(cards: list[KBCard]) -> str:
    """组装结构化《本次写稿证据与边界简报》，防书面腔、防越界推理、防人称串台。"""
    if not cards:
        return ""
    lines = ["【本次写稿企业与官方证据简报（严禁编造卡片以外的数据或突破边界）】"]
    for idx, c in enumerate(cards, 1):
        role_rule = ASSET_USAGE_RULES.get(c.kind, "")
        precond = str(c.structured.get("precondition") or c.structured.get("preconditions") or "").strip()
        certainty = str(c.structured.get("certainty") or "").strip()
        forbidden = str(c.structured.get("forbidden_extrapolation") or "").strip()
        block = [f"[证据{idx}] 类别：{c.kind}｜来源：{c.source_label}｜标题：{c.title}"]
        block.append(f"内容：{c.content}")
        if precond:
            block.append(f"必须保留的前提条件：{precond}")
        if certainty:
            block.append(f"结论强度限定：{certainty}（不得改成绝对断言）")
        if forbidden:
            block.append(f"严禁外推边界：{forbidden}")
        block.append(f"使用契约：{role_rule}")
        lines.append("\n".join(block))
    return "\n\n".join(lines)


# ---------- 双轨引用核查与推算/诊断防错 ----------

_NUM_NEG_RE = re.compile(
    r"\d+(?:[.,]\d+)*[%％]?|不得|禁止|没有|无需|取消|不是|不会|不能|未|无|下降|上涨|减少|增加|可能|通常|部分|一定|绝对|全部|肯定"
)
_ABSOLUTE_DIAG_RE = re.compile(
    r"(?:其实|根本|完全)?不是.{1,10}(?:坏了|故障|异常|的问题)|100%\s*(?:是|能|会)|绝对是|大部分.{1,6}都是用来"
)
_BAD_MATH_RE = re.compile(
    r"总支出.{0,12}(?:减去|扣除|减掉).{0,16}(?:才是|就是|等于).{0,10}(?:学费|余额)|"
    r"(?:营业额|总价|合同总金额).{0,10}(?:减去|扣除).{0,10}(?:广告费|材料款).{0,8}(?:就是|等于).{0,8}(?:利润|人工费)"
)


def _grade_sentence_against_card(card: KBCard, sentence: str) -> tuple[str, str]:
    """对单条成稿句与源知识卡片进行分级判定（exact / paraphrased / drift_warning）。"""
    src_text = card.raw_excerpt or card.content
    norm_sent = re.sub(r"\s+", "", sentence)
    norm_src = re.sub(r"\s+", "", src_text)

    if norm_sent and norm_sent in norm_src:
        return "exact", ""

    src_certainty = str(card.structured.get("certainty") or "")
    if (src_certainty == "可能" or "可能" in src_text) and re.search(r"一定|肯定|必然|绝对|就会", sentence) and "可能" not in sentence:
        return "drift_warning", "原依据为“可能”限定，成稿句强化成了确定性断言，建议补回限定词"

    src_nums = set(re.findall(r"\d+(?:[.,]\d+)*[%％]?", f"{card.content} {src_text}"))
    sent_nums = set(re.findall(r"\d+(?:[.,]\d+)*[%％]?", sentence))
    unbacked_nums = sent_nums - src_nums
    if card.kind == "官方与行业" and unbacked_nums:
        return "drift_warning", f"成稿句出现原依据未包含的数字（{', '.join(sorted(unbacked_nums)[:3])}），请复核口径"

    return "paraphrased", ""


def _cn_bigrams(text: str) -> set[str]:
    clean = re.sub(r"[^\u4e00-\u9fff]", "", text)
    return {clean[i:i + 2] for i in range(len(clean) - 1)} if len(clean) >= 2 else set()


def _auto_match_card_sentences(card: KBCard, draft_body: str, limit: int = 2) -> list[str]:
    """当大模型口语改写后未主动填 kb_citations 时，自动回溯匹配成稿中真正引用该卡片的句子。"""
    if card.kind == "表达素材":
        return []
    card_corpus = f"{card.title} {card.content} {' '.join(card.tags)}"
    card_tokens = {t for t in _extract_search_tokens(card_corpus) if len(t) >= 2 and t not in _GENERIC_WORDS}
    card_nums = {n for n in re.findall(r"\d{2,}(?:[.,]\d+)*[%％]?|\d+[%％]|2[4-9]fall", card_corpus, re.I)}
    card_bigrams = _cn_bigrams(card_corpus)
    if not card_tokens and not card_nums:
        return []

    scored: list[tuple[float, str]] = []
    for sent in [s.strip() for s in re.split(r"[。！？!?\n]+", draft_body) if len(s.strip()) >= 8]:
        sent_tokens = {t for t in _extract_search_tokens(sent) if len(t) >= 2 and t not in _GENERIC_WORDS}
        sent_nums = {n.lower() for n in re.findall(r"\d{2,}(?:[.,]\d+)*[%％]?|\d+[%％]|2[4-9]fall", sent, re.I)}
        token_hits = card_tokens & sent_tokens
        num_hits = {n.lower() for n in card_nums} & sent_nums
        bg_hits = card_bigrams & _cn_bigrams(sent)
        # 命中高区分度数字/年份+专业词，或命中 >=2 个非泛化专业词，或中文双字重叠率足够高
        score = len(num_hits) * 2.5 + len(token_hits) * 1.6 + (len(bg_hits) * 0.25 if len(bg_hits) >= 4 else 0.0)
        qualified = (
            (len(num_hits) >= 1 and (len(token_hits) >= 1 or len(bg_hits) >= 3))
            or len(token_hits) >= 2
            or (len(bg_hits) >= 5 and len(bg_hits) / max(1, len(_cn_bigrams(sent))) >= 0.30)
        )
        if qualified and score >= 3.0:
            scored.append((score, sent))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [s for _, s in scored[:limit]]


def verify_draft_citations(
    selected_cards: list[KBCard],
    draft_body: str,
    model_citations: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    双轨核查：
    - 轨 1：来源分级（exact 原文一致 / paraphrased 依据改写 / drift_warning 偏移提醒）——正常口语改写不再漏标！
      若模型未主动声明 kb_citations，自动回溯匹配成稿中真正吸收了企业知识卡片的句子。
    - 轨 2：关键主张防错轻检（专治 U04 算错账、E01/E06 越界诊断与可能性变必然）
    """
    card_by_idx = {i: c for i, c in enumerate(selected_cards, 1)}
    card_by_id = {c.card_id: c for c in selected_cards}
    citations_out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    cited_card_ids: set[str] = set()

    for cit in model_citations:
        sentence = str(cit.get("sentence") or "").strip()
        if len(sentence) < 4 or sentence not in draft_body:
            continue
        card = None
        if cit.get("card_id") in card_by_id:
            card = card_by_id[cit["card_id"]]
        elif isinstance(cit.get("source"), int) and cit["source"] in card_by_idx:
            card = card_by_idx[cit["source"]]
        if not card:
            continue

        dedup_key = (card.card_id, sentence)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        cited_card_ids.add(card.card_id)

        grade, note = _grade_sentence_against_card(card, sentence)
        citations_out.append({
            "card_id": card.card_id,
            "kind": card.kind,
            "title": card.source_label,
            "sentence": sentence,
            "grade": grade,  # exact | paraphrased | drift_warning
            "note": note,
            "url": str(card.structured.get("source_url") or ""),
        })

    # 自动回溯补标：对本次送入写稿但模型未显式填写 kb_citations 的卡片，做确定性句子匹配
    for card in selected_cards:
        if card.card_id in cited_card_ids:
            continue
        for sent in _auto_match_card_sentences(card, draft_body, limit=2):
            dedup_key = (card.card_id, sent)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            grade, note = _grade_sentence_against_card(card, sent)
            citations_out.append({
                "card_id": card.card_id,
                "kind": card.kind,
                "title": card.source_label,
                "sentence": sent,
                "grade": grade,
                "note": note,
                "url": str(card.structured.get("source_url") or ""),
            })

    # 轨 2：全局扫描关键推算与越界诊断风险句（不局限于模型主动声明的引用句）
    claim_warnings: list[dict[str, str]] = []
    for sent in [s.strip() for s in re.split(r"[。！？!?\n]", draft_body) if len(s.strip()) >= 6]:
        if _BAD_MATH_RE.search(sent):
            claim_warnings.append({
                "severity": "high",
                "type": "arithmetic_scope_error",
                "sentence": sent,
                "message": "疑似总额与分项余额计算口径混淆，请核对被减数与结果范围是否一致",
            })
        elif _ABSOLUTE_DIAG_RE.search(sent):
            claim_warnings.append({
                "severity": "medium",
                "type": "overclaim_diagnosis",
                "sentence": sent,
                "message": "疑似无依据的绝对化诊断或比例断言，建议改为有条件的现象解释",
            })

    return {
        "citations": citations_out,
        "claim_warnings": claim_warnings,
    }
