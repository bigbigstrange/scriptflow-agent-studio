"""企业知识库 V2 团队服务门面（串联解析、异步整理队列、官网探活、双路选材与写稿 Evidence 适配）。"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from threading import RLock, Thread
from typing import Any

from app.enterprise_kb.models import (
    CardUpdateInput,
    KBCard,
    KBFileRecord,
    OfficialSourceRecord,
    PolicyConfig,
    PolicyUpdateInput,
    ProcessingMode,
    SearchBudgetConfig,
    Volatility,
)
from app.enterprise_kb.official import (
    probe_official_source,
    register_official_url,
    validate_public_https_url,
    verify_card_against_url,
    verify_card_with_budgeted_search,
)
from app.enterprise_kb.parser import ParseError, SUPPORTED_EXTENSIONS, parse_document
from app.enterprise_kb.pipeline import EMBED_MODEL, embed_texts_local, run_document_pipeline
from app.enterprise_kb.retrieval import build_writing_briefing, select_cards, verify_draft_citations
from app.enterprise_kb.store import EnterpriseKBStore
from app.kb_repository import LocalKBRepository, file_revision


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EnterpriseKBEvidence:
    """与现有写稿管线（researcher.py / server.py）兼容的只读 Evidence 适配器（兼容旧审批并优先启用 V2 卡片）。"""

    approved_only = True
    supports_request = True

    def __init__(self, service: EnterpriseKBService, ip_id: str, legacy_evidence: Any = None):
        self.service = service
        self.ip_id = ip_id
        self.legacy = legacy_evidence
        self._last_selected: list[KBCard] = []
        active = service.store.list_cards(status="active", limit=1500)
        self._v2_permitted = [c for c in active if c.company_wide or (ip_id and ip_id in c.allowed_ip_ids)]
        self._v2_hashes = {c.card_id: hashlib.sha256(f"{c.card_id}/{c.version}".encode()).hexdigest() for c in self._v2_permitted}
        self.files = dict(legacy_evidence.files if legacy_evidence is not None else {}, **self._v2_hashes)
        self.items = list(legacy_evidence.items if legacy_evidence is not None else [])
        self._legacy_version = legacy_evidence.version if legacy_evidence is not None else "empty"
        self.version = self._legacy_version if not self._v2_permitted else (
            self._legacy_version + "|v2:" + hashlib.sha256(str(sorted(self._v2_hashes.items())).encode()).hexdigest()[:16]
        )

    def permits(self, version: str) -> bool:
        leg_ver, _, v2_part = version.partition("|v2:")
        if self.legacy is not None and not self.legacy.permits(leg_ver):
            return False
        if not v2_part:
            return True
        if v2_part.startswith("cards:"):
            needed = set(x for x in v2_part[6:].split(",") if x)
            return needed.issubset(set(self._v2_hashes.values()))
        cur_v2 = hashlib.sha256(str(sorted(self._v2_hashes.items())).encode()).hexdigest()[:16]
        return v2_part == cur_v2

    def version_for(self, ids) -> str:
        leg = self.legacy.version_for(ids) if self.legacy is not None else "empty"
        v2_ids = sorted(self._v2_hashes[i] for i in set(ids) if i in self._v2_hashes)
        return f"{leg}|v2:cards:{','.join(v2_ids)}" if v2_ids else leg

    def restrict(self, version: str) -> EnterpriseKBEvidence:
        leg_ver, _, _ = version.partition("|v2:")
        restricted_legacy = self.legacy.restrict(leg_ver) if self.legacy is not None else None
        return EnterpriseKBEvidence(self.service, self.ip_id, legacy_evidence=restricted_legacy)

    def saved_version(self, version: str, links) -> str:
        leg_ver, _, _ = version.partition("|v2:")
        leg = self.legacy.saved_version(leg_ver, links) if self.legacy is not None else "empty"
        names = {link.title for link in links}
        v2_ids = sorted(self._v2_hashes[c.card_id] for c in self._v2_permitted if c.source_label in names)
        return f"{leg}|v2:cards:{','.join(v2_ids)}" if v2_ids else leg

    def get_search_budget(self) -> SearchBudgetConfig:
        return self.service.store.get_search_budget()

    def get_search_cache(self, cache_key: str) -> dict[str, Any] | None:
        return self.service.store.get_search_cache(cache_key)

    def put_search_cache(self, cache_key: str, topic_norm: str, region: str, year: str, payload: dict[str, Any], source_urls: list[str], ttl_days: int = 14):
        self.service.store.put_search_cache(cache_key, topic_norm, region, year, payload, source_urls, ttl_days=ttl_days)

    def record_search_metric(self, kind: str, delta: int = 1):
        self.service.store.record_search_metric(kind, delta=delta)

    def retrieve_fact_snippets(
        self,
        topic: str,
        countries: list[str],
        schools: list[str],
        limit: int = 5,
        *,
        browsing: bool = False,
        request: Any = None,
    ) -> list[dict[str, Any]]:
        if browsing:
            return []
        industry = getattr(request, "industry", "general") if request else "general"
        arch = getattr(request, "preferred_architecture", "") if request else ""
        audience = getattr(request, "target_audience", "") if request else ""
        ip_ctx = getattr(request, "ip_context", None) if request else None

        # 写稿前对命中的高易变到期官网自动做一次轻量探活（0 Search，未变 0 模型）
        self.service.auto_probe_due_officials(topic)

        res = select_cards(
            self.service.store,
            topic=topic,
            ip_id=self.ip_id,
            industry=industry,
            architecture=arch,
            target_audience=audience,
            countries=countries,
            schools=schools,
            ip_context=ip_ctx,
            limit=limit,
        )
        selected_cards = [item["card"] for item in res["selected"]]
        self._last_selected = selected_cards

        out: list[dict[str, Any]] = []
        for item in res["selected"]:
            c: KBCard = item["card"]
            is_official = c.kind == "官方与行业"
            precond = str(c.structured.get("precondition") or c.structured.get("preconditions") or "").strip()
            certainty = str(c.structured.get("certainty") or "").strip()
            forbidden = str(c.structured.get("forbidden_extrapolation") or "").strip()
            rule_parts = [item["usage_rule"]]
            if precond:
                rule_parts.append(f"必须保留前提：{precond}")
            if certainty:
                rule_parts.append(f"结论强度：{certainty}")
            if forbidden:
                rule_parts.append(f"严禁外推：{forbidden}")
            out.append({
                "category_id": "official" if is_official else "enterprise_v2",
                "category_name": "已核验官网" if is_official else f"企业知识 · {c.kind}",
                "name": c.source_label,
                "relative_path": c.card_id,
                "snippet": c.content,
                "fact_only_isolation": is_official or c.kind == "表达素材",
                "rule_note": " ".join(rule_parts),
            })

        # 若 V2 库为空且存在旧版手工审批条目，做平滑兼容
        if not out and self.legacy is not None:
            return self.legacy.retrieve_fact_snippets(topic, countries, schools, limit=limit, browsing=browsing)
        return out

    def retrieve_fact_references(self, *args, **kwargs):
        return [{k: v for k, v in item.items() if k != "snippet"} for item in self.retrieve_fact_snippets(*args, **kwargs)]

    def _evaluate_citations(self, research, draft) -> dict[str, Any]:
        refs = getattr(research, "local_kb_references", []) or []
        cards_by_id = {c.card_id: c for c in self._last_selected}
        ordered_cards: list[KBCard] = []
        for ref in refs:
            card = cards_by_id.get(ref.relative_path) or self.service.store.get_card(ref.relative_path)
            if card:
                ordered_cards.append(card)
        if not ordered_cards:
            return {"cards": [], "citations": [], "claim_warnings": []}
        raw_cits = [
            {"source": c.source, "excerpt": c.excerpt, "sentence": c.sentence}
            for c in (getattr(draft, "kb_citations", []) or [])
        ]
        checked = verify_draft_citations(ordered_cards, getattr(draft, "body", ""), raw_cits)
        return {"cards": ordered_cards, **checked}

    def cited_sources(self, research, draft) -> list[dict[str, Any]]:
        res = self._evaluate_citations(research, draft)
        if not res["cards"] and self.legacy is not None:
            return self.legacy.cited_sources(research, draft)
        return [
            {
                "title": item["title"],
                "sentence": item["sentence"],
                "kind": item["kind"],
                "grade": item["grade"],
                "note": item["note"],
                "url": item["url"],
            }
            for item in res["citations"]
        ]

    def claim_warnings(self, research, draft) -> list[dict[str, Any]]:
        res = self._evaluate_citations(research, draft)
        return list(res.get("claim_warnings") or [])


class EnterpriseKBService:
    """团队级企业知识库 V2 门面。"""

    def __init__(self, team_dir: Path, team_id: str, repo: LocalKBRepository):
        self.team_id = team_id
        self.repo = repo
        self.store = EnterpriseKBStore(team_dir / "kb.sqlite3", team_id=team_id)
        self._lock = RLock()
        self._queue: list[tuple[str, str, ProcessingMode | None]] = []
        self._worker_running = False

    # ---------- 文件解析与入库 ----------

    def sync_file_inventory(self) -> list[KBFileRecord]:
        """扫描团队原文件目录，将新文件/变更版本同步到 kb_files 台账。"""
        overview = self.repo.list_overview()
        existing = {f.file_id: f for f in self.store.list_files()}
        for cat in overview.categories:
            for item in cat.files:
                path = self.repo.resolve_file(item.file_id)
                rev = file_revision(path)
                prev = existing.get(item.file_id)
                if prev and prev.revision == rev:
                    continue
                self.store.upsert_file(
                    KBFileRecord(
                        file_id=item.file_id,
                        team_id=self.team_id,
                        category_id=item.category_id,
                        name=item.name,
                        relative_path=item.relative_path,
                        extension=item.extension,
                        revision=rev,
                        size_bytes=item.size_bytes,
                        status="unprocessed",
                        updated_at=_utc_now(),
                    )
                )
        return self.store.list_files()

    def process_file_sync(
        self,
        file_id: str,
        *,
        hint_kind: str = "",
        processing_mode: ProcessingMode | None = None,
        account_id: str = "system",
        classify_fn=None,
        case_anonymize_fn=None,
        embed_fn=embed_texts_local,
    ) -> dict[str, Any]:
        """同步执行单文件解析 → 前置硬安检 → 6类提卡 → 仅案例深度匿名化 → 本地向量建索引。"""
        path = self.repo.resolve_file(file_id)
        rev = file_revision(path)
        category_id = file_id.split("/", 1)[0]
        relative = file_id.split("/", 1)[1] if "/" in file_id else path.name
        policy = self.store.get_policy()
        mode = processing_mode or policy.processing_mode

        self.store.upsert_file(
            KBFileRecord(
                file_id=file_id,
                team_id=self.team_id,
                category_id=category_id,
                name=path.name,
                relative_path=relative,
                extension=path.suffix.lower(),
                revision=rev,
                size_bytes=path.stat().st_size,
                status="processing",
                processing_mode=mode,
                hint_kind=hint_kind,
                updated_at=_utc_now(),
            )
        )
        try:
            parsed = parse_document(path)
            industry, cards = run_document_pipeline(
                team_id=self.team_id,
                file_id=file_id,
                file_revision=rev,
                filename=path.name,
                category_id=category_id,
                blocks=parsed.blocks,
                policy=policy,
                hint_kind=hint_kind,
                processing_mode=mode,
                classify_fn=classify_fn,
                case_anonymize_fn=case_anonymize_fn,
            )
            self.store.replace_file_cards(file_id, cards)

            # 仅为 active 卡片生成本机免费语义向量
            active_cards = [c for c in cards if c.status == "active"]
            if active_cards:
                texts = [f"{c.title}\n{c.content}\n{' '.join(c.tags)}" for c in active_cards]
                vecs = embed_fn(texts)
                mapped = {active_cards[i].card_id: v for i, v in vecs.items()}
                self.store.save_vectors(mapped, model=EMBED_MODEL)

            self.store.upsert_file(
                KBFileRecord(
                    file_id=file_id,
                    team_id=self.team_id,
                    category_id=category_id,
                    name=path.name,
                    relative_path=relative,
                    extension=path.suffix.lower(),
                    revision=rev,
                    size_bytes=path.stat().st_size,
                    status="ready",
                    processing_mode=mode,
                    industry=industry,
                    block_count=len(parsed.blocks),
                    hint_kind=hint_kind,
                    updated_at=_utc_now(),
                ),
                candidate_urls=[u.model_dump() for u in parsed.candidate_urls],
            )
            self.store.record_audit(account_id, "file.process", file_id, {
                "mode": mode, "blocks": len(parsed.blocks), "cards": len(cards), "active": len(active_cards),
            })
            return {
                "file": self.store.get_file(file_id).model_dump(),
                "blocks": len(parsed.blocks),
                "cards": [c.model_dump() for c in cards],
                "candidate_urls": [u.model_dump() for u in parsed.candidate_urls],
            }
        except Exception as exc:
            self.store.upsert_file(
                KBFileRecord(
                    file_id=file_id,
                    team_id=self.team_id,
                    category_id=category_id,
                    name=path.name,
                    relative_path=relative,
                    extension=path.suffix.lower(),
                    revision=rev,
                    size_bytes=path.stat().st_size if path.exists() else 0,
                    status="failed",
                    processing_mode=mode,
                    error=str(exc),
                    hint_kind=hint_kind,
                    updated_at=_utc_now(),
                )
            )
            raise

    def enqueue_files(
        self,
        file_ids: list[str],
        *,
        hint_kind: str = "",
        processing_mode: ProcessingMode | None = None,
        account_id: str = "admin",
    ) -> int:
        """后台单队列异步整理文件（支持一次最多 50 份，避免挤爆本地显卡或触发并发限流）。"""
        if not 1 <= len(file_ids) <= 50:
            raise ValueError("单次最多批量整理 1 至 50 份文件")
        policy = self.store.get_policy()
        mode = processing_mode or policy.processing_mode
        added = 0
        with self._lock:
            for fid in file_ids:
                path = self.repo.resolve_file(fid)
                if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    raise ParseError(f"文件 {path.name} 格式（{path.suffix}）暂不支持自动解析")
                rev = file_revision(path)
                cat_id = fid.split("/", 1)[0]
                rel = fid.split("/", 1)[1] if "/" in fid else path.name
                self.store.upsert_file(
                    KBFileRecord(
                        file_id=fid,
                        team_id=self.team_id,
                        category_id=cat_id,
                        name=path.name,
                        relative_path=rel,
                        extension=path.suffix.lower(),
                        revision=rev,
                        size_bytes=path.stat().st_size,
                        status="processing",
                        processing_mode=mode,
                        hint_kind=hint_kind,
                        updated_at=_utc_now(),
                    )
                )
                self._queue.append((fid, hint_kind, mode))
                added += 1
            if added and not self._worker_running:
                self._worker_running = True
                Thread(target=self._drain_queue, args=(account_id,), daemon=True).start()
        return added

    def _drain_queue(self, account_id: str):
        while True:
            with self._lock:
                if not self._queue:
                    self._worker_running = False
                    return
                fid, hint, mode = self._queue.pop(0)
            try:
                self.process_file_sync(fid, hint_kind=hint, processing_mode=mode, account_id=account_id)
            except Exception:
                pass

    # ---------- 官网探活 & 预算控制 ----------

    def auto_probe_due_officials(self, topic: str):
        """写稿前对与当前选题相关且超探活周期的官网源做免费轻量指纹探活（0 Search）。"""
        policy = self.store.get_policy()
        low = topic.casefold()
        for src in self.store.list_official_sources():
            if src.status != "valid":
                continue
            if any(k.casefold() in low for k in (*src.subjects, *src.keywords)):
                try:
                    probe_official_source(self.store, src.source_id, force=False, mode=policy.processing_mode)
                except Exception:
                    continue

    def _match_candidate_url_for_card(self, card: KBCard) -> str:
        """优先从卡片自身、原文摘录或同文件自动发现的候选官网链接中匹配直连 URL（0 Search 额度）。"""
        import re
        url_re = re.compile(r"https://[^\s，。；、）)\x60<>\]]+", re.I)
        for text in (str(card.structured.get("source_url") or ""), card.raw_excerpt, card.content):
            m = url_re.search(text or "")
            if m:
                return m.group(0).rstrip(".,;:!?。；，）)】]")
        # 匹配同文件下相同章节路径或域名命中的候选链接（如布里斯托大学 -> bristol.ac.uk）
        cands = [u for u in self.store.list_candidate_urls() if u.get("file_id") == card.file_id]
        card_text = f"{card.title} {card.content} {card.section_path} {' '.join(card.tags)}".casefold()
        for u in cands:
            sec = str(u.get("section_path") or "").casefold()
            dom = str(u.get("domain") or "").casefold()
            dom_root = dom.removeprefix("www.").split(".")[0]
            if (sec and sec == card.section_path.casefold()) or (len(dom_root) >= 3 and dom_root in card_text):
                return str(u["url"])
        return ""

    def verify_card_one_click(self, card_id: str, *, custom_url: str = "", account_id: str = "admin") -> dict[str, Any]:
        """待核验卡片「一键核验」：优先免费直连官网（0 Search），无直连网址时走缓存→受控单次搜索兜底。"""
        card = self.store.get_card(card_id)
        if not card:
            raise KeyError("卡片不存在")
        policy = self.store.get_policy()
        target_url = custom_url.strip() or self._match_candidate_url_for_card(card)

        if target_url:
            rec, info = verify_card_against_url(self.store, card_id, target_url, mode=policy.processing_mode)
            # 更新原卡片为已启用并绑定官网，删除 save_official_source 产生的重复 off-* 副卡
            with self.store.lock, self.store._connect() as conn:
                conn.execute("DELETE FROM kb_cards WHERE card_id = ? AND team_id = ?", (f"off-{rec.source_id}", self.team_id))
            card.status = "active"
            card.content = rec.core_fact
            card.official_source_id = rec.source_id
            card.source_label = f"官网核验 · {rec.title}"
            card.reason = ""
            card.structured = {
                **card.structured,
                "source_url": rec.url,
                "domain": rec.domain,
                "certainty": rec.certainty,
                "preconditions": rec.preconditions,
                "forbidden_extrapolation": rec.forbidden_extrapolation,
                "volatility": rec.volatility,
                "checked_at": rec.checked_at,
                "diff_note": str(info.get("diff_note") or ""),
            }
            card.version += 1
            card.updated_at = _utc_now()
            self.store.save_card(card)
            vecs = embed_texts_local([f"{card.title}\n{card.content}\n{' '.join(card.tags)}"])
            if 0 in vecs:
                self.store.save_vectors({card.card_id: vecs[0]}, model=EMBED_MODEL)
            self.store.record_audit(account_id, "card.verify_direct", card_id, {"url": rec.url, "volatility": rec.volatility})
            return {
                "card": card.model_dump(),
                "official_source": rec.model_dump(),
                "method": "direct_https",
                "search_used": 0,
                "message": f"已免费直连 {rec.domain} 完成核验并启用（0 Search 额度，AI 判定探活周期：{rec.volatility}）",
            }

        # 无直连网址：走第 2 级公开缓存 → 第 3 级预算内单次精准搜索
        res = verify_card_with_budgeted_search(self.store, card_id)
        found_url = str(res.get("source_url") or "").strip()
        sinked_source: OfficialSourceRecord | None = None
        if found_url:
            # PRD 6.1：搜出公开官网 URL 后自动沉淀进第 1 级官方来源池，后续免费直连探活 0 Search！
            try:
                host, clean_url = validate_public_https_url(found_url)
                existing_src = next((s for s in self.store.list_official_sources() if s.url == clean_url), None)
                if existing_src is not None:
                    sinked_source = existing_src
                else:
                    vol_raw = str(res.get("volatility") or "medium")
                    vol: Volatility = vol_raw if vol_raw in ("high", "medium", "low") else "medium"  # type: ignore[assignment]
                    now_iso = _utc_now()
                    from uuid import uuid4
                    sinked_source = OfficialSourceRecord(
                        source_id=uuid4().hex[:14],
                        team_id=self.team_id,
                        url=clean_url,
                        domain=host,
                        title=card.title[:80] or host,
                        industry=card.industry or "通用",
                        subjects=card.tags[:5] or [host],
                        keywords=card.tags[:10] or [card.title[:12]],
                        region=card.market or "通用",
                        edition=str(card.structured.get("edition") or "现行版本")[:60],
                        volatility=vol,
                        core_fact=str(res.get("verified_fact") or card.content).strip(),
                        certainty=str(card.structured.get("certainty") or "通常")[:16],
                        preconditions=str(card.structured.get("preconditions") or "")[:240],
                        forbidden_extrapolation=str(card.structured.get("forbidden_extrapolation") or "")[:240],
                        excerpt=card.raw_excerpt[:300],
                        status="valid",
                        checked_at=now_iso,
                        updated_at=now_iso,
                        version=1,
                    )
                    self.store.save_official_source(sinked_source)
                    with self.store.lock, self.store._connect() as conn:
                        conn.execute(
                            "DELETE FROM kb_cards WHERE card_id = ? AND team_id = ?",
                            (f"off-{sinked_source.source_id}", self.team_id),
                        )
            except ValueError:
                sinked_source = None

        card.status = "active"
        card.reason = ""
        if sinked_source is not None:
            card.official_source_id = sinked_source.source_id
        card.structured = {
            **card.structured,
            "verified_summary": res["verified_fact"],
            "source_url": sinked_source.url if sinked_source else found_url,
            "domain": sinked_source.domain if sinked_source else "",
            "volatility": sinked_source.volatility if sinked_source else str(res.get("volatility") or "medium"),
            "checked_at": _utc_now(),
        }
        if sinked_source or found_url:
            card.source_label = f"官网核验 · {card.title}"
        card.version += 1
        card.updated_at = _utc_now()
        self.store.save_card(card)
        vecs = embed_texts_local([f"{card.title}\n{card.content}\n{' '.join(card.tags)}"])
        if 0 in vecs:
            self.store.save_vectors({card.card_id: vecs[0]}, model=EMBED_MODEL)
        self.store.record_audit(
            account_id,
            "card.verify_search",
            card_id,
            {"via": res.get("via"), "url": found_url, "sinked_official": bool(sinked_source)},
        )
        sink_note = f"，已自动沉淀至官方来源池（{sinked_source.domain}）" if sinked_source else ""
        via_msg = (
            f"命中公开缓存完成核验（0 Search 额度）{sink_note}"
            if res.get("via") == "cache"
            else f"已完成受控联网核验并启用（消耗 1 次搜索额度，已写入14天缓存{sink_note}）"
        )
        return {
            "card": card.model_dump(),
            "official_source": sinked_source.model_dump() if sinked_source else None,
            "method": res.get("via", "search"),
            "search_used": 0 if res.get("via") == "cache" else 1,
            "message": via_msg,
        }

    def enable_cards_batch(self, card_ids: list[str], account_id: str = "admin") -> list[KBCard]:
        """一键批量启用卡片，并自动用本机 qwen3-embedding:0.6b 补齐语义向量。"""
        enabled = self.store.enable_cards_batch(card_ids, account_id)
        if enabled:
            texts = [f"{c.title}\n{c.content}\n{' '.join(c.tags)}" for c in enabled]
            vecs = embed_texts_local(texts)
            mapped = {enabled[i].card_id: v for i, v in vecs.items()}
            self.store.save_vectors(mapped, model=EMBED_MODEL)
        return enabled

    def register_official(self, url: str, hint_focus: str = "", volatility: Volatility | None = None, account_id: str = "admin") -> OfficialSourceRecord:
        policy = self.store.get_policy()
        rec = register_official_url(self.store, url, hint_focus=hint_focus, volatility_override=volatility, mode=policy.processing_mode)
        # 为新官网卡算免费向量
        card = self.store.get_card(f"off-{rec.source_id}")
        if card and card.status == "active":
            vecs = embed_texts_local([f"{card.title}\n{card.content}\n{' '.join(card.tags)}"])
            if 0 in vecs:
                self.store.save_vectors({card.card_id: vecs[0]}, model=EMBED_MODEL)
        self.store.record_audit(account_id, "official.register", rec.source_id, {"url": rec.url})
        return rec

    def refresh_official(self, source_id: str, force: bool = True, account_id: str = "admin") -> tuple[OfficialSourceRecord, str]:
        policy = self.store.get_policy()
        rec, outcome = probe_official_source(self.store, source_id, force=force, mode=policy.processing_mode)
        if outcome == "updated":
            card = self.store.get_card(f"off-{rec.source_id}")
            if card and card.status == "active":
                vecs = embed_texts_local([f"{card.title}\n{card.content}\n{' '.join(card.tags)}"])
                if 0 in vecs:
                    self.store.save_vectors({card.card_id: vecs[0]}, model=EMBED_MODEL)
        self.store.record_audit(account_id, "official.probe", source_id, {"outcome": outcome})
        return rec, outcome

    def revoke_official(self, source_id: str, account_id: str = "admin") -> OfficialSourceRecord:
        src = self.store.get_official_source(source_id)
        if not src:
            raise KeyError("官网来源不存在")
        src.status = "revoked"
        src.updated_at = _utc_now()
        src.version += 1
        self.store.save_official_source(src)
        self.store.record_audit(account_id, "official.revoke", source_id, {"url": src.url})
        return src

    # ---------- 选材试跑 & 写稿适配 ----------

    def preview_selection(
        self,
        *,
        topic: str,
        ip_id: str = "",
        industry: str = "general",
        architecture: str = "",
        intent: str = "",
        target_audience: str = "",
        commercial_mode: str = "balanced",
    ) -> dict[str, Any]:
        res = select_cards(
            self.store,
            topic=topic,
            ip_id=ip_id,
            industry=industry,
            architecture=architecture,
            intent=intent,
            target_audience=target_audience,
            commercial_mode=commercial_mode,
        )
        return {
            "architecture_profile": res["architecture_profile"],
            "used_vector": res["used_vector"],
            "dropped_count": res["dropped_count"],
            "briefing": res["briefing"],
            "selected": [
                {
                    "card": item["card"].model_dump(),
                    "score": item["score"],
                    "lexical_score": item["lexical_score"],
                    "vector_score": item["vector_score"],
                    "usage_rule": item["usage_rule"],
                }
                for item in res["selected"]
            ],
        }

    def evidence_for(self, ip_id: str, legacy_evidence: Any = None) -> EnterpriseKBEvidence:
        return EnterpriseKBEvidence(self, ip_id=ip_id, legacy_evidence=legacy_evidence)

    # ---------- 统一总览 ----------

    def dashboard(self) -> dict[str, Any]:
        files = self.sync_file_inventory()
        return {
            "policy": self.store.get_policy().model_dump(),
            "stats": self.store.stats(),
            "search_budget": self.store.get_search_budget().model_dump(),
            "files": [f.model_dump() for f in files],
            "candidate_urls": self.store.list_candidate_urls()[:40],
            "official_sources": [s.model_dump() for s in self.store.list_official_sources()],
            "supported_extensions": sorted(SUPPORTED_EXTENSIONS),
        }
