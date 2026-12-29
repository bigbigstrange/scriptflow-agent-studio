"""单进程工作区任务存储。提交与幂等键在同一个事务写入，模型调用不占用事务。"""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock


class TaskStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = RLock()
        self.ready = False

    @contextmanager
    def _db(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            try:
                with db:
                    if not self.ready:
                        db.executescript("""
                            CREATE TABLE IF NOT EXISTS jobs (
                                id TEXT PRIMARY KEY, owner TEXT NOT NULL, token TEXT,
                                fingerprint TEXT NOT NULL, created TEXT NOT NULL,
                                state TEXT NOT NULL, snapshot TEXT NOT NULL,
                                UNIQUE(owner, token)
                            );
                            CREATE INDEX IF NOT EXISTS owner_jobs ON jobs(owner, created);
                            CREATE TABLE IF NOT EXISTS hooks (
                                id TEXT PRIMARY KEY, owner TEXT NOT NULL, snapshot TEXT NOT NULL
                            );
                        """)
                        # 上一服务进程退出后，不能把已发给供应商的请求当成从未发出。
                        for key, raw in db.execute("SELECT id,snapshot FROM jobs WHERE state='running'").fetchall():
                            data = json.loads(raw)
                            for item in data["items"]:
                                if item["status"] in ("queued", "running"):
                                    item.update(status="error", stage="服务重启中断", interrupted=True,
                                                finished_at=item.get("started_at"),
                                                error="上次任务已中断，已生成的文稿仍可查看。")
                            db.execute("UPDATE jobs SET snapshot=?, state='interrupted' WHERE id=?",
                                       (json.dumps(data, ensure_ascii=False), key))
                        db.commit()
                        self.ready = True
                    yield db
            finally:
                db.close()

    def reserve(self, data: dict, token: str | None, fingerprint: str) -> dict | None:
        owner = data["scope"][1]
        with self._db() as db:
            result = db.execute("""
                INSERT INTO jobs VALUES(?,?,?,?,?,'running',?)
                ON CONFLICT(owner,token) DO NOTHING
            """, (data["job_id"], owner, token, fingerprint, data["submitted_at"], json.dumps(data, ensure_ascii=False)))
            if result.rowcount == 1:
                return None
            previous, snapshot = db.execute("SELECT fingerprint,snapshot FROM jobs WHERE owner=? AND token=?",
                                            (owner, token)).fetchone()
            if previous != fingerprint:
                raise ValueError("同一提交编号不能用于不同的生成请求")
            return json.loads(snapshot)

    def save(self, data: dict, finished: bool):
        with self._db() as db:
            db.execute("UPDATE jobs SET state=?, snapshot=? WHERE id=? AND owner=?",
                       ("finished" if finished else "running", json.dumps(data, ensure_ascii=False),
                        data["job_id"], data["scope"][1]))

    def get(self, key: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT snapshot FROM jobs WHERE id=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def recent(self, owner: str | None, before: str, limit: int):
        with self._db() as db:
            rows = db.execute("""
                SELECT snapshot FROM jobs WHERE (? IS NULL OR owner=?) AND (?='' OR created<?)
                ORDER BY created DESC LIMIT ?
            """, (owner, owner, before, before, limit)).fetchall()
            return [json.loads(row[0]) for row in rows]

    def save_hooks(self, key: str, owner: str, data: dict, limit: int):
        with self._db() as db:
            db.execute("INSERT INTO hooks VALUES(?,?,?)", (key, owner, json.dumps(data, ensure_ascii=False)))
            db.execute("""DELETE FROM hooks WHERE rowid IN (
                SELECT rowid FROM hooks WHERE owner=? ORDER BY rowid DESC LIMIT -1 OFFSET ?
            )""", (owner, limit))

    def get_hooks(self, key: str, owner: str):
        with self._db() as db:
            row = db.execute("SELECT snapshot FROM hooks WHERE id=? AND owner=?", (key, owner)).fetchone()
            return json.loads(row[0]) if row else None
