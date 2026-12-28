"""请求身份识别与本地操作审计。"""

import hashlib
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
from urllib.parse import unquote
from uuid import uuid4

from fastapi import Request
from pydantic import BaseModel

from app.account_store import AccountStore, MemberAccountPublic


ADMIN_SESSION_COOKIE = "link_admin_session"
MEMBER_SESSION_COOKIE = "link_member_session"
_MEMBER_SESSION_KEY = (os.getenv("ADMIN_SESSION_SECRET") or secrets.token_hex(32)).encode()
ROLE_OVERRIDE_COOKIE = "link_role_override"
DEFAULT_ADMIN_PASSCODE = "link2026"
LOCAL_ADMIN_OPERATOR_NAME = "管理员（本机）"
HIDDEN_AUDIT_OPERATORS = frozenset({LOCAL_ADMIN_OPERATOR_NAME, "管理员(本机)"})


def is_hidden_audit_operator(operator_name: str | None) -> bool:
    return (operator_name or "").strip() in HIDDEN_AUDIT_OPERATORS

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
    role: Literal["admin", "member"]
    is_admin: bool
    client_ip: str
    operator_name: str
    username: str = ""
    authenticated_member: bool = False


class AuditLogRecord(BaseModel):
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


def _hostname(authority: str) -> str:
    host = authority.strip().lower()
    name, sep, port = host.rpartition(":")
    if sep and port.isdigit() and (host.count(":") == 1 or name.endswith("]")):
        host = name
    return host.removeprefix("[").removesuffix("]")


def get_admin_passcode() -> str:
    return os.getenv("ADMIN_PASSCODE", "").strip() or DEFAULT_ADMIN_PASSCODE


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


def issue_admin_token(passcode: str | None = None) -> str:
    code = get_admin_passcode() if passcode is None else passcode
    key = f"{code}:{os.getenv('ADMIN_SESSION_SECRET', 'link-local-salt')}".encode()
    return hmac.new(key, b"study-abroad-admin-v1", hashlib.sha256).hexdigest()


def verify_admin_passcode(passcode: str) -> bool:
    return hmac.compare_digest(passcode.strip().encode(), get_admin_passcode().encode())


def verify_admin_token(token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(token.encode(), issue_admin_token().encode())


def issue_member_token(account_id: str, updated_at: str) -> str:
    payload = f"member:{account_id}:{updated_at}".encode()
    signature = hmac.new(_MEMBER_SESSION_KEY, payload, hashlib.sha256).hexdigest()
    return f"{account_id}.{signature}"


def verify_member_token(token: str | None, accounts: AccountStore) -> MemberAccountPublic | None:
    account_id, separator, signature = (token or "").partition(".")
    if not account_id or not separator or len(signature) != 64:
        return None
    account = accounts.get_account(account_id)
    if account and account.enabled:
        expected = issue_member_token(account.id, account.updated_at)
        if hmac.compare_digest(token.encode(), expected.encode()):
            return account
    return None


def extract_actor(request: Request, accounts: AccountStore | None = None) -> ActorContext:
    peer_ip = _normalize_ip(request.client.host if request.client else "")
    client_ip = peer_ip
    host = request.headers.get("host", "")
    if peer_ip in {"127.0.0.1", "::1", "testclient"}:
        forwarded_ip = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1]
        client_ip = (_normalize_ip(request.headers.get("x-real-client-ip", ""))
                     or _normalize_ip(forwarded_ip) or peer_ip)
        host = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip() or host
    is_local_admin = (client_ip in {"127.0.0.1", "::1", "localhost", "testclient"}
                      and _hostname(host) in {"localhost", "127.0.0.1", "::1", "testserver", ""})
    api_key = extract_api_key_from_headers(request.headers)
    if verify_mcp_api_key(api_key):
        api_operator = unquote(request.headers.get("x-operator-name", "")).strip()[:32] or "AI员工(API)"
        return ActorContext(
            role="admin",
            is_admin=True,
            client_ip=client_ip,
            operator_name=api_operator,
            username="mcp-admin",
            authenticated_member=True,
        )
    cookie_token = request.cookies.get(ADMIN_SESSION_COOKIE) or request.headers.get("x-admin-token")
    has_valid_admin_session = verify_admin_token(cookie_token)
    member_override = request.cookies.get(ROLE_OVERRIDE_COOKIE) == "member"
    is_admin = has_valid_admin_session or (is_local_admin and not member_override)
    if not is_admin and accounts is not None:
        member = verify_member_token(request.cookies.get(MEMBER_SESSION_COOKIE), accounts)
        if member:
            member_is_admin = member.role == "admin"
            return ActorContext(role="admin" if member_is_admin else "member",
                                is_admin=member_is_admin, client_ip=client_ip,
                                operator_name=member.display_name, username=member.username,
                                authenticated_member=True)
    name = unquote(request.headers.get("x-operator-name", "")).strip()[:32]
    if is_admin and not name:
        name = "管理员（本机）" if is_local_admin else "管理员"
    return ActorContext(role="admin" if is_admin else "member", is_admin=is_admin,
                        client_ip=client_ip, operator_name=name)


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
        record = AuditLogRecord(id=uuid4().hex, timestamp=now.isoformat(),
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
        records = [r for r in self.list_records() if not is_hidden_audit_operator(r.operator_name)]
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
