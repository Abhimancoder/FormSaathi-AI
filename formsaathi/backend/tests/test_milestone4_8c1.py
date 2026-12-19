"""
Milestone 4.8c1 Frontend Authentication Integration & CSRF Bootstrap Tests.

Covers:
  - Registration/Login/Logout UI elements in index.html & /app/app.js under strict CSP.
  - Zero auth_session / csrfToken storage in localStorage/sessionStorage or document.cookie reads.
  - GET /api/auth/me CSRF bootstrap after page reload + no-store headers + no secret leakage.
  - Cross-user CSRF isolation, logout revocation, 401/403/409/429/503 handling, and anonymous compatibility.
"""

import os
import re

from fastapi.testclient import TestClient
import redis

from app.main import app
from app.services import auth_service, profile_service, redis_client, security
from app.services.auth_service import RedisAuthStore
from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter
from app.services.redis_session_store import RedisSessionStore
from tests.test_milestone4_7e1 import FakeRedis


FRONTEND_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
)


def test_frontend_auth_ui_and_strict_csp_compliance(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    csp = r_html.headers.get("Content-Security-Policy", "")
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp

    for elem_id in (
        "open-auth-btn",
        "logout-btn",
        "auth-user-pill",
        "auth-modal",
        "auth-tab-login",
        "auth-tab-register",
        "auth-form",
        "auth-email",
        "auth-password",
        "auth-confirm-password",
        "auth-pw-toggle",
        "auth-feedback",
    ):
        assert f'id="{elem_id}"' in r_html.text

    assert "<style" not in r_html.text.lower()
    assert not re.search(r'\bstyle\s*=\s*["\']', r_html.text)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", r_html.text, re.IGNORECASE)

    r_js = client.get("/app/app.js")
    assert r_js.status_code == 200
    for marker in (
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
        "bootstrapAuthAndProfile",
        "apiFetch",
        "X-CSRF-Token",
        "handleAuthExpired",
    ):
        assert marker in r_js.text

    # Frontend must NEVER read cookies or store auth/CSRF tokens in localStorage/sessionStorage
    assert "document.cookie" not in r_js.text
    assert not re.search(r"\blocalStorage\.(setItem|getItem)\b", r_js.text)
    assert not re.search(r'sessionStorage\.setItem\([^)]*(auth|csrf|password)', r_js.text, re.IGNORECASE)


def test_auth_me_csrf_bootstrap_reload_and_cross_user_isolation():
    c_a = TestClient(app)
    c_b = TestClient(app)

    # Unauthenticated /api/auth/me -> 401
    assert c_a.get("/api/auth/me").status_code == 401

    # Register & login User A
    assert c_a.post("/api/auth/register", json={"email": "reload.a@example.com", "password": "StrongPass#2026"}).status_code == 201
    r_login = c_a.post("/api/auth/login", json={"email": "reload.a@example.com", "password": "StrongPass#2026"})
    assert r_login.status_code == 200
    login_csrf = r_login.json()["csrf_token"]

    # Simulate page reload: JS memory cleared, call /api/auth/me with HttpOnly cookie
    r_me = c_a.get("/api/auth/me")
    assert r_me.status_code == 200
    assert "no-store" in r_me.headers.get("Cache-Control", "").lower()
    me_data = r_me.json()
    assert me_data["email"] == "reload.a@example.com"
    assert me_data["csrf_token"] == login_csrf
    assert "password" not in str(me_data).lower()
    assert r_login.cookies.get("auth_session") not in str(me_data)

    # Register & login User B -> User B gets distinct CSRF token
    assert c_b.post("/api/auth/register", json={"email": "reload.b@example.com", "password": "StrongPass#2026"}).status_code == 201
    c_b.post("/api/auth/login", json={"email": "reload.b@example.com", "password": "StrongPass#2026"})
    csrf_b = c_b.get("/api/auth/me").json()["csrf_token"]
    assert csrf_b != login_csrf

    # User A cannot mutate using User B's CSRF token (403)
    assert c_a.post("/api/profile", json={"personal": {"full_name": "Priya"}}, headers={"X-CSRF-Token": csrf_b}).status_code == 403
    # User A mutating with bootstrapped CSRF token succeeds (200)
    assert c_a.post("/api/profile", json={"personal": {"full_name": "Priya"}}, headers={"X-CSRF-Token": me_data["csrf_token"]}).status_code == 200

    # Logout revokes session -> /api/auth/me returns 401
    assert c_a.post("/api/auth/logout", headers={"X-CSRF-Token": me_data["csrf_token"]}).status_code == 200
    assert c_a.get("/api/auth/me").status_code == 401


def test_auth_error_codes_and_anonymous_compatibility(monkeypatch):
    client = TestClient(app)

    # Validation & duplicate
    assert client.post("/api/auth/register", json={"email": "bad-email", "password": "StrongPass#2026"}).status_code == 400
    assert client.post("/api/auth/register", json={"email": "err.dup@example.com", "password": "short"}).status_code == 400
    assert client.post("/api/auth/register", json={"email": "err.dup@example.com", "password": "StrongPass#2026"}).status_code == 201
    assert client.post("/api/auth/register", json={"email": "err.dup@example.com", "password": "StrongPass#2026"}).status_code == 409

    # Anonymous user can still run profile & form workflows without logging in
    anon = TestClient(app)
    r_p = anon.get("/api/profile")
    assert r_p.status_code == 200
    r_d = anon.post("/api/forms/detect-structure", json={"lines": ["Full Name*: ________"], "filename": "anon.pdf"})
    assert r_d.status_code == 200

    # Login rate limit -> 429
    for _ in range(10):
        client.post("/api/auth/login", json={"email": "err.dup@example.com", "password": "WrongPassword1"})
    assert client.post("/api/auth/login", json={"email": "err.dup@example.com", "password": "WrongPassword1"}).status_code == 429

    # Redis outage in production -> 503
    fake = FakeRedis()
    fake.fail_mode = redis.ConnectionError("redis down")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(redis_client, "get_redis_client", lambda url_override=None: fake)
    monkeypatch.setattr(auth_service, "_redis_auth_store_instance", RedisAuthStore(client_factory=lambda: fake))
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", RedisSessionStore(client_factory=lambda: fake))
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", RedisSlidingWindowRateLimiter(client_factory=lambda: fake))
    assert TestClient(app).post("/api/auth/login", json={"email": "err.dup@example.com", "password": "StrongPass#2026"}).status_code == 503
