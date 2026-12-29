"""请求身份识别与本地操作审计。"""

import hmac
import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Literal
from uuid import uuid4

from fastapi import Request
from pydantic import BaseModel

from app.account_store import AccountStore, MemberAccountPublic


MEMBER_SESSION_COOKIE = "link_workspace_session_v2"
SESSION_TTL = 12 * 60 * 60

AuditAction = Literal[
    "generate_script", "revise_script", "save_script", "delete_script",
    "export_docx", "upload_kb",
    "extract_rule", "sandbox_rerun", "publish_rule", "rollback_rule", "save_personal_rule",
    "disassemble_creator", "publish_style_pack",
]
ACTION_LABELS = {
    "generate_script": "生成文稿",
    "revise_script": "修改此稿",
    "save_script": "保存文稿",
    "delete_script": "删除文稿",
    "export_docx": "导出 Word",
    "upload_kb": "上传知识库",
    "extract_rule": "规则抽象",
    "sandbox_rerun": "沙盒试跑",
    "publish_rule": "发布规则",
    "rollback_rule": "回滚规则",
    "save_personal_rule": "保存个人偏好",
    "disassemble_creator": "拆解对标博主",
    "publish_style_pack": "上线博主风格包",
}


class ActorContext(BaseModel):
    team_id: str = ""
    account_id: str = ""
    membership_version: str = ""
    role: Literal["admin", "member"]
    is_admin: bool
    client_ip: str
    operator_name: str
    username: str = ""
    authenticated_member: bool = False


class AuditLogRecord(BaseModel):
    account_id: str = ""
    team_id: str = ""
    id: str
    timestamp: str
    date: str
    month: str
    role: Literal["admin", "member"]
    client_ip: str
    operator_name: str
    action: AuditAction
    action_label: str
    title: str = ""
    topic: str = ""
    script_body: str = ""
    architecture_id: str = ""
    architecture_name: str = ""
    elapsed_seconds: float = 0.0
    cost_cny: float = 0.0
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    status: str = "success"
    detail: str = ""


def _normalize_ip(raw: str) -> str:
    return raw.strip().strip("[]").lower().removeprefix("::ffff:")


def get_mcp_api_key() -> str:
    return os.getenv("MCP_API_KEY", "").strip()


def extract_api_key_from_headers(headers) -> str:
    direct = (headers.get("x-api-key") or "").strip()
    if direct:
        return direct
    auth = (headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def verify_mcp_api_key(token: str | None) -> bool:
    expected = get_mcp_api_key()
    return bool(expected and token) and hmac.compare_digest(token.strip().encode(), expected.encode())


class SessionStore:
    """会话只保存成员 ID 与签发时版本，每次请求重新核对成员资格。"""

    def __init__(self, accounts: AccountStore):
        self.accounts = accounts
        self._lock = RLock()
        self._tokens: dict[str, tuple[str, str, float]] = {}

    def issue(self, member: MemberAccountPublic) -> str:
        now = time.monotonic()
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._tokens = {k: v for k, v in self._tokens.items() if v[2] > now}
            self._tokens[token] = (member.id, member.updated_at, now + SESSION_TTL)
        return token

    def revoke(self, request: Request):
        with self._lock:
            self._tokens.pop(request.cookies.get(MEMBER_SESSION_COOKIE, ""), None)

    def identify(self, request: Request) -> ActorContext:
        peer = _normalize_ip(request.client.host if request.client else "")
        ip = peer
        if peer in {"127.0.0.1", "::1", "testclient"}:
            ip = _normalize_ip(request.headers.get("x-real-client-ip", "")) or peer
        with self._lock:
            session = self._tokens.get(request.cookies.get(MEMBER_SESSION_COOKIE, ""))
        if session and session[2] > time.monotonic():
            member = self.accounts.get_account(session[0])
            if member and member.enabled and member.updated_at == session[1]:
                return ActorContext(team_id=member.team_id, account_id=member.id,
                                    membership_version=member.updated_at, role=member.role,
                                    is_admin=member.role == "admin", client_ip=ip,
                                    operator_name=member.display_name, username=member.username,
                                    authenticated_member=True)
        return ActorContext(role="member", is_admin=False, client_ip=ip, operator_name="")


def extract_actor(request: Request, accounts: AccountStore | None = None) -> ActorContext:
    return request.state.actor


class AuditStore:
    _lock = RLock()

    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.getenv("SCRIPTGEN_AUDIT_PATH") or ".local_data/audit_logs.json")

    def _read(self) -> list[AuditLogRecord]:
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8-sig").strip()
        if not text:
            return []
        return [AuditLogRecord.model_validate(item) for item in json.loads(text)]

    def record(self, actor: ActorContext, action: AuditAction, **fields) -> AuditLogRecord:
        now = datetime.now().astimezone()
        # 只允许业务计量字段入库，拒绝正文、标题、选题、修改指令和模型错误原文。
        fields = {k: v for k, v in fields.items() if k in {
            "architecture_id", "elapsed_seconds", "input_tokens", "output_tokens",
            "thoughts_tokens", "cost_usd", "cost_cny", "status",
        }}
        record = AuditLogRecord(id=uuid4().hex, timestamp=now.isoformat(),
                                team_id=actor.team_id, account_id=actor.account_id,
                                date=now.date().isoformat(), month=now.strftime("%Y-%m"),
                                role=actor.role, client_ip=actor.client_ip,
                                operator_name=actor.operator_name, action=action,
                                action_label=ACTION_LABELS[action], **fields)
        with self._lock:
            records = self._read()
            records.append(record)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            stream = NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False)
            temp = Path(stream.name)
            try:
                with stream:
                    json.dump([r.model_dump() for r in records], stream, ensure_ascii=False)
                for attempt in range(5):
                    try:
                        temp.replace(self.path)
                        break
                    except PermissionError:
                        if attempt == 4:
                            raise
                        time.sleep(0.02 * (attempt + 1))
            finally:
                temp.unlink(missing_ok=True)
        return record

    def list_records(self) -> list[AuditLogRecord]:
        with self._lock:
            return sorted(self._read(), key=lambda record: record.timestamp, reverse=True)

    def get_record(self, record_id: str) -> AuditLogRecord | None:
        with self._lock:
            return next((r for r in self._read() if r.id == record_id), None)

    def query(self, date_from: str | None = None, date_to: str | None = None,
              operator: str | None = None, action: str | None = None, limit: int = 200) -> dict:
        records = self.list_records()
        today = datetime.now().date().isoformat()
        filtered = [r for r in records if (not date_from or r.date >= date_from)
                    and (not date_to or r.date <= date_to)
                    and (not operator or r.operator_name == operator or r.client_ip == operator)
                    and (not action or r.action == action)]
        summary = {}
        for key, group in (("today", [r for r in records if r.date == today]),
                           ("month", [r for r in records if r.month == today[:7]]),
                           ("filtered", filtered)):
            summary[f"{key}_count"] = len(group)
            summary[f"{key}_cost_cny"] = round(sum(r.cost_cny for r in group), 4)
            summary[f"{key}_cost_usd"] = round(sum(r.cost_usd for r in group), 6)
        return {"summary": summary,
                "operators": sorted({r.operator_name or r.client_ip for r in records if (r.operator_name or r.client_ip)}),
                "records": [r.model_dump(exclude={"script_body"}) | {"has_content": bool(r.script_body.strip())}
                            for r in filtered[:max(0, limit)]]}
