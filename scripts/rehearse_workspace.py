"""开发副本只读盘点及隔离迁移演练。无生产路径参数，无发布或写回功能。"""
import hashlib
import json
import os
import sqlite3
from collections import Counter
from pathlib import Path


def fingerprint(value: bytes):
    return hashlib.sha256(value).hexdigest()


def rehearse(root: Path):
    data = root / ".local_data"
    inputs = {}
    rows = []
    members = {}

    def source(path):
        if not path.resolve().is_relative_to(root):
            raise ValueError("不读取工作树外的链接")
        raw = path.read_bytes()
        inputs[path] = fingerprint(raw)
        return raw

    for name in ("member_accounts", "history_scripts", "audit_logs", "disassembly_jobs",
                 "ip_profiles", "dynamic_rules", "rule_proposals"):
        path = data / (name + ".json")
        if not path.exists():
            continue
        items = json.loads(source(path).decode("utf-8-sig"))
        if not isinstance(items, list):
            items = [items]
        for index, item in enumerate(items):
            if name == "member_accounts":
                members[item["id"]] = item.get("team_id")
            owner = item.get("id") if name == "member_accounts" else (
                item.get("account_id") or item.get("ownerKey") or item.get("owner_key"))
            team = item.get("team_id") or item.get("tenantId")
            confirmed = bool(owner and team and members.get(owner) == team)
            key = item.get("id") or item.get("job_id") or item.get("profile_id") or index
            # 旧审计正文、账号密码和历史稿只在内存副本留存，任何内容都不写入新工作区。
            payload = json.dumps(item, sort_keys=True, ensure_ascii=False)
            rows.append((name, index, str(key), owner if confirmed else "", team if confirmed else "", payload))

    for name in ("asr_cache", "creator_kb_docs"):
        for path in sorted((data / name).rglob("*")):
            if path.is_file():
                rows.append((name, len(rows), str(path.relative_to(data)), "", "", fingerprint(source(path))))
    for path in sorted((root / "style_packs").iterdir()):
        if path.is_dir() and path.name not in {"xiaolin", "bubugao", "yuanzhongxiaoxu"}:
            rows.append(("custom_pack", len(rows), path.name, "", "", path.name))

    duplicates = Counter((r[0], r[2]) for r in rows)
    summary = {}
    for name, index, key, owner, team, _ in rows:
        bucket = summary.setdefault(name, dict(total=0, pending=[], duplicate_rows=[], confirmed=0))
        bucket["total"] += 1
        if owner and team:
            bucket["confirmed"] += 1
        else:
            bucket["pending"].append(index)
        if duplicates[name, key] > 1:
            bucket["duplicate_rows"].append(index)

    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE staging(kind, ordinal, ref, owner, team, payload, PRIMARY KEY(kind, ordinal))")
        connection.execute("BEGIN")
        for _ in range(2):
            connection.executemany("INSERT OR IGNORE INTO staging VALUES (?,?,?,?,?,?)", rows)
            if sorted(connection.execute("SELECT * FROM staging")) != sorted(rows):
                raise RuntimeError("重复迁移结果不一致")
        connection.rollback()
        if connection.execute("SELECT count(*) FROM staging").fetchone()[0]:
            raise RuntimeError("演练回滚不完整")
    finally:
        connection.close()
    if any(fingerprint(path.read_bytes()) != digest for path, digest in inputs.items()):
        raise RuntimeError("开发副本在盘点期间发生变化，请重新核对")
    return {"resources": summary, "total": len(rows), "replay": "ok", "rollback": "ok", "unchanged": True}


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[1]
    if project.name != "code-dev" or os.environ.get("APP_ENV") != "dev":
        raise SystemExit("仅允许在 code-dev 开发副本中运行")
    print(json.dumps(rehearse(project)))
