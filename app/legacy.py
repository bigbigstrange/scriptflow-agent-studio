"""开发副本认领。编号来自封存清单，客户端不能传路径或指定团队。"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.disassembly_studio import DisassemblyJobRecord, write_style_pack_to_dir
from app.history_store import StoredScriptRecord
from app.style_packs import PUBLIC_PACKS, REQUIRED_PACK_FILES, StylePack, load_style_pack_from_dir
from app.workspace import digest


COMPANY = ":company"


class CompanyClaim(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=240)
    confirmed: bool = False


class Claim(BaseModel):
    owner_id: str
    ip_id: str = ""
    pack_id: str = ""
    confirmed: bool = False
    source: str = Field(min_length=1, max_length=240)


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def catalog(data: Path, packs: Path):
    """合并风格、手册及已发布任务。同组文件有变动就不能用旧编号确认。"""
    def rows(name):
        path = data / name
        if not path.is_file():
            return []
        if not path.resolve().is_relative_to(data.resolve()):
            raise ValueError("只支持开发副本内的文件")
        return json.loads(path.read_text(encoding="utf-8-sig"))

    entries = {}

    def add(kind, title, payload):
        key = digest(kind + json.dumps(payload, ensure_ascii=False, sort_keys=True))
        if key in entries:
            raise ValueError("存在重复记录，请先核对清单")
        entries[key] = dict(id=key, kind=kind, title=title, payload=payload)

    scripts = rows("history_scripts.json")
    if len({row["id"] for row in scripts}) != len(scripts):
        raise ValueError("历史文稿编号重复，请先核对")
    for row in scripts:
        record = StoredScriptRecord.model_validate(row)
        add("script", record.title, row)

    jobs = rows("disassembly_jobs.json")
    if len({job["job_id"] for job in jobs}) != len(jobs):
        raise ValueError("拆解任务编号重复，请先核对")
    linked = set()
    books = data / "creator_kb_docs"
    used = set()
    for path in sorted(packs.iterdir()) if packs.is_dir() else []:
        if not path.is_dir() or path.name in PUBLIC_PACKS or path.name.startswith("."):
            continue
        if not all((path / f).resolve().is_relative_to(packs.resolve()) for f in REQUIRED_PACK_FILES):
            raise ValueError("风格文件不在开发目录内")
        pack = load_style_pack_from_dir(path)
        if not re.fullmatch(r"[a-z0-9_-]{1,96}", path.name) or pack.pack_id != path.name:
            raise ValueError("风格标识与目录不一致")
        book = (books / pack.manifest.kb_doc_relative_path).resolve()
        if not book.is_relative_to(data.resolve()) or not book.is_relative_to(books.resolve()) or not book.is_file() or book in used:
            raise ValueError("旧风格缺少独立手册，请核对后再迁移")
        used.add(book)
        related = [j for j in jobs if j.get("published_pack_id") == pack.pack_id]
        for job in related:
            DisassemblyJobRecord.model_validate(job)
            linked.add(job["job_id"])
        add("pack", pack.display_name, dict(pack=pack.model_dump(mode="json"),
            handbook=book.read_text(encoding="utf-8-sig"), jobs=related))
    for book in books.rglob("*.md"):
        if book.resolve() not in used and book.resolve().is_relative_to(books.resolve()):
            add("archive", book.stem, {"handbook": book.read_text(encoding="utf-8-sig")})
    for job in jobs:
        if job["job_id"] not in linked:
            add("archive", job.get("creator_nickname") or "旧拆解记录", job)
    rules = rows("dynamic_rules.json")
    if rules:
        add("archive", "旧动态规则包（只读）", rules)
    return entries


class LegacyRegistry:
    def __init__(self, data: Path):
        self.root = data / "legacy"
        self.config = self.root / "manifest.json"
        self.ledger = self.root / "assignments.json"
        self.lock = RLock()

    def policy(self):
        if not self.config.is_file():
            return {}
        return json.loads(self.config.read_text(encoding="utf-8"))

    def permitted(self, actor):
        policy = self.policy()
        return (actor.is_admin and actor.team_id == policy.get("team_id")
                and actor.account_id == policy.get("manager_id"))

    def _assignments(self):
        if not self.ledger.exists():
            return {}
        return json.loads(self.ledger.read_text(encoding="utf-8"))

    def listing(self, actor):
        with self.lock:
            allowed = self.permitted(actor)
            assigned = self._assignments()
            result = []
            for row in self.policy().get("entries", []):
                entry = assigned.get(row["id"])
                if not allowed and not (row["kind"] == "archive" and entry and entry["team_id"] == actor.team_id and entry["done"]
                                        and (actor.is_admin or entry["owner_id"] == actor.account_id)):
                    continue
                if not allowed:
                    entry = {**entry, "source": ""}
                result.append({**row, "assignment": entry})
            return {"manager": allowed, "entries": result}

    def _source(self, key):
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise HTTPException(404, "找不到原件")
        path = self.root / "inbox" / (key + ".json")
        if not path.is_file() or not any(row["id"] == key for row in self.policy().get("entries", [])):
            raise HTTPException(404, "原件未登记")
        row = json.loads(path.read_text(encoding="utf-8"))
        if digest(row["kind"] + json.dumps(row["payload"], ensure_ascii=False, sort_keys=True)) != key:
            raise HTTPException(409, "原件已变更，请重新盘点")
        return row

    def preview(self, actor, key):
        with self.lock:
            if not self.permitted(actor):
                entry = self._assignments().get(key)
                # 负责人之外只开放已完成认领的只读归档。文稿和风格走各自业务入口。
                if not (entry and entry["done"] and entry["team_id"] == actor.team_id
                        and entry["kind"] == "archive" and (actor.is_admin or entry["owner_id"] == actor.account_id)):
                    raise HTTPException(403, "无权查看原件")
            return self._source(key)

    def assign(self, actor, space, accounts, key: str, claim: Claim):
        with self.lock:
            if not self.permitted(actor):
                raise HTTPException(403, "仅指定迁移负责人可认领旧数据")
            if not claim.confirmed or not claim.source.strip():
                raise HTTPException(400, "请确认归属、来源与使用许可")
            owner = accounts.get_account(claim.owner_id)
            if not owner or not owner.enabled or owner.team_id != actor.team_id:
                raise HTTPException(404, "未找到本团队有效成员")
            row = self._source(key)
            ledger = self._assignments()
            binding = dict(team_id=actor.team_id, owner_id=owner.id, ip_id=claim.ip_id, pack_id=claim.pack_id,
                           source=claim.source.strip(), kind=row["kind"])
            prior = ledger.get(key)
            if prior:
                if any(prior[k] != v for k, v in binding.items()):
                    raise HTTPException(409, "已有认领记录，不能重复分配")
                if prior["done"]:
                    return prior
            payload = row["payload"]
            if row["kind"] == "script":
                if not claim.ip_id or not claim.pack_id:
                    raise HTTPException(400, "请选择归属 IP 和风格")
                profile = space.profiles.get_profile(claim.ip_id, operator_key=owner.id, is_admin=False)
                pack = next((p for p in space.packs.list_packs(operator_key=owner.id, is_admin=False)
                             if p.pack_id == claim.pack_id), None)
                if not profile or not pack:
                    raise HTTPException(400, "请明确选择归属成员有权使用的 IP 和风格")
                evidence = space.materials.evidence(actor.model_copy(update={"account_id": owner.id}), profile.profile_id)
                record = StoredScriptRecord.model_validate(payload).model_copy(update={
                    "id": "legacy-" + key, "ownerKey": owner.id, "ownerName": owner.display_name,
                    "tenantId": actor.team_id, "ipProfileId": profile.profile_id, "ipAccessVersion": profile.access_version,
                    "industryId": profile.industry, "evidenceVersion": evidence.version,
                    "stylePackId": pack.pack_id, "stylePackName": pack.display_name, "canEdit": False, "canExport": False,
                })
            # 先锁定唯一归属。中途退出时只允许同一归属继续，永不覆盖已有目标。
            entry = ledger[key] = prior or dict(**binding, reviewer=actor.account_id, done=False,
                                               at=datetime.now(timezone.utc).isoformat())
            write_json(self.ledger, ledger)
            if row["kind"] == "script":
                space.history.import_legacy(record)
            elif row["kind"] == "pack":
                self._install_pack(space, key, payload, owner)
            entry["done"] = True
            write_json(self.ledger, ledger)
            return entry

    def share_company(self, space, team: str, reviewer: str, claim: CompanyClaim):
        """仅将明确选中的旧稿和成套风格放入当前团队。失败后可重跑，已认领资产不改派。"""
        with self.lock:
            policy = self.policy()
            if team != policy.get("team_id") or not claim.confirmed or not claim.source.strip():
                raise HTTPException(400, "请确认公司范围与共享依据")
            rows = [self._source(key) for key in dict.fromkeys(claim.keys)]
            ledger = self._assignments()
            for row in rows:
                if row["kind"] not in {"script", "pack"}:
                    raise HTTPException(400, "只支持共享旧稿和风格手册")
                prior = ledger.get(row["id"])
                if prior and (prior["owner_id"] != COMPANY or prior["team_id"] != team):
                    raise HTTPException(409, "已有个人归属，不可改为公司共享")
            company = SimpleNamespace(id=COMPANY, team_id=team, display_name="公司共享")
            added = 0
            for row in sorted(rows, key=lambda r: r["kind"]):
                key, payload = row["id"], row["payload"]
                prior = ledger.get(key)
                if prior and prior["done"]:
                    continue
                entry = ledger[key] = prior or dict(
                    team_id=team, owner_id=COMPANY, kind=row["kind"], reviewer=reviewer,
                    source=claim.source.strip(), ip_id="", pack_id="", done=False,
                    at=datetime.now(timezone.utc).isoformat())
                write_json(self.ledger, ledger)
                if row["kind"] == "pack":
                    self._install_pack(space, key, payload, company)
                else:
                    record = StoredScriptRecord.model_validate(payload).model_copy(update={
                        "id": "legacy-" + key, "ownerKey": COMPANY, "ownerName": company.display_name,
                        "tenantId": team, "canEdit": False, "canExport": False,
                        "ipAccessVersion": 0, "evidenceVersion": "",
                    })
                    space.history.import_legacy(record)
                entry["done"] = True
                write_json(self.ledger, ledger)
                added += 1
            return {"added": added, "total": len(rows)}

    @staticmethod
    def _install_pack(space, key, payload, owner):
        pack = StylePack.model_validate(payload["pack"])
        company = owner.id == COMPANY
        target = pack.pack_id if company else "legacy_" + key[:24]
        if target in PUBLIC_PACKS or not re.fullmatch(r"[a-z0-9_-]{1,96}", target):
            raise ValueError("无效的风格编号")
        rel = "legacy/" + key[:24] + ".md"
        pack.manifest = pack.manifest.model_copy(update={
            "pack_id": target, "tenant_id": owner.team_id, "owner_key": owner.id,
            "visibility": "shared" if company else "personal", "kb_doc_relative_path": rel,
        })
        existing = space.packs.find_pack(target)
        if existing and existing != pack:
            raise HTTPException(409, "目标风格已变更，未覆盖")
        book = space.studio.creator_kb_dir / rel
        book.parent.mkdir(parents=True, exist_ok=True)
        if book.exists() and book.read_text(encoding="utf-8") != payload["handbook"]:
            raise HTTPException(409, "目标手册已变更，未覆盖")
        if not book.exists():
            temp = book.with_suffix(".tmp")
            temp.write_text(payload["handbook"], encoding="utf-8")
            temp.replace(book)
        if not existing:
            write_style_pack_to_dir(pack, space.packs.packs_dir)
        for index, raw in enumerate(payload["jobs"]):
            job = DisassemblyJobRecord.model_validate(raw).model_copy(update={
                "job_id": f"legacy_{key[:24]}_{index}", "owner_key": owner.id,
                "created_by": owner.display_name, "visibility": "personal", "status": "published",
                "draft_pack": pack, "published_pack_id": target, "published_handbook_path": rel,
            })
            space.studio.import_legacy(job)
