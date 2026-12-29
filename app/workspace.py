"""工作区边界。归属由会话和工作区目录确定，旧目录不作为缺省数据源。"""
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.audit_store import ActorContext
from app.kb_repository import LocalKBRepository, file_revision, _extract_search_tokens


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


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


class MaterialInput(BaseModel):
    title: str = Field(default="", max_length=100)
    original: str = Field(min_length=1, max_length=32000)


class Review(BaseModel):
    status: Literal["approved", "revoked", "rejected"]
    version: int = Field(ge=1)
    company_wide: bool = False
    source_label: str = Field(default="", max_length=160)
    permission: str = Field(default="", max_length=240)
    redacted: bool = False
    note: str = Field(default="", max_length=400)
    expires: date | None = None
    snippet: str = Field(default="", max_length=450)
    account_ids: list[str] = Field(default_factory=list)
    ip_ids: list[str] = Field(default_factory=list)


def matches_fact(quote: str, sentence: str) -> bool:
    """保守校验可定位的共同事实，数字、否定或方向发生变化时不标注。"""
    def terms(text):
        return re.findall(r"\d+(?:[.,]\d+)*[%％]?|不得|禁止|没有|无需|取消|不|未|无|否|下降|上涨|减少|增加|\b(?:not|no|never)\b", text.casefold())

    if terms(quote) != terms(sentence):
        return False
    # 短语需有连续交集，不把单个主题词命中算作引用。
    return any(fragment[i:i + 5] in sentence.casefold()
               for fragment in re.findall(r"[\w%％]+", quote.casefold())
               for i in range(len(fragment) - 4))


class Evidence:
    """仅包含本次有权使用的已审批片段，无原件访问接口。"""
    def __init__(self, items: list[dict]):
        self.items = items
        # 与未接入文件库的既有授权版本兼容。新增公司文件不改变个人资料指纹。
        self.personal = digest(json.dumps([(x["id"], x["version"]) for x in items if not x.get("file_id")]))
        self.files = {x["id"]: digest(x["id"] + "/" + str(x["version"])) for x in items if x.get("file_id")}
        self.version = self.personal

    def version_for(self, ids):
        return ":".join([self.personal, *sorted(self.files[key] for key in set(ids) if key in self.files)])

    def permits(self, version):
        personal, *needed = version.split(":")
        return personal == self.personal and set(needed).issubset(self.files.values())

    def restrict(self, version):
        needed = set(version.split(":")[1:])
        return Evidence([x for x in self.items if not x.get("file_id") or self.files[x["id"]] in needed])

    def saved_version(self, version, links):
        names = {link.title for link in links}
        return self.restrict(version).version_for(x["id"] for x in self.items if x["title"] in names)

    approved_only = True

    def retrieve_fact_snippets(self, topic, countries, schools, limit=4, *, browsing=False):
        terms = _extract_search_tokens([topic, *countries, *schools])[:120]
        matches = []
        for item in self.items:
            if browsing and item.get("file_id"):
                continue
            body = item["snippet"].casefold()
            score = sum(len(term) ** 2 for term in terms if term in body)
            if score:
                matches.append((score, item))
        matches.sort(key=lambda pair: -pair[0])
        return [dict(category_id="approved", category_name="已审批资料", name="授权片段",
                     relative_path=item["id"], snippet=item["snippet"], fact_only_isolation=True,
                     rule_note="仅供事实引用，以官网为准") for _, item in matches[:limit]]

    def cited_sources(self, research, draft):
        # 不将所有召回项视为引用。核对本篇来源序号、授权片段和实际保留的正文句子。
        refs = research.local_kb_references
        allowed = {item["id"]: item for item in self.items}
        sources = []
        for citation in draft.kb_citations:
            if not 1 <= citation.source <= len(refs):
                continue
            ref = refs[citation.source - 1]
            item = allowed.get(ref.relative_path)
            quote = citation.excerpt.strip()
            sentence = citation.sentence.strip()
            if (not item or ref.snippet != item["snippet"] or len(quote) < 4 or quote not in ref.snippet
                    or len(sentence) < 4 or sentence not in draft.body or not matches_fact(quote, sentence)):
                continue
            link = dict(title=item["title"], sentence=sentence)
            if link not in sources:
                sources.append(link)
        return sources

    def retrieve_fact_references(self, *args):
        return [{k: v for k, v in item.items() if k != "snippet"}
                for item in self.retrieve_fact_snippets(*args)]


class MaterialStore:
    def __init__(self, path: Path, repo: LocalKBRepository | None = None):
        self.repo = repo
        self.path = path
        self.lock = RLock()

    def _read(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self, items):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    def source_current(self, item):
        if not item.get("file_id"):
            return True
        try:
            return self.repo is not None and file_revision(self.repo.resolve_file(item["file_id"])) == item["revision"]
        except (ValueError, OSError):
            return False

    def create(self, actor: ActorContext, original: str, title: str = "", *, key: str | None = None,
               file_id: str = "", revision: str = "", manual: bool = False, rejected_version: int | None = None):
        if not original.strip():
            raise ValueError("请填写资料原文")
        with self.lock:
            items = self._read()
            key = key or uuid4().hex
            if key in items:
                if file_id and items[key].get("file_id") == file_id and items[key].get("revision") == revision:
                    previous = items[key]
                    if previous["status"] == "rejected":
                        if previous["version"] != rejected_version:
                            raise ValueError("退回记录已变化，请刷新后重新送审")
                        previous.update(original=original.strip(), manual=manual, owner=actor.account_id,
                                        version=rejected_version + 1, status="pending", note="",
                                        submitted_at=datetime.now(timezone.utc).isoformat())
                        self._save(items)
                        return previous
                    if rejected_version is not None and previous["version"] != rejected_version + 1:
                        raise ValueError("审批状态已变化，请重新核对")
                    if items[key]["original"] != original.strip():
                        raise ValueError("此版本已提交其他片段，请查看审批记录")
                    return items[key]
                if items[key]["owner"] != actor.account_id:
                    raise ValueError("资料编号已占用")
                return items[key]
            items[key] = dict(id=key, title=title.strip() or "未命名资料", original=original.strip(),
                              owner=actor.account_id, team_id=actor.team_id, status="pending", version=1,
                              submitted_at=datetime.now(timezone.utc).isoformat(), reviews=[])
            if file_id:
                items[key].update(file_id=file_id, revision=revision, manual=manual)
            self._save(items)
            return items[key]

    def review(self, key: str, review: Review, actor: ActorContext, *, allow_self: bool):
        with self.lock:
            items = self._read()
            item = items[key]
            if not actor.is_admin or item["team_id"] != actor.team_id:
                raise PermissionError("无权审批")
            if review.version != item["version"]:
                raise ValueError("资料已更新，请刷新后核对最新版本")
            if review.status == "revoked":
                if item["status"] != "approved":
                    raise ValueError("只能撤回已授权资料")
            elif review.status == "rejected":
                if item["status"] != "pending" or not review.note.strip():
                    raise ValueError("请填写待审资料的退回原因")
            else:
                if actor.account_id == item["owner"] and not allow_self:
                    raise PermissionError("请由另一位团队管理员审批")
                if review.company_wide and (not item.get("file_id") or not review.source_label.strip()):
                    raise ValueError("全公司引用仅适用于文件库，请核对成稿来源名")
                if not self.source_current(item):
                    raise ValueError("文件已变更或移除，请从文件库重新提交")
                if not review.redacted or not review.permission.strip():
                    raise ValueError("请确认已脱敏并填写使用许可依据")
                if review.expires and review.expires < today():
                    raise ValueError("使用许可已过期")
            now = datetime.now(timezone.utc).isoformat()
            fields = review.model_dump(mode="json", exclude={"version"})
            if review.status != "approved":
                fields.update(account_ids=[], ip_ids=[], snippet="", permission="", redacted=False, expires=None,
                              company_wide=False, source_label="")
            item.update(fields, version=item["version"] + 1, reviewed_by=actor.account_id, reviewed_at=now)
            item.setdefault("reviews", []).append(dict(
                status=review.status, version=item["version"], at=now, reviewer=actor.account_id,
                submitted_by=item["owner"], original_digest=digest(item["original"]),
                company_wide=fields["company_wide"], source_label=fields["source_label"],
                note=review.note, account_ids=fields["account_ids"], ip_ids=fields["ip_ids"],
                self_review=actor.account_id == item["owner"], permission=fields["permission"],
                expires=fields["expires"], redacted=fields["redacted"], snippet=fields["snippet"],
            ))
            self._save(items)
            return item

    def originals(self, actor: ActorContext):
        with self.lock:
            return [item for item in self._read().values()
                    if actor.is_admin or (not item.get("file_id") and actor.account_id == item["owner"])]

    def evidence(self, actor: ActorContext, ip_id: str) -> Evidence:
        with self.lock:
            return Evidence([dict(id=x["id"], version=x["version"], snippet=x["snippet"],
                                  title=x.get("source_label") or x["title"], file_id=x.get("file_id"))
                             for x in self._read().values() if x["status"] == "approved"
                             and x.get("redacted") and x.get("permission")
                             and (not x.get("expires") or x["expires"] >= today().isoformat())
                             and x["team_id"] == actor.team_id
                             and (x.get("company_wide") or (actor.account_id in x["account_ids"] and ip_id in x["ip_ids"]))
                             and self.source_current(x)])
