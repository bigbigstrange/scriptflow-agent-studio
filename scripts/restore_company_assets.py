"""开发副本历史资产恢复。停服后加 --apply，保留源文件及已存在的工作区。"""
import argparse
import json
import os
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.disassembly_studio import DisassemblyStudioManager
from app.history_store import HistoryStore
from app.kb_repository import LocalKBRepository, file_revision
from app.legacy import COMPANY, CompanyClaim, LegacyRegistry, write_json
from app.style_packs import StylePackRegistry
from app.workspace import digest


def restore(project: Path, source: Path, team: str, *, apply=False, expected=None):
    data = project / ".local_data"
    registry = LegacyRegistry(data)
    policy = registry.policy()
    if not team or policy.get("team_id") != team:
        raise ValueError("未找到匹配的迁移登记")
    base = data / "workspaces" / digest(team)
    destination = base / "kb"
    if (base.resolve() != base.absolute() or registry.root.resolve() != registry.root.absolute()
            or source.resolve() != source.absolute() or not source.is_dir()):
        raise ValueError("请使用独立的开发副本和原始资料目录")
    for name in ("kb", "history.json", "jobs.json", "packs", "creators"):
        child = base / name
        if child.resolve() != child.absolute():
            raise ValueError("目标目录存在重定向")
    old = LocalKBRepository(source)
    plan = {}
    counts = Counter()
    for group in old.list_overview().categories:
        for item in group.files:
            path = old.resolve_file(item.file_id)
            target = destination / group.folder_name / item.relative_path
            if target.resolve() != target.absolute() or not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError("禁止跨目录导入")
            revision = file_revision(path)
            if target.exists() and file_revision(target) != revision:
                raise ValueError("工作区存在同名不同内容的文件，已停止")
            plan[item.file_id] = (path, target, revision)
            counts[group.id] += 1
    rows = [row for row in policy["entries"] if row["kind"] in ("script", "pack")]
    assigned = registry._assignments()
    for row in rows:
        key = row["id"]
        registry._source(key)
        if key in assigned and (assigned[key]["owner_id"] != COMPANY or assigned[key]["team_id"] != team):
            raise ValueError("存在其他归属，不允许覆盖")
        counts[row["kind"]] += 1
    if expected and counts != expected:
        raise ValueError("源数据数量与预检不一致，请先核对")
    report = dict(counts=counts, files=len(plan), copied=0, shared=0, applied=apply)
    if not apply:
        return report

    for path, target, revision in plan.values():
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name("." + uuid4().hex[:12] + ".tmp")
            try:
                shutil.copy2(path, temp)
                if file_revision(temp) != revision:
                    raise ValueError("复制时原件发生变化")
                # Windows 下目标已存在时 rename 会拒绝覆盖。
                temp.rename(target)
                report["copied"] += 1
            finally:
                temp.unlink(missing_ok=True)
        if file_revision(target) != revision:
            raise ValueError("副本校验未通过")

    packs = StylePackRegistry(base / "packs", include_public=True)
    space = SimpleNamespace(
        history=HistoryStore(base / "history.json", seed_if_empty=False), packs=packs,
        studio=DisassemblyStudioManager(registry=packs, jobs_path=base / "jobs.json", creator_kb_dir=base / "creators"))
    if rows:
        result = registry.share_company(space, team, "dev-migration", CompanyClaim(
            keys=[r["id"] for r in rows], confirmed=True, source="公司授权 · 历史稿件、风格与手册在本团队共享"))
        report["shared"] = result["added"]
    for row in rows:
        key = row["id"]
        original = registry._source(key)["payload"]
        if row["kind"] == "script":
            record = space.history.get_script("legacy-" + key)
            if not record or record.ownerKey != COMPANY or record.tenantId != team:
                raise ValueError("公司稿件核对失败")
        else:
            pack = packs.find_pack(original["pack"]["manifest"]["pack_id"])
            if (not pack or pack.manifest.owner_key != COMPANY or pack.manifest.visibility != "shared"
                    or pack.manifest.tenant_id != team or
                    (space.studio.creator_kb_dir / pack.manifest.kb_doc_relative_path).read_text("utf-8")
                    != original["handbook"]):
                raise ValueError("风格或手册核对失败")
            for index in range(len(original["jobs"])):
                if not space.studio.get_job(f"legacy_{key[:24]}_{index}"):
                    raise ValueError("关联拆解记录未写入")
    log = base / "company-import.json"
    if not log.exists():
        write_json(log, {"at": datetime.now(timezone.utc).isoformat(), "team": team,
                         "files": {k: v[2] for k, v in plan.items()}, "assets": [r["id"] for r in rows]})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    if project.name != "code-dev" or Path.cwd().resolve() != project or os.getenv("APP_ENV") != "dev":
        raise SystemExit("仅允许从开发工作树运行")
    library = project.parent / "运营留学xiaolin资料" / "知识库内容"
    print(json.dumps(restore(project, library, "link-dev", apply=args.apply, expected={
        "liying_scripts": 147, "study_library": 14, "essay_archive": 12, "consultant_training": 15,
        "script": 13, "pack": 5,
    })))
