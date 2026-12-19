"""
Milestone 4.7b Automated Security & Regression Test Suite.

Covers:
  - Environment-driven Secure session cookies (dev HTTP vs prod HTTPS).
  - HTTP security headers middleware (CSP, XFO, nosniff, Referrer-Policy, HSTS).
  - Global safe exception handler (no tracebacks, paths, or secrets leaked).
  - Bounded sliding-window rate limiter (IP/session limits, Retry-After, proxy spoofing, expiry, concurrency).
  - Heavy-operation concurrency guard.
  - Regression & privacy preservation (Aadhaar masking, session isolation, Phase 4 workflow).
"""

from concurrent.futures import ThreadPoolExecutor
import io

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

from app.main import app
from app.services.profile_service import session_store
from app.services.security import HeavyOperationGuard, SlidingWindowRateLimiter, rate_limiter


def _make_png_bytes(text: str = "Name: Rahul Sharma") -> bytes:
    img = Image.new("RGB", (600, 160), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 60), text, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Cookie Security Tests
# ---------------------------------------------------------------------------

def test_cookie_local_dev_http_omits_secure_keeps_httponly_samesite(monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("SECURE_COOKIES", "false")
    client = TestClient(app)
    resp = client.get("/api/profile")
    assert resp.status_code == 200
    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "session_id=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "; secure" not in set_cookie


def test_cookie_secure_true_sets_secure_flag(monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("SECURE_COOKIES", "true")
    client = TestClient(app)
    resp = client.get("/api/profile")
    assert resp.status_code == 200
    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "session_id=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "secure" in set_cookie


def test_cookie_production_enforces_secure_even_if_missing_or_false(monkeypatch):
    from tests.test_milestone4_7e1 import FakeRedis
    from app.services import profile_service, security
    from app.services.redis_session_store import RedisSessionStore
    from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter

    fake = FakeRedis()
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", RedisSessionStore(client_factory=lambda: fake))
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", RedisSlidingWindowRateLimiter(client_factory=lambda: fake))
    monkeypatch.delenv("SECURE_COOKIES", raising=False)
    client = TestClient(app)
    resp1 = client.get("/api/profile")
    assert "secure" in resp1.headers.get("set-cookie", "").lower()

    monkeypatch.setenv("SECURE_COOKIES", "false")
    resp2 = client.get("/api/profile")
    assert "secure" in resp2.headers.get("set-cookie", "").lower()


# ---------------------------------------------------------------------------
# 2. HTTP Security Headers Tests
# ---------------------------------------------------------------------------

def test_security_headers_on_frontend_health_api_and_404(monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("SECURE_COOKIES", "false")
    client = TestClient(app)

    for path in ("/", "/api/health", "/api/profile", "/api/nonexistent-route-404"):
        resp = client.get(path)
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        assert resp.headers.get("Content-Security-Policy") == "frame-ancestors 'none'"
        assert "Strict-Transport-Security" not in resp.headers


def test_hsts_only_enabled_in_production_https(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert "max-age=31536000" in resp.headers.get("Strict-Transport-Security", "")
    assert "frame-ancestors 'none'" in resp.headers.get("Content-Security-Policy", "")


# ---------------------------------------------------------------------------
# 3. Global Safe Exception Handling Tests
# ---------------------------------------------------------------------------

def test_global_exception_handler_hides_traceback_paths_and_secrets(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError(
            "FATAL C:\\secret\\path\\db.py GROQ_API_KEY=gsk_fake_secret_123 aadhaar=987654321098"
        )

    monkeypatch.setattr(session_store, "get_or_create_session", _boom)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/profile")
    assert resp.status_code == 500
    body = resp.json()
    assert "error_id" in body
    assert body["detail"] == "An internal server error occurred. Please try again later."
    raw = resp.text
    assert "Traceback" not in raw
    assert "gsk_fake_secret_123" not in raw
    assert "987654321098" not in raw
    assert "secret\\path" not in raw
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"


def test_existing_http_error_contracts_preserved():
    client = TestClient(app)
    r_400 = client.post("/api/chat", json={"message": "   "})
    assert r_400.status_code == 400
    r_422 = client.post("/api/chat", json={})
    assert r_422.status_code == 422
    r_404 = client.get("/api/forms/draft/download/nonexistent-id")
    assert r_404.status_code == 404


# ---------------------------------------------------------------------------
# 4. Rate Limiting & Resource Protection Tests
# ---------------------------------------------------------------------------

def test_rate_limiter_threshold_retry_after_and_health_exempt(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("FORM_ANALYSIS_RATE_LIMIT", "2")
    monkeypatch.setenv("SESSION_RATE_LIMIT", "10")
    client = TestClient(app)

    payload = {"lines": ["Full Name*: ________"], "filename": "form.pdf"}
    r1 = client.post("/api/forms/detect-structure", json=payload)
    r2 = client.post("/api/forms/detect-structure", json=payload)
    r3 = client.post("/api/forms/detect-structure", json=payload)

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert "Too many requests" in r3.json()["detail"]

    # Health endpoint must remain unthrottled
    for _ in range(5):
        assert client.get("/api/health").status_code == 200


def test_rate_limiter_trusted_proxy_and_spoofing_protection(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("FORM_ANALYSIS_RATE_LIMIT", "1")
    monkeypatch.setenv("SESSION_RATE_LIMIT", "10")
    client = TestClient(app)
    payload = {"lines": ["Full Name*: ________"], "filename": "form.pdf"}

    # Untrusted proxy: spoofing X-Forwarded-For must NOT bypass IP limit
    monkeypatch.setenv("TRUSTED_PROXY", "false")
    assert client.post(
        "/api/forms/detect-structure",
        json=payload,
        headers={"X-Forwarded-For": "203.0.113.10"},
    ).status_code == 200
    assert client.post(
        "/api/forms/detect-structure",
        json=payload,
        headers={"X-Forwarded-For": "203.0.113.11"},
    ).status_code == 429

    # Trusted proxy: distinct valid IPs get isolated buckets
    rate_limiter.reset()
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    assert client.post(
        "/api/forms/detect-structure",
        json=payload,
        headers={"X-Forwarded-For": "203.0.113.10"},
    ).status_code == 200
    assert client.post(
        "/api/forms/detect-structure",
        json=payload,
        headers={"X-Forwarded-For": "203.0.113.11"},
    ).status_code == 200


def test_rate_limiter_session_limit_and_window_expiry(monkeypatch):
    now = [1000.0]
    limiter = SlidingWindowRateLimiter(window_seconds=600, max_buckets=100, clock=lambda: now[0])
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    monkeypatch.setenv("FORM_ANALYSIS_RATE_LIMIT", "10")
    monkeypatch.setenv("SESSION_RATE_LIMIT", "2")

    class _DummyReq:
        def __init__(self, ip: str):
            self.headers = {"X-Forwarded-For": ip}
            self.client = None

    # Same session across different IPs hits SESSION_RATE_LIMIT=2
    limiter.enforce("form_analysis", _DummyReq("198.51.100.1"), session_id="sess_abc")
    limiter.enforce("form_analysis", _DummyReq("198.51.100.2"), session_id="sess_abc")
    with pytest.raises(Exception) as exc_info:
        limiter.enforce("form_analysis", _DummyReq("198.51.100.3"), session_id="sess_abc")
    assert getattr(exc_info.value, "status_code", None) == 429

    # Advance clock past 600s window -> allowed again
    now[0] += 601.0
    headers = limiter.enforce("form_analysis", _DummyReq("198.51.100.3"), session_id="sess_abc")
    assert headers["X-RateLimit-Limit"] == "10"


def test_rate_limiter_concurrent_requests_cannot_bypass(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("FORM_ANALYSIS_RATE_LIMIT", "3")
    monkeypatch.setenv("SESSION_RATE_LIMIT", "10")
    client = TestClient(app)
    payload = {"lines": ["Full Name*: ________"], "filename": "form.pdf"}

    def _call(_):
        return client.post("/api/forms/detect-structure", json=payload).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(_call, range(8)))

    assert codes.count(200) == 3
    assert codes.count(429) == 5


def test_heavy_operation_guard_saturation_and_release(monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_HEAVY_REQUESTS", "1")
    with HeavyOperationGuard():
        with pytest.raises(Exception) as exc_info:
            with HeavyOperationGuard():
                pass
        assert getattr(exc_info.value, "status_code", None) == 429

    # Released cleanly after outer block exits
    with HeavyOperationGuard():
        pass


# ---------------------------------------------------------------------------
# 5. Regression & Privacy Preservation Tests
# ---------------------------------------------------------------------------

def test_phase4_workflow_and_aadhaar_masking_remain_intact(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    client = TestClient(app)

    r_prof = client.get("/api/profile")
    assert r_prof.status_code == 200
    sid = r_prof.json()["session_id"]
    headers = {"X-Session-ID": sid}

    sess = session_store.get_session(sid)
    sess.profile.personal.full_name = "Priya Verma"
    sess.profile.identity.aadhaar_number = "987654321098"
    sess.verified_fields.add("personal.full_name")

    r_det = client.post(
        "/api/forms/detect-structure",
        json={"lines": ["Full Name*: ________", "Aadhaar Number*: ________"], "filename": "form.pdf"},
        headers=headers,
    )
    assert r_det.status_code == 200
    assert "987654321098" not in r_det.text
    assert "XXXX-XXXX-1098" in r_det.text

    # Upload still works
    r_up = client.post(
        "/api/upload",
        files={"file": ("doc.png", _make_png_bytes(), "image/png")},
        headers=headers,
    )
    assert r_up.status_code == 200
