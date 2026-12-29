import shutil
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from team_client import sign_in

from app.server import create_app


MEMBERS = "/api/admin/members"
LOGIN = "/api/auth/member-login"
MEMBER_IP = "192.168.61.88"


@pytest.fixture
def clients():
    root = Path(".bridge_runs/test_member_accounts") / uuid4().hex
    root.mkdir(parents=True)
    try:
        app = create_app(root / "history.json", root / "kb", root / "audit.json", root / "accounts.json")
        with TestClient(app) as admin, TestClient(app, client=(MEMBER_IP, 41001)) as member:
            sign_in(admin)
            yield admin, member
    finally:
        shutil.rmtree(root)


def checked(response, status=200):
    assert response.status_code == status, response.text
    assert "password_hash" not in response.text
    return response.json()


def test_admin_member_crud_and_member_403_guard(clients):
    admin, member = clients
    payload = {"username": "  Writer  ", "password": "pass-123"}
    created = checked(admin.post(MEMBERS, json=payload))
    assert created["username"] == created["display_name"] == "Writer"
    assert created["enabled"] is True
    path = f"{MEMBERS}/{created['id']}"
    assert [x for x in checked(admin.get(MEMBERS))["members"] if x["username"] != "testadmin"] == [created]
    checked(admin.post(MEMBERS, json={**payload, "username": "writer"}), 400)

    checked(member.post(LOGIN, json=payload))
    for response in (member.get(MEMBERS), member.post(MEMBERS, json=payload),
                     member.put(path, json={"enabled": False}), member.delete(path)):
        assert checked(response, 403)["detail"] == "仅管理员可管理成员账号"
    assert [x for x in checked(admin.get(MEMBERS))["members"] if x["username"] != "testadmin"] == [created]

    updated = checked(admin.put(path, json={"display_name": " 林老师 ", "password": "new-pass"}))
    assert updated["display_name"] == "林老师"
    assert updated["updated_at"] > created["updated_at"]
    for enabled in (False, True):
        assert checked(admin.put(path, json={"enabled": enabled}))["enabled"] is enabled
    assert checked(admin.delete(path)) == {"deleted": True, "id": created["id"]}
    assert [x for x in checked(admin.get(MEMBERS))["members"] if x["username"] != "testadmin"] == []
    checked(admin.put(path, json={"enabled": True}), 404)
    checked(admin.delete(path), 404)


def test_member_login_audit_binding_and_invalidation_on_password_reset_or_disable(clients):
    admin, member = clients
    credentials = {"username": "editor", "password": "first-password"}
    name = "林晓"
    assert checked(member.get("/api/health"))["member_login_required"] is True
    created = checked(admin.post(MEMBERS, json={**credentials, "display_name": name}))
    path = f"{MEMBERS}/{created['id']}"
    assert checked(member.get("/api/health"))["member_login_required"] is True
    denied = checked(member.post(LOGIN, json={**credentials, "password": "wrong"}), 401)
    assert denied["detail"] == "账号或密码错误，或账号已停用"
    login = member.post(LOGIN, json={**credentials, "username": " EDITOR "})
    assert checked(login)["authenticated_member"] is True
    assert login.cookies.get("link_workspace_session_v2")
    assert any(header.startswith("link_workspace_session_v2=") and "httponly" in header.lower()
               for header in login.headers.get_list("set-cookie"))

    member.headers.update({"X-Operator-Name": "different-name"})
    for endpoint in ("/api/health", "/api/auth/me"):
        actor = checked(member.get(endpoint))
        assert actor["authenticated_member"] is True and actor["member_login_required"] is True
        assert (actor["username"], actor["operator_name"]) == ("editor", name)
    checked(member.post("/api/history", json={"id": "member-draft", "title": "成员初稿"}))
    record, = checked(admin.get("/api/audit/logs", params={"action": "save_script"}))["records"]
    assert (record["operator_name"], record["client_ip"], record["role"]) == (name, MEMBER_IP, "member")

    checked(admin.put(path, json={"password": "second-password"}))
    assert checked(member.get("/api/health"))["authenticated_member"] is False
    checked(member.post(LOGIN, json=credentials), 401)
    credentials["password"] = "second-password"
    checked(member.post(LOGIN, json=credentials))
    assert checked(member.get("/api/health"))["authenticated_member"] is True

    checked(admin.put(path, json={"enabled": False}))
    assert checked(member.get("/api/health"))["authenticated_member"] is False
    checked(member.post(LOGIN, json=credentials), 401)
    checked(admin.put(path, json={"enabled": True}))
    assert checked(member.get("/api/health"))["authenticated_member"] is False
    checked(member.post(LOGIN, json=credentials))
    assert checked(member.get("/api/health"))["authenticated_member"] is True
    checked(admin.delete(path))
    assert checked(member.get("/api/health"))["authenticated_member"] is False


def test_promote_member_to_admin_and_demote_invalidates_session(clients):
    admin, member = clients
    credentials = {"username": "zhoutao", "password": "member-pass"}
    created = checked(admin.post(MEMBERS, json={**credentials, "display_name": "周涛"}))
    assert created["role"] == "member"
    path = f"{MEMBERS}/{created['id']}"
    assert checked(admin.put(path, json={"role": "admin"}))["role"] == "admin"
    login = checked(member.post(LOGIN, json=credentials))
    assert login["role"] == "admin" and login["is_admin"] is True
    checked(member.get("/api/audit/logs"))
    checked(member.get(MEMBERS))

    assert checked(admin.put(path, json={"role": "member"}))["role"] == "member"
    assert checked(member.get("/api/health"))["authenticated_member"] is False
    checked(member.get("/api/audit/logs"), 401)
    checked(member.get(MEMBERS), 401)
    login = checked(member.post(LOGIN, json=credentials))
    assert login["role"] == "member" and login["is_admin"] is False
    checked(member.get("/api/audit/logs"), 403)
    checked(member.get(MEMBERS), 403)
