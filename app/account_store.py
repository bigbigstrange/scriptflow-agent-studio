"""本地成员账号存储。"""

import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

AccountRole = Literal["admin", "member"]


class MemberAccountPublic(BaseModel):
    id: str
    team_id: str = Field(default="", pattern=r"^[a-z0-9_-]{0,64}$")
    username: str
    display_name: str
    role: AccountRole = "member"
    enabled: bool = True
    created_at: str
    updated_at: str


class MemberAccount(MemberAccountPublic):
    password_hash: str

    def public(self) -> MemberAccountPublic:
        # 旧账号没有团队凭据，进入各自独立的待认领空间。不会自动获取任何旧资料。
        result = MemberAccountPublic(**self.model_dump(exclude={"password_hash"}))
        if not result.team_id:
            result.team_id = "pending-" + self.id
        return result


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 120_000)
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, salt, digest = stored_hash.split("$")
        if algorithm != "pbkdf2_sha256" or len(salt) != 32 or len(digest) != 64:
            return False
        expected = bytes.fromhex(digest)
        salt_bytes = bytes.fromhex(salt)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 120_000)
    return hmac.compare_digest(actual, expected)


class AccountStore:
    _lock = RLock()

    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.getenv("SCRIPTGEN_ACCOUNTS_PATH") or ".local_data/member_accounts.json")

    def _read(self) -> list[MemberAccount]:
        if not self.path.exists():
            return []
        data = self.path.read_text(encoding="utf-8-sig").strip()
        return [MemberAccount.model_validate(item) for item in json.loads(data)] if data else []

    def _write(self, records: list[MemberAccount]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                json.dump([record.model_dump() for record in records], stream, ensure_ascii=False)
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

    @staticmethod
    def _username(value: str, records: list[MemberAccount], account_id: str | None = None) -> str:
        name = value.strip()
        if not 2 <= len(name) <= 32:
            raise ValueError("用户名长度须为 2 至 32 个字符")
        if any(r.id != account_id and r.username.casefold() == name.casefold() for r in records):
            raise ValueError("用户名已存在")
        return name

    @staticmethod
    def _display_name(value: str) -> str:
        name = value.strip()
        if not 1 <= len(name) <= 32:
            raise ValueError("姓名长度须为 1 至 32 个字符")
        return name

    @staticmethod
    def _password_hash(password: str) -> str:
        if len(password) < 4:
            raise ValueError("密码至少需要 4 个字符")
        return hash_password(password)

    def has_accounts(self) -> bool:
        with self._lock:
            return bool(self._read())

    def list_accounts(self) -> list[MemberAccountPublic]:
        with self._lock:
            records = sorted(self._read(), key=lambda record: record.created_at, reverse=True)
            return [record.public() for record in records]

    def get_account(self, account_id: str) -> MemberAccountPublic | None:
        with self._lock:
            return next((r.public() for r in self._read() if r.id == account_id), None)

    def create_account(self, username: str, display_name: str, password: str,
                       enabled: bool = True, role: AccountRole = "member", *, team_id: str = "default") -> MemberAccountPublic:
        with self._lock:
            records = self._read()
            now = datetime.now(timezone.utc).isoformat()
            account = MemberAccount(
                id=uuid4().hex, team_id=team_id, username=self._username(username, records),
                display_name=self._display_name(display_name), password_hash=self._password_hash(password),
                enabled=enabled, role=role, created_at=now, updated_at=now,
            )
            records.append(account)
            self._write(records)
            return account.public()

    def update_account(self, account_id: str, username: str | None = None,
                       display_name: str | None = None, password: str | None = None,
                       enabled: bool | None = None, role: AccountRole | None = None) -> MemberAccountPublic:
        with self._lock:
            records = self._read()
            account = next((r for r in records if r.id == account_id), None)
            if account is None:
                raise KeyError(account_id)
            if username is not None:
                account.username = self._username(username, records, account_id)
            if display_name is not None:
                account.display_name = self._display_name(display_name)
            if password:
                account.password_hash = self._password_hash(password)
            if enabled is not None:
                account.enabled = enabled
            if role is not None:
                if role not in ("admin", "member"):
                    raise ValueError("无效的账号角色")
                account.role = role
            previous = datetime.fromisoformat(account.updated_at)
            account.updated_at = max(datetime.now(timezone.utc), previous + timedelta(microseconds=1)).isoformat()
            self._write(records)
            return account.public()

    def delete_account(self, account_id: str) -> MemberAccountPublic | None:
        with self._lock:
            records = self._read()
            for index, account in enumerate(records):
                if account.id == account_id:
                    del records[index]
                    self._write(records)
                    return account.public()
            return None

    def authenticate(self, username: str, password: str) -> MemberAccountPublic | None:
        name = username.strip().casefold()
        with self._lock:
            account = next((r for r in self._read() if r.enabled and r.username.casefold() == name), None)
            if account and verify_password(password, account.password_hash):
                return account.public()
            return None
