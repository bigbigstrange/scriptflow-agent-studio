"""只在 code-dev 停服窗口使用。默认预检，--apply 建团队，--rollback 仅撤销未投入使用的映射。"""
import argparse
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from app.account_store import MemberAccount
from app.legacy import catalog, write_json
from app.workspace import digest


def setup(project: Path, manager: str, team: str, *, apply=False, rollback=False, expected_count=None):
    data = project / ".local_data"
    path = data / "member_accounts.json"
    registry = data / "legacy"
    manifest = registry / "manifest.json"
    backup = registry / "accounts.before"
    if not path.resolve().is_relative_to(project.resolve()) or not registry.resolve().is_relative_to(project.resolve()):
        raise ValueError("路径不在开发副本内")
    raw = path.read_bytes()
    rows = json.loads(raw.decode("utf-8-sig"))
    members = [MemberAccount.model_validate(row) for row in rows]
    if expected_count and len(members) != expected_count:
        raise ValueError("账号数已变化，请重新确认")
    manager_id = next((m.id for m in members if m.username == manager and m.role == "admin" and m.enabled), None)
    if not manager_id:
        raise ValueError("负责人必须为有效管理员")
    if not team or team.startswith("pending-") or not members:
        raise ValueError("团队标识无效")
    if manifest.exists():
        policy = json.loads(manifest.read_text(encoding="utf-8"))
        if (policy["manager_id"], policy["team_id"]) != (manager_id, team):
            raise ValueError("已有不同映射，禁止覆盖")
        if rollback:
            workspace = data / "workspaces" / digest(team)
            if (registry / "assignments.json").exists() or workspace.exists():
                raise ValueError("团队已开始使用，不能直接回滚账号映射")
            if digest(raw.hex()) != policy["after"] or digest(backup.read_bytes().hex()) != policy["before"]:
                raise ValueError("映射或备份已变更，停止回滚")
            temp = registry / "restore.tmp"
            temp.write_bytes(backup.read_bytes())
            temp.replace(path)
            manifest.unlink()
            return {"rolled_back": len(rows)}
        if all(m.team_id == team for m in members):
            return {"unchanged": True, "members": len(members), "groups": len(policy["entries"])}
        if digest(raw.hex()) != policy["before"]:
            raise ValueError("映射期间账号发生变化，停止写入")
    elif rollback:
        raise ValueError("没有可回滚的映射")
    if any(m.team_id for m in members):
        raise ValueError("已有团队归属，禁止自动重分配")
    for m in members:
        pending = data / "workspaces" / digest("pending-" + m.id)
        if pending.exists() and any(p.is_file() and "access" not in p.parts for p in pending.rglob("*")):
            raise ValueError("待确认空间中已有新数据，请先核对")
    if (data / "workspaces" / digest(team)).exists():
        raise ValueError("目标工作区已存在，请勿自动合并")
    entries = catalog(data, project / "style_packs")
    result = {"members": len(rows), "roles": dict(Counter(m.role for m in members)),
              "groups": dict(Counter(item["kind"] for item in entries.values())),
              "manager": manager, "team": team, "applied": apply}
    if not apply:
        return result
    registry.mkdir(parents=True, exist_ok=True)
    if backup.exists() and backup.read_bytes() != raw:
        raise ValueError("备份与源数据不一致")
    if not backup.exists():
        with backup.open("xb") as stream:
            stream.write(raw)
    now = datetime.now(timezone.utc).isoformat()
    mapped = [{**row, "team_id": team, "updated_at": now} for row in rows]
    for row in mapped:
        MemberAccount.model_validate(row)
    for key, entry in entries.items():
        write_json(registry / "inbox" / (key + ".json"), entry)
    staged = registry / "accounts.next"
    write_json(staged, mapped)
    if path.read_bytes() != raw:
        raise ValueError("账号在预检后发生变化")
    write_json(manifest, {"manager_id": manager_id, "team_id": team, "before": digest(raw.hex()),
                          "after": digest(staged.read_bytes().hex()), "at": now,
                          "entries": [{k: v for k, v in row.items() if k != "payload"} for row in entries.values()]})
    staged.replace(path)
    return result


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    if root.name != "code-dev" or os.environ.get("APP_ENV") != "dev":
        raise SystemExit("只允许在 code-dev 运行")
    parser = argparse.ArgumentParser()
    parser.add_argument("--manager", required=True)
    parser.add_argument("--team", required=True)
    parser.add_argument("--count", type=int, required=True)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    print(setup(root, args.manager, args.team, apply=args.apply, rollback=args.rollback, expected_count=args.count))
