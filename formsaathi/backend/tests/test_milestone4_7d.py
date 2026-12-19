"""
Milestone 4.7d Automated Security, Logging & Readiness Test Suite.

Covers:
  - Production route restrictions (/docs, /redoc, /openapi.json, /hub, presentation/demo routes).
  - Fail-safe ENV and boolean flag parsing.
  - Structured JSON logging, UTC ISO-8601 timestamps, correlation X-Request-ID, and PII/secret redaction.
  - /api/ready readiness probe (200/503) vs /api/health liveness.
"""

import io
import json
import logging

from fastapi.testclient import TestClient

from app import main as main_mod
from app.main import app
from app.services.logging_service import StructuredJsonFormatter


# ---------------------------------------------------------------------------
# 1. Production Documentation & Demo Route Restriction Tests
# ---------------------------------------------------------------------------

def test_docs_and_openapi_disabled_in_production_and_invalid_env(monkeypatch):
    client = TestClient(app)

    for env_val in ("production", "prod", "invalid_env", "staging"):
        monkeypatch.setenv("ENV", env_val)
        monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
        for path in ("/docs", "/redoc", "/openapi.json"):
            resp = client.get(path, follow_redirects=False)
            assert resp.status_code == 404, f"{path} should be 404 in ENV={env_val}"
            assert "openapi" not in resp.text.lower()


def test_docs_available_in_development_and_respects_override(monkeypatch):
    client = TestClient(app)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)

    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    assert client.get("/openapi.json").status_code == 200

    monkeypatch.setenv("ENABLE_API_DOCS", "false")
    assert client.get("/docs").status_code == 404


def test_demo_and_presentation_routes_blocked_in_production(monkeypatch):
    client = TestClient(app)
    demo_paths = (
        "/hub",
        "/FormSaathi_Presentation.html",
        "/FormSaathi_Presentation.pptx",
        "/FormSaathi_Presentation_Guide.md",
        "/demo_app.html",
        "/class10_marksheet.jpg",
    )

    for env_val in ("production", "unknown_env"):
        monkeypatch.setenv("ENV", env_val)
        monkeypatch.delenv("ENABLE_DEMO_ROUTES", raising=False)
        for p in demo_paths:
            resp = client.get(p, follow_redirects=False)
            assert resp.status_code == 404, f"{p} should be 404 in ENV={env_val}"

    # Core application routes remain functional in production
    from tests.test_milestone4_7e1 import FakeRedis
    from app.services import auth_service, profile_service, redis_client, security
    from app.services.auth_service import RedisAuthStore
    from app.services.redis_session_store import RedisSessionStore
    from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter

    fake = FakeRedis()
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(redis_client, "get_redis_client", lambda url_override=None: fake)
    monkeypatch.setattr(auth_service, "_redis_auth_store_instance", RedisAuthStore(client_factory=lambda: fake))
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", RedisSessionStore(client_factory=lambda: fake))
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", RedisSlidingWindowRateLimiter(client_factory=lambda: fake))
    assert client.get("/").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/ready").status_code == 200
    assert client.get("/api/profile").status_code == 200


def test_demo_routes_available_in_development(monkeypatch):
    client = TestClient(app)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("ENABLE_DEMO_ROUTES", raising=False)
    assert client.get("/hub").status_code == 200


# ---------------------------------------------------------------------------
# 2. Structured JSON Logging & Correlation ID Tests
# ---------------------------------------------------------------------------

def test_structured_json_logging_and_pii_secret_protection(monkeypatch):
    from tests.test_milestone4_7e1 import FakeRedis
    from app.services import profile_service, security
    from app.services.redis_session_store import RedisSessionStore
    from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter

    fake = FakeRedis()
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", RedisSessionStore(client_factory=lambda: fake))
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", RedisSlidingWindowRateLimiter(client_factory=lambda: fake))
    stream = io.StringIO()
    app_logger = logging.getLogger("app")
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())
    old_handlers = list(app_logger.handlers)
    app_logger.handlers = [handler]
    app_logger.setLevel(logging.INFO)

    try:
        client = TestClient(app)
        # Valid client X-Request-ID is preserved; query tokens, bodies, cookies, and auth headers are not logged
        r1 = client.post(
            "/api/chat?token=query_secret_999",
            json={
                "message": "Aadhaar 987654321098 phone 9876543210 email priya@example.com",
            },
            headers={
                "X-Request-ID": "req_valid_123456",
                "Authorization": "Bearer super_secret_jwt",
                "Cookie": "session_id=cookie_secret_abc",
            },
        )
        assert r1.status_code == 401
        assert r1.headers.get("X-Request-ID") == "req_valid_123456"

        # Invalid X-Request-ID is rejected and replaced with a safe server-generated ID
        r2 = client.get("/api/health", headers={"X-Request-ID": "bad\nheader$value!"})
        assert r2.status_code == 200
        gen_id = r2.headers.get("X-Request-ID", "")
        assert gen_id != "bad\nheader$value!"
        assert len(gen_id) >= 16

        lines = [ln for ln in stream.getvalue().strip().splitlines() if ln.strip()]
        assert len(lines) >= 2
        parsed = [json.loads(ln) for ln in parsed_lines(lines)]
        req_logs = [p for p in parsed if p.get("event") == "http_request"]
        assert len(req_logs) >= 2

        first = req_logs[0]
        assert first["timestamp"].endswith("Z")
        assert first["level"] == "INFO"
        assert first["request_id"] == "req_valid_123456"
        assert first["method"] == "POST"
        assert first["path"] == "/api/chat"
        assert first["status_code"] == 401
        assert isinstance(first["duration_ms"], (int, float))
        assert first["environment"] == "production"

        all_log_text = stream.getvalue()
        for forbidden in (
            "query_secret_999",
            "987654321098",
            "9876543210",
            "priya@example.com",
            "super_secret_jwt",
            "cookie_secret_abc",
        ):
            assert forbidden not in all_log_text
    finally:
        app_logger.handlers = old_handlers


def parsed_lines(lines):
    return lines


def test_production_unhandled_exception_log_hides_raw_message_and_traceback(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    stream = io.StringIO()
    app_logger = logging.getLogger("app")
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())
    old_handlers = list(app_logger.handlers)
    app_logger.handlers = [handler]
    app_logger.setLevel(logging.INFO)

    def _boom(*args, **kwargs):
        raise RuntimeError("secret_raw_msg gsk_test_secret_999 987654321098")

    monkeypatch.setattr(main_mod.session_store, "get_or_create_session", _boom)

    try:
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/api/profile")
        assert resp.status_code == 500
        assert "X-Request-ID" in resp.headers

        log_output = stream.getvalue()
        assert "secret_raw_msg" not in log_output
        assert "gsk_test_secret_999" not in log_output
        assert "987654321098" not in log_output
        assert "Traceback" not in log_output
        err_records = [json.loads(ln) for ln in log_output.strip().splitlines() if "unhandled_exception" in ln]
        assert len(err_records) == 1
        assert err_records[0]["exception_type"] == "RuntimeError"
    finally:
        app_logger.handlers = old_handlers


# ---------------------------------------------------------------------------
# 3. Readiness Probe (/api/ready) Tests
# ---------------------------------------------------------------------------

def test_readiness_probe_200_and_optional_services_do_not_block(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("PYTHON_ML_URL", raising=False)
    client = TestClient(app)

    resp = client.get("/api/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert client.get("/api/health").status_code == 200


def test_readiness_probe_returns_503_safely_when_dependency_unavailable(monkeypatch):
    monkeypatch.setattr(main_mod, "_check_runtime_readiness", lambda: False)
    client = TestClient(app)

    resp = client.get("/api/ready")
    assert resp.status_code == 503
    assert resp.json() == {"status": "not_ready"}
    assert "C:\\" not in resp.text
    assert "GROQ" not in resp.text
