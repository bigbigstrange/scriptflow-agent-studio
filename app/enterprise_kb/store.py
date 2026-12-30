"""KB-1：每团队独立 SQLite 企业知识卡片库（kb.sqlite3）。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from threading import RLock
from typing import Any
from uuid import uuid4

import numpy as np

from app.enterprise_kb.models import (
    ALL_ASSET_KINDS,
    AUTO_POLICY_KINDS,
    AssetKind,
    CardStatus,
    CardUpdateInput,
    KBCard,
    KBFileRecord,
    OfficialSourceRecord,
    PolicyConfig,
    PolicyUpdateInput,
    SearchBudgetConfig,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


class EnterpriseKBStore:
    """团队物理隔离的企业知识库 SQLite 存储。"""

    def __init__(self, db_path: Path, team_id: str):
        self.db_path = Path(db_path)
        self.team_id = team_id
        self.lock = RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self):
        with self.lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kb_files (
                    file_id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    category_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    extension TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'unprocessed',
                    processing_mode TEXT NOT NULL DEFAULT 'cloud_flash',
                    industry TEXT NOT NULL DEFAULT '通用',
                    block_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',
                    hint_kind TEXT NOT NULL DEFAULT '',
                    candidate_urls_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kb_cards (
                    card_id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    file_id TEXT NOT NULL,
                    file_revision TEXT NOT NULL,
                    source_label TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    structured_json TEXT NOT NULL DEFAULT '{}',
                    industry TEXT NOT NULL DEFAULT '通用',
                    market TEXT NOT NULL DEFAULT '',
                    section_path TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    raw_excerpt TEXT NOT NULL DEFAULT '',
                    confidence TEXT NOT NULL DEFAULT 'high',
                    rationale TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    anonymized INTEGER NOT NULL DEFAULT 0,
                    case_ownership TEXT NOT NULL DEFAULT '',
                    company_wide INTEGER NOT NULL DEFAULT 1,
                    allowed_ip_ids_json TEXT NOT NULL DEFAULT '[]',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    official_source_id TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_kb_cards_file ON kb_cards(file_id, file_revision);
                CREATE INDEX IF NOT EXISTS idx_kb_cards_kind_status ON kb_cards(kind, status);

                CREATE TABLE IF NOT EXISTS kb_card_vectors (
                    card_id TEXT PRIMARY KEY REFERENCES kb_cards(card_id) ON DELETE CASCADE,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vec BLOB NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kb_official_sources (
                    source_id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    title TEXT NOT NULL,
                    industry TEXT NOT NULL DEFAULT '通用',
                    subjects_json TEXT NOT NULL DEFAULT '[]',
                    keywords_json TEXT NOT NULL DEFAULT '[]',
                    required_terms_json TEXT NOT NULL DEFAULT '[]',
                    region TEXT NOT NULL DEFAULT '通用',
                    edition TEXT NOT NULL DEFAULT '现行版本',
                    volatility TEXT NOT NULL DEFAULT 'medium',
                    core_fact TEXT NOT NULL,
                    certainty TEXT NOT NULL DEFAULT '通常',
                    preconditions TEXT NOT NULL DEFAULT '',
                    forbidden_extrapolation TEXT NOT NULL DEFAULT '',
                    excerpt TEXT NOT NULL DEFAULT '',
                    etag TEXT NOT NULL DEFAULT '',
                    last_modified TEXT NOT NULL DEFAULT '',
                    body_sha256 TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'valid',
                    last_error TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_kb_official_url ON kb_official_sources(url);

                CREATE TABLE IF NOT EXISTS kb_public_search_cache (
                    cache_key TEXT PRIMARY KEY,
                    topic_norm TEXT NOT NULL,
                    region TEXT NOT NULL DEFAULT '',
                    year TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    source_urls_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kb_meta (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kb_audit_events (
                    event_id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_id TEXT NOT NULL DEFAULT '',
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )

    # ---------- Meta / Policy / Budget ----------

    def _get_meta(self, conn: sqlite3.Connection, key: str) -> dict[str, Any] | None:
        row = conn.execute("SELECT value_json FROM kb_meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value_json"]) if row else None

    def _set_meta(self, conn: sqlite3.Connection, key: str, value: dict[str, Any]):
        conn.execute(
            "INSERT INTO kb_meta(key, value_json, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), _utc_now()),
        )

    def record_audit(self, account_id: str, action: str, target_id: str = "", detail: dict[str, Any] | None = None):
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (uuid4().hex, self.team_id, account_id, action, target_id, json.dumps(detail or {}, ensure_ascii=False), _utc_now()),
            )

    def get_policy(self) -> PolicyConfig:
        with self.lock, self._connect() as conn:
            raw = self._get_meta(conn, "policy")
            if not raw:
                return PolicyConfig(
                    version=1,
                    enabled_kinds=list(AUTO_POLICY_KINDS),
                    permission="默认开启企业内部低风险知识与脱敏案例自动入库",
                    processing_mode="cloud_flash",
                    auto_anonymize_cases=True,
                )
            return PolicyConfig(**raw)

    def update_policy(self, account_id: str, inputs: PolicyUpdateInput) -> tuple[PolicyConfig, int]:
        """温和预授权更新：仅停用被取消勾选的类别，保留仍在授权范围内的有效卡片。"""
        with self.lock, self._connect() as conn:
            current = self._get_meta(conn, "policy")
            prev_ver = int(current["version"]) if current else 1
            prev_kinds = set(current["enabled_kinds"]) if current else set(AUTO_POLICY_KINDS)
            new_kinds = [k for k in ALL_ASSET_KINDS if k in set(inputs.enabled_kinds) and k != "官方与行业"]
            removed = prev_kinds - set(new_kinds)

            affected = 0
            now = _utc_now()
            if removed:
                placeholders = ",".join("?" for _ in removed)
                cur = conn.execute(
                    f"UPDATE kb_cards SET status = 'disabled', reason = '预授权已取消该类别', version = version + 1, updated_at = ? "
                    f"WHERE team_id = ? AND status = 'active' AND official_source_id = '' AND kind IN ({placeholders})",
                    [now, self.team_id, *removed],
                )
                affected = cur.rowcount

            policy = PolicyConfig(
                version=prev_ver + 1,
                enabled_kinds=new_kinds,  # type: ignore[arg-type]
                permission=inputs.permission.strip() or "团队管理员预授权",
                processing_mode=inputs.processing_mode,
                auto_anonymize_cases=inputs.auto_anonymize_cases,
                updated_by=account_id,
                updated_at=now,
            )
            self._set_meta(conn, "policy", policy.model_dump())
            conn.execute(
                "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                "VALUES(?, ?, ?, 'policy.update', ?, ?, ?)",
                (uuid4().hex, self.team_id, account_id, str(policy.version),
                 json.dumps({"enabled_kinds": new_kinds, "removed_kinds": sorted(removed), "disabled_cards": affected}, ensure_ascii=False),
                 now),
            )
            return policy, affected

    def get_search_budget(self) -> SearchBudgetConfig:
        with self.lock, self._connect() as conn:
            cfg = self._get_meta(conn, "search_budget") or {"daily_limit": 30, "monthly_limit": 300}
            usage = self._get_meta(conn, "search_usage") or {}
            today = _today_key()
            month = _month_key()
            today_used = int(usage.get("daily", {}).get(today, 0))
            month_used = int(usage.get("monthly", {}).get(month, 0))
            cache_hits = int(usage.get("cache_hits", {}).get(month, 0))
            direct_hits = int(usage.get("direct_hits", {}).get(month, 0))
            daily_limit = int(cfg.get("daily_limit", 30))
            monthly_limit = int(cfg.get("monthly_limit", 300))
            degraded = (daily_limit <= 0 or today_used >= daily_limit) or (monthly_limit <= 0 or month_used >= monthly_limit)
            return SearchBudgetConfig(
                daily_limit=daily_limit,
                monthly_limit=monthly_limit,
                today_used=today_used,
                month_used=month_used,
                cache_hits_month=cache_hits,
                direct_fetch_hits_month=direct_hits,
                degraded=degraded,
            )

    def update_search_budget(self, account_id: str, daily_limit: int, monthly_limit: int) -> SearchBudgetConfig:
        with self.lock, self._connect() as conn:
            self._set_meta(conn, "search_budget", {"daily_limit": daily_limit, "monthly_limit": monthly_limit})
            conn.execute(
                "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                "VALUES(?, ?, ?, 'budget.update', 'search', ?, ?)",
                (uuid4().hex, self.team_id, account_id, json.dumps({"daily_limit": daily_limit, "monthly_limit": monthly_limit}), _utc_now()),
            )
        return self.get_search_budget()

    def record_search_metric(self, kind: str, delta: int = 1):
        """kind: 'search' | 'cache_hit' | 'direct_hit'"""
        with self.lock, self._connect() as conn:
            usage = self._get_meta(conn, "search_usage") or {}
            today = _today_key()
            month = _month_key()
            if kind == "search":
                usage.setdefault("daily", {})[today] = int(usage.get("daily", {}).get(today, 0)) + delta
                usage.setdefault("monthly", {})[month] = int(usage.get("monthly", {}).get(month, 0)) + delta
            elif kind == "cache_hit":
                usage.setdefault("cache_hits", {})[month] = int(usage.get("cache_hits", {}).get(month, 0)) + delta
            elif kind == "direct_hit":
                usage.setdefault("direct_hits", {})[month] = int(usage.get("direct_hits", {}).get(month, 0)) + delta
            self._set_meta(conn, "search_usage", usage)

    # ---------- Files ----------

    def upsert_file(self, rec: KBFileRecord, candidate_urls: list[dict[str, Any]] | None = None):
        now = rec.updated_at or _utc_now()
        with self.lock, self._connect() as conn:
            urls_json = json.dumps(candidate_urls, ensure_ascii=False) if candidate_urls is not None else None
            existing = conn.execute("SELECT candidate_urls_json FROM kb_files WHERE file_id = ?", (rec.file_id,)).fetchone()
            if urls_json is None:
                urls_json = existing["candidate_urls_json"] if existing else "[]"
            conn.execute(
                """
                INSERT INTO kb_files(
                    file_id, team_id, category_id, name, relative_path, extension, revision,
                    size_bytes, status, processing_mode, industry, block_count, error, hint_kind,
                    candidate_urls_json, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_id) DO UPDATE SET
                    revision = excluded.revision,
                    size_bytes = excluded.size_bytes,
                    status = excluded.status,
                    processing_mode = excluded.processing_mode,
                    industry = excluded.industry,
                    block_count = excluded.block_count,
                    error = excluded.error,
                    hint_kind = excluded.hint_kind,
                    candidate_urls_json = excluded.candidate_urls_json,
                    updated_at = excluded.updated_at
                """,
                (
                    rec.file_id, self.team_id, rec.category_id, rec.name, rec.relative_path,
                    rec.extension, rec.revision, rec.size_bytes, rec.status, rec.processing_mode,
                    rec.industry, rec.block_count, rec.error, rec.hint_kind, urls_json, now,
                ),
            )

    def get_file(self, file_id: str) -> KBFileRecord | None:
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM kb_files WHERE file_id = ? AND team_id = ?", (file_id, self.team_id)).fetchone()
            if not row:
                return None
            return self._hydrate_file(conn, row)

    def list_files(self) -> list[KBFileRecord]:
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM kb_files WHERE team_id = ? ORDER BY updated_at DESC, name ASC",
                (self.team_id,),
            ).fetchall()
            return [self._hydrate_file(conn, r) for r in rows]

    def list_candidate_urls(self) -> list[dict[str, Any]]:
        with self.lock, self._connect() as conn:
            rows = conn.execute("SELECT file_id, name, candidate_urls_json FROM kb_files WHERE team_id = ?", (self.team_id,)).fetchall()
            existing_urls = {
                r["url"] for r in conn.execute("SELECT url FROM kb_official_sources WHERE team_id = ? AND status != 'revoked'", (self.team_id,)).fetchall()
            }
            seen: set[str] = set()
            result: list[dict[str, Any]] = []
            for row in rows:
                for item in json.loads(row["candidate_urls_json"] or "[]"):
                    url = item.get("url", "")
                    if not url or url in seen or url in existing_urls:
                        continue
                    seen.add(url)
                    result.append({**item, "file_id": row["file_id"], "file_name": row["name"]})
            return result

    def _hydrate_file(self, conn: sqlite3.Connection, row: sqlite3.Row) -> KBFileRecord:
        counts = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM kb_cards WHERE team_id = ? AND file_id = ? GROUP BY status",
            (self.team_id, row["file_id"]),
        ).fetchall()
        by_status = {r["status"]: r["cnt"] for r in counts}
        total = sum(by_status.values())
        return KBFileRecord(
            file_id=row["file_id"],
            team_id=row["team_id"],
            category_id=row["category_id"],
            name=row["name"],
            relative_path=row["relative_path"],
            extension=row["extension"],
            revision=row["revision"],
            size_bytes=row["size_bytes"],
            status=row["status"],
            processing_mode=row["processing_mode"],
            industry=row["industry"],
            block_count=row["block_count"],
            card_count=total,
            active_count=by_status.get("active", 0),
            verify_count=by_status.get("verify", 0),
            review_count=by_status.get("review", 0),
            quarantined_count=by_status.get("quarantined", 0),
            error=row["error"],
            hint_kind=row["hint_kind"],
            updated_at=row["updated_at"],
        )

    # ---------- Cards ----------

    def replace_file_cards(self, file_id: str, cards: list[KBCard]):
        """原子替换某份文件生成的全部卡片（重跑或更新版本时保持干净）。"""
        now = _utc_now()
        with self.lock, self._connect() as conn:
            conn.execute("DELETE FROM kb_cards WHERE team_id = ? AND file_id = ? AND official_source_id = ''", (self.team_id, file_id))
            for card in cards:
                self._insert_card(conn, card, now)

    def save_card(self, card: KBCard):
        now = _utc_now()
        with self.lock, self._connect() as conn:
            conn.execute("DELETE FROM kb_cards WHERE card_id = ? AND team_id = ?", (card.card_id, self.team_id))
            self._insert_card(conn, card, now)

    def _insert_card(self, conn: sqlite3.Connection, card: KBCard, now: str):
        conn.execute(
            """
            INSERT INTO kb_cards(
                card_id, team_id, file_id, file_revision, source_label, kind, status,
                title, content, structured_json, industry, market, section_path, location,
                raw_excerpt, confidence, rationale, reason, anonymized, case_ownership,
                company_wide, allowed_ip_ids_json, tags_json, official_source_id,
                version, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                card.card_id, self.team_id, card.file_id, card.file_revision, card.source_label,
                card.kind, card.status, card.title, card.content,
                json.dumps(card.structured, ensure_ascii=False), card.industry, card.market,
                card.section_path, card.location, card.raw_excerpt, card.confidence,
                card.rationale, card.reason, 1 if card.anonymized else 0, card.case_ownership,
                1 if card.company_wide else 0, json.dumps(card.allowed_ip_ids, ensure_ascii=False),
                json.dumps(card.tags, ensure_ascii=False), card.official_source_id,
                card.version, card.created_at or now, card.updated_at or now,
            ),
        )

    def _row_to_card(self, row: sqlite3.Row) -> KBCard:
        return KBCard(
            card_id=row["card_id"],
            team_id=row["team_id"],
            file_id=row["file_id"],
            file_revision=row["file_revision"],
            source_label=row["source_label"],
            kind=row["kind"],
            status=row["status"],
            title=row["title"],
            content=row["content"],
            structured=json.loads(row["structured_json"] or "{}"),
            industry=row["industry"],
            market=row["market"],
            section_path=row["section_path"],
            location=row["location"],
            raw_excerpt=row["raw_excerpt"],
            confidence=row["confidence"],
            rationale=row["rationale"],
            reason=row["reason"],
            anonymized=bool(row["anonymized"]),
            case_ownership=row["case_ownership"],
            company_wide=bool(row["company_wide"]),
            allowed_ip_ids=json.loads(row["allowed_ip_ids_json"] or "[]"),
            tags=json.loads(row["tags_json"] or "[]"),
            official_source_id=row["official_source_id"],
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_card(self, card_id: str) -> KBCard | None:
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM kb_cards WHERE card_id = ? AND team_id = ?", (card_id, self.team_id)).fetchone()
            return self._row_to_card(row) if row else None

    def list_cards(
        self,
        *,
        kind: str = "",
        status: str = "",
        file_id: str = "",
        industry: str = "",
        query: str = "",
        limit: int = 500,
    ) -> list[KBCard]:
        clauses = ["team_id = ?"]
        params: list[Any] = [self.team_id]
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if file_id:
            clauses.append("file_id = ?")
            params.append(file_id)
        if industry:
            clauses.append("industry = ?")
            params.append(industry)
        if query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(title LIKE ? OR content LIKE ? OR section_path LIKE ? OR source_label LIKE ?)")
            params.extend([like, like, like, like])
        sql = f"SELECT * FROM kb_cards WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, card_id ASC LIMIT ?"
        params.append(max(1, min(limit, 2000)))
        with self.lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_card(r) for r in rows]

    def update_card(self, card_id: str, patch: CardUpdateInput, account_id: str) -> KBCard:
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM kb_cards WHERE card_id = ? AND team_id = ?", (card_id, self.team_id)).fetchone()
            if not row:
                raise KeyError("卡片不存在")
            card = self._row_to_card(row)
            updates = patch.model_dump(exclude_none=True)
            if not updates:
                return card
            for k, v in updates.items():
                setattr(card, k, v)
            if patch.status == "active":
                card.reason = ""
            card.version += 1
            card.updated_at = _utc_now()
            conn.execute("DELETE FROM kb_cards WHERE card_id = ? AND team_id = ?", (card_id, self.team_id))
            self._insert_card(conn, card, card.updated_at)
            conn.execute(
                "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                "VALUES(?, ?, ?, 'card.update', ?, ?, ?)",
                (uuid4().hex, self.team_id, account_id, card_id, json.dumps(updates, ensure_ascii=False), card.updated_at),
            )
            return card

    def merge_cards(self, card_ids: list[str], account_id: str) -> KBCard:
        if len(card_ids) < 2:
            raise ValueError("至少需要选择 2 张卡片才能合并")
        with self.lock, self._connect() as conn:
            placeholders = ",".join("?" for _ in card_ids)
            rows = conn.execute(
                f"SELECT * FROM kb_cards WHERE team_id = ? AND card_id IN ({placeholders})",
                [self.team_id, *card_ids],
            ).fetchall()
            if len(rows) != len(set(card_ids)):
                raise ValueError("部分卡片不存在")
            cards = [self._row_to_card(r) for r in rows]
            primary = cards[0]
            merged_content = "\n".join(c.content.strip() for c in cards if c.content.strip())
            merged_tags = list(dict.fromkeys(t for c in cards for t in c.tags))
            now = _utc_now()
            merged = KBCard(
                card_id=uuid4().hex[:16],
                team_id=self.team_id,
                file_id=primary.file_id,
                file_revision=primary.file_revision,
                source_label=primary.source_label,
                kind=primary.kind,
                status="active" if any(c.status == "active" for c in cards) else primary.status,
                title=primary.title,
                content=merged_content,
                structured=primary.structured,
                industry=primary.industry,
                market=primary.market,
                section_path=primary.section_path,
                location=" / ".join(dict.fromkeys(c.location for c in cards if c.location)),
                raw_excerpt="\n".join(c.raw_excerpt for c in cards if c.raw_excerpt)[:2000],
                confidence="high",
                rationale="人工合并",
                anonymized=all(c.anonymized for c in cards),
                case_ownership=primary.case_ownership,
                company_wide=primary.company_wide,
                allowed_ip_ids=primary.allowed_ip_ids,
                tags=merged_tags,
                version=1,
                created_at=now,
                updated_at=now,
            )
            conn.execute(f"DELETE FROM kb_cards WHERE team_id = ? AND card_id IN ({placeholders})", [self.team_id, *card_ids])
            self._insert_card(conn, merged, now)
            conn.execute(
                "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                "VALUES(?, ?, ?, 'card.merge', ?, ?, ?)",
                (uuid4().hex, self.team_id, account_id, merged.card_id, json.dumps({"merged_from": card_ids}), now),
            )
            return merged

    def enable_cards_batch(self, card_ids: list[str], account_id: str) -> list[KBCard]:
        """批量启用指定卡片（将非 active 卡片统一置为 active 并留痕）。"""
        if not card_ids:
            return []
        now = _utc_now()
        enabled: list[KBCard] = []
        with self.lock, self._connect() as conn:
            placeholders = ",".join("?" for _ in card_ids)
            rows = conn.execute(
                f"SELECT * FROM kb_cards WHERE team_id = ? AND status != 'active' AND card_id IN ({placeholders})",
                [self.team_id, *card_ids],
            ).fetchall()
            for r in rows:
                card = self._row_to_card(r)
                card.status = "active"
                card.reason = ""
                card.version += 1
                card.updated_at = now
                conn.execute("DELETE FROM kb_cards WHERE card_id = ? AND team_id = ?", (card.card_id, self.team_id))
                self._insert_card(conn, card, now)
                enabled.append(card)
            if enabled:
                conn.execute(
                    "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                    "VALUES(?, ?, ?, 'card.enable_batch', ?, ?, ?)",
                    (uuid4().hex, self.team_id, account_id, str(len(enabled)),
                     json.dumps({"card_ids": [c.card_id for c in enabled]}, ensure_ascii=False), now),
                )
        return enabled

    def disable_file_cards(self, file_id: str, account_id: str) -> int:
        now = _utc_now()
        with self.lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE kb_cards SET status = 'disabled', reason = '管理员已停用该文件', version = version + 1, updated_at = ? "
                "WHERE team_id = ? AND file_id = ? AND status = 'active'",
                (now, self.team_id, file_id),
            )
            conn.execute(
                "INSERT INTO kb_audit_events(event_id, team_id, account_id, action, target_id, detail_json, created_at) "
                "VALUES(?, ?, ?, 'file.disable', ?, ?, ?)",
                (uuid4().hex, self.team_id, account_id, file_id, json.dumps({"disabled": cur.rowcount}), now),
            )
            return cur.rowcount

    def stats(self) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT kind, status, COUNT(*) AS cnt FROM kb_cards WHERE team_id = ? GROUP BY kind, status",
                (self.team_id,),
            ).fetchall()
            by_kind: dict[str, dict[str, int]] = {
                k: {"total": 0, "active": 0, "verify": 0, "review": 0, "quarantined": 0, "disabled": 0}
                for k in ALL_ASSET_KINDS
            }
            by_status = {"total": 0, "active": 0, "verify": 0, "review": 0, "quarantined": 0, "disabled": 0}
            for r in rows:
                k, s, cnt = r["kind"], r["status"], r["cnt"]
                if k in by_kind:
                    by_kind[k]["total"] += cnt
                    if s in by_kind[k]:
                        by_kind[k][s] += cnt
                by_status["total"] += cnt
                if s in by_status:
                    by_status[s] += cnt
            official_count = conn.execute(
                "SELECT COUNT(*) FROM kb_official_sources WHERE team_id = ? AND status = 'valid'",
                (self.team_id,),
            ).fetchone()[0]
            file_count = conn.execute("SELECT COUNT(*) FROM kb_files WHERE team_id = ?", (self.team_id,)).fetchone()[0]
            return {
                "by_kind": by_kind,
                "by_status": by_status,
                "official_valid_count": official_count,
                "tracked_files": file_count,
            }

    # ---------- Vectors ----------

    def save_vectors(self, vectors: dict[str, list[float]], model: str):
        if not vectors:
            return
        now = _utc_now()
        with self.lock, self._connect() as conn:
            for card_id, vec in vectors.items():
                arr = np.asarray(vec, dtype=np.float32)
                norm = float(np.linalg.norm(arr))
                if norm > 0:
                    arr = arr / norm
                conn.execute(
                    "INSERT INTO kb_card_vectors(card_id, model, dim, vec, updated_at) VALUES(?, ?, ?, ?, ?) "
                    "ON CONFLICT(card_id) DO UPDATE SET model = excluded.model, dim = excluded.dim, vec = excluded.vec, updated_at = excluded.updated_at",
                    (card_id, model, int(arr.shape[0]), arr.tobytes(), now),
                )

    def load_vectors(self, card_ids: list[str]) -> dict[str, np.ndarray]:
        if not card_ids:
            return {}
        placeholders = ",".join("?" for _ in card_ids)
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT card_id, dim, vec FROM kb_card_vectors WHERE card_id IN ({placeholders})",
                card_ids,
            ).fetchall()
            out: dict[str, np.ndarray] = {}
            for r in rows:
                arr = np.frombuffer(r["vec"], dtype=np.float32)
                if arr.shape[0] == r["dim"]:
                    out[r["card_id"]] = arr
            return out

    # ---------- Official Sources ----------

    def save_official_source(self, src: OfficialSourceRecord):
        now = _utc_now()
        with self.lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kb_official_sources(
                    source_id, team_id, url, domain, title, industry, subjects_json, keywords_json,
                    required_terms_json, region, edition, volatility, core_fact, certainty,
                    preconditions, forbidden_extrapolation, excerpt, etag, last_modified, body_sha256,
                    status, last_error, checked_at, updated_at, version
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    title = excluded.title,
                    industry = excluded.industry,
                    subjects_json = excluded.subjects_json,
                    keywords_json = excluded.keywords_json,
                    required_terms_json = excluded.required_terms_json,
                    region = excluded.region,
                    edition = excluded.edition,
                    volatility = excluded.volatility,
                    core_fact = excluded.core_fact,
                    certainty = excluded.certainty,
                    preconditions = excluded.preconditions,
                    forbidden_extrapolation = excluded.forbidden_extrapolation,
                    excerpt = excluded.excerpt,
                    etag = excluded.etag,
                    last_modified = excluded.last_modified,
                    body_sha256 = excluded.body_sha256,
                    status = excluded.status,
                    last_error = excluded.last_error,
                    checked_at = excluded.checked_at,
                    updated_at = excluded.updated_at,
                    version = excluded.version
                """,
                (
                    src.source_id, self.team_id, src.url, src.domain, src.title, src.industry,
                    json.dumps(src.subjects, ensure_ascii=False), json.dumps(src.keywords, ensure_ascii=False),
                    json.dumps(src.required_terms, ensure_ascii=False), src.region, src.edition,
                    src.volatility, src.core_fact, src.certainty, src.preconditions,
                    src.forbidden_extrapolation, src.excerpt, src.etag, src.last_modified,
                    src.body_sha256, src.status, src.last_error, src.checked_at or now,
                    src.updated_at or now, src.version,
                ),
            )
            # 同步维护对应的「官方与行业」知识卡片，统一进入双路智能选材
            card_id = f"off-{src.source_id}"
            card_status: CardStatus = "active" if src.status == "valid" else ("disabled" if src.status == "revoked" else "verify")
            card = KBCard(
                card_id=card_id,
                team_id=self.team_id,
                file_id=f"official/{src.source_id}",
                file_revision=src.body_sha256 or str(src.version),
                source_label=f"官网核验 · {src.title}",
                kind="官方与行业",
                status=card_status,
                title=src.title,
                content=src.core_fact,
                structured={
                    "core_fact": src.core_fact,
                    "subjects": src.subjects,
                    "region": src.region,
                    "edition": src.edition,
                    "certainty": src.certainty,
                    "preconditions": src.preconditions,
                    "forbidden_extrapolation": src.forbidden_extrapolation,
                    "source_url": src.url,
                    "domain": src.domain,
                    "excerpt": src.excerpt,
                    "checked_at": src.checked_at or now,
                },
                industry=src.industry,
                market=src.region,
                section_path=f"{src.region} · {src.edition}",
                location=src.url,
                raw_excerpt=src.excerpt,
                confidence="high",
                rationale="官网原页直连核验",
                reason=src.last_error,
                company_wide=True,
                tags=list(dict.fromkeys([*src.subjects, *src.keywords, *src.required_terms])),
                official_source_id=src.source_id,
                version=src.version,
                created_at=now,
                updated_at=now,
            )
            conn.execute("DELETE FROM kb_cards WHERE card_id = ? AND team_id = ?", (card_id, self.team_id))
            self._insert_card(conn, card, now)

    def _row_to_official(self, r: sqlite3.Row) -> OfficialSourceRecord:
        return OfficialSourceRecord(
            source_id=r["source_id"],
            team_id=r["team_id"],
            url=r["url"],
            domain=r["domain"],
            title=r["title"],
            industry=r["industry"],
            subjects=json.loads(r["subjects_json"] or "[]"),
            keywords=json.loads(r["keywords_json"] or "[]"),
            required_terms=json.loads(r["required_terms_json"] or "[]"),
            region=r["region"],
            edition=r["edition"],
            volatility=r["volatility"],
            core_fact=r["core_fact"],
            certainty=r["certainty"],
            preconditions=r["preconditions"],
            forbidden_extrapolation=r["forbidden_extrapolation"],
            excerpt=r["excerpt"],
            etag=r["etag"],
            last_modified=r["last_modified"],
            body_sha256=r["body_sha256"],
            status=r["status"],
            last_error=r["last_error"],
            checked_at=r["checked_at"],
            updated_at=r["updated_at"],
            version=r["version"],
        )

    def get_official_source(self, source_id: str) -> OfficialSourceRecord | None:
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM kb_official_sources WHERE source_id = ? AND team_id = ?",
                (source_id, self.team_id),
            ).fetchone()
            return self._row_to_official(row) if row else None

    def list_official_sources(self, include_revoked: bool = False) -> list[OfficialSourceRecord]:
        with self.lock, self._connect() as conn:
            sql = "SELECT * FROM kb_official_sources WHERE team_id = ?"
            if not include_revoked:
                sql += " AND status != 'revoked'"
            sql += " ORDER BY updated_at DESC"
            rows = conn.execute(sql, (self.team_id,)).fetchall()
            return [self._row_to_official(r) for r in rows]

    # ---------- Public Search Cache ----------

    def get_search_cache(self, cache_key: str) -> dict[str, Any] | None:
        now = _utc_now()
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, source_urls_json, expires_at FROM kb_public_search_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if not row or row["expires_at"] < now:
                return None
            return {
                "payload": json.loads(row["payload_json"]),
                "source_urls": json.loads(row["source_urls_json"] or "[]"),
                "expires_at": row["expires_at"],
            }

    def put_search_cache(self, cache_key: str, topic_norm: str, region: str, year: str, payload: dict[str, Any], source_urls: list[str], ttl_days: int = 14):
        now_dt = datetime.now(timezone.utc)
        from datetime import timedelta
        exp = (now_dt + timedelta(days=ttl_days)).isoformat()
        with self.lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kb_public_search_cache(cache_key, topic_norm, region, year, payload_json, source_urls_json, created_at, expires_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    source_urls_json = excluded.source_urls_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (cache_key, topic_norm, region, year, json.dumps(payload, ensure_ascii=False),
                 json.dumps(source_urls, ensure_ascii=False), now_dt.isoformat(), exp),
            )
