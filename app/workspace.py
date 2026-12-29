"""工作区边界。归属由会话和工作区目录确定，旧目录不作为缺省数据源。"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.audit_store import ActorContext


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class AccessJournal:
    def __init__(self, root: Path):
        self.root = root
        self.lock = RLock()

    def record(self, actor: ActorContext, action: str, resource: str, status: int):
        now = datetime.now(timezone.utc)
        entry = dict(team_id=actor.team_id, account_id=actor.account_id, role=actor.role,
                     action=action, resource=resource, status=status, timestamp=now.isoformat())
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / f"{now.date()}.jsonl"
            if not path.exists():
                for old in self.root.glob("????-??-??.jsonl"):
                    if now.timestamp() - old.stat().st_mtime > 90 * 86400:
                        old.unlink()
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def query(self, account_id: str, resource: str, date_from: str, date_to: str):
        found = []
        with self.lock:
            for path in sorted(self.root.glob("*.jsonl"), reverse=True):
                if date_from and path.stem < date_from or date_to and path.stem > date_to:
                    continue
                for line in reversed(path.read_text(encoding="utf-8").splitlines()):
                    row = json.loads(line)
                    if account_id and account_id != row["account_id"]:
                        continue
                    if resource and resource not in row["action"] and resource not in row["resource"]:
                        continue
                    found.append(row)
                    if len(found) >= 500:
                        return found
        return found


class MaterialInput(BaseModel):
    original: str = Field(min_length=1, max_length=32000)


class Review(BaseModel):
    status: Literal["approved", "revoked"]
    snippet: str = Field(default="", max_length=450)
    account_ids: list[str] = Field(default_factory=list)
    ip_ids: list[str] = Field(default_factory=list)


class Evidence:
    """仅包含本次有权使用的已审批片段，无原件访问接口。"""
    def __init__(self, items: list[dict]):
        self.items = items
        self.version = digest(json.dumps([(x["id"], x["version"]) for x in items]))

    def retrieve_fact_snippets(self, topic, countries, schools, limit=4):
        terms = [x.strip() for x in [topic, *countries, *schools] if x.strip()]
        return [dict(category_id="approved", category_name="已审批资料", name="授权片段",
                     relative_path=item["id"], snippet=item["snippet"], fact_only_isolation=True,
                     rule_note="仅供事实引用，以官网为准") for item in self.items
                if any(term in item["snippet"] for term in terms)][:limit]

    def retrieve_fact_references(self, *args):
        return [{k: v for k, v in item.items() if k != "snippet"}
                for item in self.retrieve_fact_snippets(*args)]


class MaterialStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = RLock()

    def _read(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self, items):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    def create(self, actor: ActorContext, original: str):
        with self.lock:
            items = self._read()
            key = uuid4().hex
            items[key] = dict(id=key, original=original, owner=actor.account_id, team_id=actor.team_id,
                              status="pending", version=1)
            self._save(items)
            return items[key]

    def review(self, key: str, review: Review, actor: ActorContext):
        with self.lock:
            items = self._read()
            item = items[key]
            item.update(review.model_dump(), version=item["version"] + 1,
                        reviewed_by=actor.account_id, reviewed_at=datetime.now(timezone.utc).isoformat())
            self._save(items)
            return item

    def originals(self, actor: ActorContext):
        with self.lock:
            return [item for item in self._read().values()
                    if actor.is_admin or actor.account_id == item["owner"]]

    def evidence(self, actor: ActorContext, ip_id: str) -> Evidence:
        with self.lock:
            return Evidence([dict(id=x["id"], version=x["version"], snippet=x["snippet"])
                             for x in self._read().values() if x["status"] == "approved"
                             and actor.account_id in x["account_ids"] and ip_id in x["ip_ids"]])
