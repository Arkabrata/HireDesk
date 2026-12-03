import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ADMIN_EMAIL, ADMIN_PW = "admin@example.com", "admin"


def app_client():
    s = Settings(use_fake_connectors=True, dev_header_auth=False, admin_email=ADMIN_EMAIL, admin_password=ADMIN_PW)
    return TestClient(create_app(s), follow_redirects=False)


def sign_in(c, email=ADMIN_EMAIL, pw=ADMIN_PW):
    return c.post("/auth/login", json={"email": email, "password": pw})


def test_console_needs_sign_in_and_login_page_is_served():
    c = app_client()
    assert c.get("/console").status_code == 307 and c.get("/console").headers["location"] == "/login"
    assert "Sign in" in c.get("/login").text
    assert c.get("/hr/system").status_code == 401


def test_admin_signs_in_with_a_secure_cookie_and_signs_out():
    c = app_client()
    assert sign_in(c, pw="wrong").status_code == 401
    r = sign_in(c, email="ADMIN@example.com ")
    assert r.status_code == 200 and r.json()["user"]["role"] == "hr_admin"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/console").status_code == 200
    assert c.get("/auth/me").json()["user"]["email"] == ADMIN_EMAIL
    c.post("/auth/logout")
    assert c.get("/auth/me").status_code == 401


def test_headers_are_ignored_when_dev_header_auth_is_off():
    c = app_client()
    assert c.get("/hr/settings/users", headers={"X-User-Id": "x", "X-User-Role": "hr_admin"}).status_code == 401


def test_repeated_wrong_passwords_are_throttled():
    c = app_client()
    for _ in range(5):
        assert sign_in(c, pw="nope").status_code == 401
    assert sign_in(c).status_code == 429  # even the right password waits out the window


def test_passwords_are_stored_hashed():
    c = app_client()
    stored = json.dumps(c.app.state.users.data)
    assert '"admin"' not in stored.replace('"name": "Admin"', "") and "scrypt$" in stored


def test_admin_manages_users_and_roles_apply():
    c = app_client()
    sign_in(c)
    assert c.post("/hr/settings/users", json={"email": "rec@example.com", "role": "recruiter", "password": "short"}).status_code == 400
    u = c.post("/hr/settings/users", json={"email": "Rec@Example.com", "name": "Riya", "role": "recruiter", "password": "temp-pass-123"}).json()
    assert u["email"] == "rec@example.com" and u["must_change_password"] is True

    rec = TestClient(c.app, follow_redirects=False)
    assert sign_in(rec, "rec@example.com", "temp-pass-123").status_code == 200
    assert rec.get("/auth/me").json()["user"]["must_change_password"] is True
    assert rec.get("/hr/settings/users").status_code == 403
    assert rec.post("/auth/password", json={"current": "bad", "new": "brand-new-pass"}).status_code == 400
    assert rec.post("/auth/password", json={"current": "temp-pass-123", "new": "password"}).status_code == 400  # too common
    assert rec.post("/auth/password", json={"current": "temp-pass-123", "new": "brand-new-pass"}).status_code == 200
    assert rec.get("/auth/me").json()["user"]["must_change_password"] is False

    # recruiters can't approve publishing; promote, then deactivate (which signs them out)
    c.patch("/hr/settings/users/rec@example.com", json={"role": "store_manager"})
    assert rec.get("/auth/me").json()["user"]["role"] == "store_manager"
    c.patch("/hr/settings/users/rec@example.com", json={"active": False})
    assert rec.get("/auth/me").status_code == 401
    assert sign_in(TestClient(c.app), "rec@example.com", "brand-new-pass").status_code == 401


def test_there_is_always_an_active_hr_admin():
    c = app_client()
    sign_in(c)
    r = c.patch(f"/hr/settings/users/{ADMIN_EMAIL}", json={"role": "recruiter"})
    assert r.status_code == 400 and "at least one active HR admin" in r.json()["detail"]
    assert c.app.state.users.get(ADMIN_EMAIL)["role"] == "hr_admin"  # nothing changed
    assert c.patch(f"/hr/settings/users/{ADMIN_EMAIL}", json={"active": False}).status_code == 400
    assert c.get("/auth/me").json()["user"]["role"] == "hr_admin"
