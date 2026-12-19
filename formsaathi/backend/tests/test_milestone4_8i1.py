"""
Milestone 4.8i1 Automated Tests:
  - Change 1: render.yaml free Docker Blueprint cost safety validation.
  - Change 2: HTTPS-only HSTS hardening with trusted-proxy verification.
"""

from pathlib import Path

from fastapi.testclient import TestClient
from starlette.requests import Request
import yaml

from app.main import app
from app.services.security import (
    STRICT_PRODUCTION_CSP,
    get_security_headers,
    get_security_settings,
)


def _make_request(scheme: str = "http", client_host: str = "127.0.0.1", headers: dict | None = None) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": scheme,
        "path": "/api/health",
        "raw_path": b"/api/health",
        "query_string": b"",
        "headers": raw_headers,
        "client": (client_host, 12345),
        "server": ("testserver", 443 if scheme == "https" else 80),
    }
    return Request(scope)


# ---------------------------------------------------------------------------
# 5.1 Render YAML Cost & Security Tests
# ---------------------------------------------------------------------------

def test_render_yaml_is_free_docker_blueprint_without_secrets():
    repo_root = Path(__file__).resolve().parents[3]
    data = yaml.safe_load((repo_root / "render.yaml").read_text(encoding="utf-8"))

    assert "databases" not in data
    services = data.get("services", [])
    assert len(services) == 1
    svc = services[0]
    assert svc["runtime"] == "docker"
    assert svc["plan"] == "free"
    assert "disk" not in svc
    assert "disks" not in svc
    assert "scaling" not in svc
    assert svc["healthCheckPath"] == "/api/health"

    env_map = {item["key"]: item for item in svc["envVars"]}
    assert env_map["ENV"]["value"] == "staging"
    assert env_map["OCR_ENABLED"]["value"] == "false"
    assert env_map["SESSION_STORAGE_BACKEND"]["value"] == "redis"
    assert env_map["RATE_LIMIT_STORAGE_BACKEND"]["value"] == "redis"
    assert env_map["SECURE_COOKIES"]["value"] == "true"
    assert env_map["TRUSTED_PROXY"]["value"] == "true"
    assert env_map["ENABLE_API_DOCS"]["value"] == "false"
    assert env_map["ENABLE_DEMO_ROUTES"]["value"] == "false"

    # Secret / dashboard-configured variables must use sync: false with no embedded values
    for secret_key in ("REDIS_URL", "ALLOWED_ORIGINS", "GROQ_API_KEY"):
        assert env_map[secret_key].get("sync") is False
        assert "value" not in env_map[secret_key]


# ---------------------------------------------------------------------------
# 5.2 HTTPS-Only HSTS Tests
# ---------------------------------------------------------------------------

def test_hsts_staging_http_vs_https_and_proxy_spoofing(monkeypatch):
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.delenv("SECURE_COOKIES", raising=False)

    # 1. HTTP request with staging environment -> HSTS absent
    monkeypatch.setenv("TRUSTED_PROXY", "false")
    client_http = TestClient(app)
    r_http = client_http.get("/api/health")
    assert r_http.status_code == 200
    assert "Strict-Transport-Security" not in r_http.headers
    assert r_http.headers["Content-Security-Policy"] == STRICT_PRODUCTION_CSP

    # 2. Direct HTTPS request with staging environment -> HSTS present
    client_https = TestClient(app, base_url="https://testserver")
    r_https = client_https.get("/api/health")
    assert r_https.status_code == 200
    assert "max-age=31536000" in r_https.headers.get("Strict-Transport-Security", "")

    # 3a. HTTP request with spoofed X-Forwarded-Proto: https when TRUSTED_PROXY=false -> HSTS absent
    r_spoof_untrusted = client_http.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert "Strict-Transport-Security" not in r_spoof_untrusted.headers

    # 3b. HTTP request with spoofed X-Forwarded-Proto: https from public IP even when TRUSTED_PROXY=true -> HSTS absent
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    cfg_tp = get_security_settings()
    pub_req = _make_request(scheme="http", client_host="8.8.8.8", headers={"X-Forwarded-Proto": "https"})
    hdr_pub = get_security_headers(cfg_tp, request=pub_req)
    assert "Strict-Transport-Security" not in hdr_pub

    # 4. HTTPS request through an explicitly trusted proxy (RFC1918 peer) -> HSTS present
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.5/32")
    tp_https_req = _make_request(scheme="http", client_host="10.0.0.5", headers={"X-Forwarded-Proto": "https"})
    assert "max-age=31536000" in get_security_headers(cfg_tp, request=tp_https_req).get("Strict-Transport-Security", "")

    # 5. HTTP request through an explicitly trusted proxy -> HSTS absent
    tp_http_req = _make_request(scheme="http", client_host="10.0.0.5", headers={"X-Forwarded-Proto": "http"})
    assert "Strict-Transport-Security" not in get_security_headers(cfg_tp, request=tp_http_req)

    # 6. 'testclient' is NEVER trusted as a proxy in staging
    r_tc_staging = client_http.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert "Strict-Transport-Security" not in r_tc_staging.headers


def test_hsts_production_https_dev_http_and_baseline_headers(monkeypatch):
    # 6. Production HTTPS -> HSTS present + strict headers
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    c_prod = TestClient(app, base_url="https://testserver")
    r_prod = c_prod.get("/api/health")
    assert r_prod.status_code == 200
    assert "max-age=31536000" in r_prod.headers.get("Strict-Transport-Security", "")
    assert r_prod.headers["Content-Security-Policy"] == STRICT_PRODUCTION_CSP
    assert r_prod.headers["X-Content-Type-Options"] == "nosniff"
    assert r_prod.headers["X-Frame-Options"] == "DENY"

    # 7. Development HTTP -> no HSTS
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("SECURE_COOKIES", raising=False)
    c_dev = TestClient(app)
    r_dev = c_dev.get("/api/health")
    assert r_dev.status_code == 200
    assert "Strict-Transport-Security" not in r_dev.headers
    assert r_dev.headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    assert r_dev.headers["X-Content-Type-Options"] == "nosniff"
    assert r_dev.headers["X-Frame-Options"] == "DENY"
