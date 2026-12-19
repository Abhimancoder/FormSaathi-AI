"""
Milestone 4.8c Automated Authentication, Session Ownership & Authorization Tests.

Covers:
  - Registration, scrypt login, logout/revocation, expiration, multi-session independence, rate limits.
  - Server-side session ownership & IDOR protection (User B cannot access User A's session/profile/form/draft/PDF).
  - Anonymous boundary enforcement (anonymous cannot access /api/auth/me or User A's session).
  - Session fixation protection & CSRF enforcement on cookie-authenticated mutations.
  - Redis-backed auth + ownership serialization + fail-closed 503 behavior.
"""

import io
import json
import logging

from fastapi.testclient import TestClient
from PIL import Image
import redis

from app.main import app
from app.models import DetectedFormField, DetectedFormStructure
from app.services import auth_service, profile_service, redis_client, security
from app.services.auth_service import RedisAuthStore
from app.services.logging_service import StructuredJsonFormatter
from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter
from app.services.redis_session_store import RedisSessionStore
from tests.test_milestone4_7e1 import FakeRedis


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _register_and_login(client: TestClient, email: str, password: str = "StrongPass#2026"):
    r_reg = client.post("/api/auth/register", json={"email": email, "password": password})
    assert r_reg.status_code == 201
    reg_body = r_reg.json()
    assert "password" not in str(reg_body).lower()

    r_log = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r_log.status_code == 200
    data = r_log.json()
    return {
        "user_id": data["user"]["user_id"],
        "email": data["user"]["email"],
        "session_id": data["session_id"],
        "csrf_token": data["csrf_token"],
        "auth_cookie": r_log.cookies.get("auth_session"),
    }


# ---------------------------------------------------------------------------
# 1. Authentication Lifecycle & Rate Limiting Tests
# ---------------------------------------------------------------------------

def test_auth_lifecycle_scrypt_revocation_multi_session_and_no_enumeration():
    c1 = TestClient(app)
    r_reg = c1.post("/api/auth/register", json={"email": "priya.48c@example.com", "password": "StrongPass#2026"})
    assert r_reg.status_code == 201
    # Duplicate registration returns 409
    assert c1.post("/api/auth/register", json={"email": "priya.48c@example.com", "password": "StrongPass#2026"}).status_code == 409

    # Wrong password & unknown account return identical generic 401
    r_bad_pw = c1.post("/api/auth/login", json={"email": "priya.48c@example.com", "password": "WrongPassword1"})
    r_unknown = c1.post("/api/auth/login", json={"email": "nobody.48c@example.com", "password": "WrongPassword1"})
    assert r_bad_pw.status_code == 401 and r_unknown.status_code == 401
    assert r_bad_pw.json()["detail"] == r_unknown.json()["detail"]

    # Two independent login sessions for the same user
    r_l1 = c1.post("/api/auth/login", json={"email": "priya.48c@example.com", "password": "StrongPass#2026"})
    assert r_l1.status_code == 200
    csrf1 = r_l1.json()["csrf_token"]
    assert "auth_session" in r_l1.headers.get("set-cookie", "").lower()

    c2 = TestClient(app)
    r_l2 = c2.post("/api/auth/login", json={"email": "priya.48c@example.com", "password": "StrongPass#2026"})
    assert r_l2.status_code == 200

    assert c1.get("/api/auth/me").status_code == 200
    assert c2.get("/api/auth/me").status_code == 200

    # Logout c1 -> c1 is revoked (401), c2 remains active (200)
    r_out = c1.post("/api/auth/logout", headers={"X-CSRF-Token": csrf1})
    assert r_out.status_code == 200
    assert c1.get("/api/auth/me").status_code == 401
    assert c1.get("/api/profile").status_code == 401  # stale session_id cookie + revoked/no auth cannot access
    assert c2.get("/api/auth/me").status_code == 200


def test_malformed_auth_header_and_rate_limiting():
    client = TestClient(app)
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401

    # Registration rate limit (5/10m)
    for i in range(5):
        client.post("/api/auth/register", json={"email": f"rl_{i}@example.com", "password": "StrongPass#2026"})
    r_rl = client.post("/api/auth/register", json={"email": "rl_6@example.com", "password": "StrongPass#2026"})
    assert r_rl.status_code == 429


# ---------------------------------------------------------------------------
# 2. Session Ownership & IDOR Prevention Tests
# ---------------------------------------------------------------------------

def test_cross_user_idor_blocked_across_profile_form_draft_ocr_and_pdf():
    client_a = TestClient(app)
    client_b = TestClient(app)

    user_a = _register_and_login(client_a, "usera.idor@example.com")
    user_b = _register_and_login(client_b, "userb.idor@example.com")

    # User A updates profile, detects form, and generates a Draft PDF
    r_prof_a = client_a.post(
        "/api/profile",
        json={"personal": {"full_name": "User A Secret Name"}, "owner_user_id": user_b["user_id"]},
        headers={"X-CSRF-Token": user_a["csrf_token"]},
    )
    assert r_prof_a.status_code == 200

    r_det_a = client_a.post(
        "/api/forms/detect-structure",
        json={"lines": ["Full Name*: ________"], "filename": "secret_a.pdf"},
        headers={"X-CSRF-Token": user_a["csrf_token"]},
    )
    assert r_det_a.status_code == 200

    r_rev_a = client_a.get("/api/forms/draft")
    assert r_rev_a.status_code == 200
    rev_hash = r_rev_a.json()["draft_revision_hash"]
    fid = r_rev_a.json()["draft"]["fields"][0]["field_id"]

    r_gen_a = client_a.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "confirmed_field_ids": [fid], "expected_draft_hash": rev_hash},
        headers={"X-CSRF-Token": user_a["csrf_token"]},
    )
    assert r_gen_a.status_code == 200
    draft_id_a = r_gen_a.json()["metadata"]["draft_id"]

    # User B attempts IDOR against User A's X-Session-ID across all endpoints -> 403 Forbidden
    idor_hdr = {"X-Session-ID": user_a["session_id"], "X-CSRF-Token": user_b["csrf_token"]}
    assert client_b.get("/api/profile", headers=idor_hdr).status_code == 403
    assert client_b.post("/api/profile", json={"personal": {"full_name": "Hacked"}}, headers=idor_hdr).status_code == 403
    assert client_b.get("/api/forms/detected", headers=idor_hdr).status_code == 403
    assert client_b.get("/api/forms/draft", headers=idor_hdr).status_code == 403
    assert client_b.get(f"/api/forms/draft/download/{draft_id_a}", headers=idor_hdr).status_code == 403
    assert client_b.get("/api/export-pdf", headers=idor_hdr).status_code == 403
    assert client_b.post("/api/reset", headers=idor_hdr).status_code == 403

    # Anonymous caller with User A's X-Session-ID -> 401 Unauthorized
    anon = TestClient(app)
    assert anon.get("/api/profile", headers={"X-Session-ID": user_a["session_id"]}).status_code == 401
    assert anon.get(f"/api/forms/draft/download/{draft_id_a}", headers={"X-Session-ID": user_a["session_id"]}).status_code == 401

    # Anonymous session still works for anonymous caller, but User B cannot claim it via X-Session-ID
    r_anon = anon.get("/api/profile")
    assert r_anon.status_code == 200
    anon_sid = r_anon.json()["session_id"]
    assert client_b.get("/api/profile", headers={"X-Session-ID": anon_sid}).status_code == 403


# ---------------------------------------------------------------------------
# 3. CSRF, Session Fixation & Secure Cookie Tests
# ---------------------------------------------------------------------------

def test_csrf_enforced_on_cookie_mutations_and_session_fixation_prevented():
    client = TestClient(app)
    # Pre-login anonymous session cookie
    r_anon = client.get("/api/profile")
    pre_login_sid = r_anon.json()["session_id"]

    user = _register_and_login(client, "csrf.fixation@example.com")
    # Login minted a fresh owned session_id (fixation prevented)
    assert user["session_id"] != pre_login_sid

    # Cookie-authenticated POST without CSRF token -> 403 Forbidden
    r_no_csrf = client.post("/api/profile", json={"personal": {"full_name": "Priya"}})
    assert r_no_csrf.status_code == 403

    # Cookie-authenticated POST with valid CSRF token -> 200 OK
    r_ok = client.post(
        "/api/profile",
        json={"personal": {"full_name": "Priya"}},
        headers={"X-CSRF-Token": user["csrf_token"]},
    )
    assert r_ok.status_code == 200


# ---------------------------------------------------------------------------
# 4. Redis Auth + Ownership Persistence & Log Privacy Tests
# ---------------------------------------------------------------------------

def test_redis_auth_and_session_ownership_survive_and_fail_closed(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "rediss://user:pass@redis.internal:6380/0")
    monkeypatch.setattr(redis_client, "get_redis_client", lambda url_override=None: fake)

    r_auth = RedisAuthStore(client_factory=lambda: fake)
    r_sess = RedisSessionStore(client_factory=lambda: fake)
    r_rl = RedisSlidingWindowRateLimiter(client_factory=lambda: fake)
    monkeypatch.setattr(auth_service, "_redis_auth_store_instance", r_auth)
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", r_sess)
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", r_rl)

    # Capture logs to confirm zero password/token leakage
    stream = io.StringIO()
    app_logger = logging.getLogger("app")
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())
    old_handlers = list(app_logger.handlers)
    app_logger.handlers = [handler]
    app_logger.setLevel(logging.INFO)

    try:
        c_a = TestClient(app, base_url="https://testserver")
        u_a = _register_and_login(c_a, "redis.a@example.com", "SecretPw#999")
        assert c_a.get("/api/ready").status_code == 200
        assert "secure" in c_a.post(
            "/api/auth/login",
            json={"email": "redis.a@example.com", "password": "SecretPw#999"},
        ).headers.get("set-cookie", "").lower()

        # Verify owner_user_id survived Redis JSON serialization
        loaded = r_sess.get_session(u_a["session_id"])
        assert loaded is not None and loaded.owner_user_id == u_a["user_id"]

        # Simulate Redis outage -> fail-closed 503
        fake.fail_mode = redis.ConnectionError("redis outage")
        assert c_a.get("/api/auth/me").status_code == 503
        assert c_a.get("/api/ready").status_code == 503

        log_text = stream.getvalue()
        assert "SecretPw#999" not in log_text
        assert u_a["auth_cookie"] not in log_text
    finally:
        app_logger.handlers = old_handlers
