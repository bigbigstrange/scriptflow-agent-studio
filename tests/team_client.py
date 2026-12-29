"""测试账号仅写入每个测试显式注入的临时账号库。"""
from fastapi.testclient import TestClient

from app.audit_store import MEMBER_SESSION_COOKIE


def sign_in(client, name="testadmin", role="admin", team="default", display=""):
    accounts = client.app.state.accounts
    assert ".local_data" not in accounts.path.parts
    if not any(m.username == name for m in accounts.list_accounts()):
        accounts.create_account(name, display or name, "test-password", role=role, team_id=team)
    result = client.post("/api/auth/member-login", json={"username": name, "password": "test-password"})
    assert result.status_code == 200
    return result.json()


def login_headers(app, name, role="member", display=""):
    client = TestClient(app)
    sign_in(client, name, role, display=display)
    return {"Cookie": MEMBER_SESSION_COOKIE + "=" + client.cookies[MEMBER_SESSION_COOKIE]}


class SignedClient(TestClient):
    def __init__(self, app, **kwargs):
        super().__init__(app, **kwargs)
        sign_in(self)
