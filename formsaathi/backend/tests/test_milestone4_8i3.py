"""
Milestone 4.8i3 Automated Trusted Proxy & Client IP Security Tests.

Covers:
  - A. Client IP trust (F-48I2-01 & F-48I2-02):
    - Shared trust boundary between extract_client_ip() and is_request_https().
    - Explicit CIDR allowlist (RFC1918, loopback, link-local, IPv6 ULA/loopback).
    - Exclusion of CGNAT (unless configured), documentation networks, multicast, unspecified, reserved.
    - IPv4-mapped IPv6 unwrapping (::ffff:...).
    - 'testclient' accepted ONLY in DEV_ENVIRONMENTS, never in staging/production.
    - X-Forwarded-For right-to-left proxy chain stripping, duplicate/malformed/empty rejection.
  - B. HSTS and protocol parsing (F-48I2-03):
    - Duplicate identical/conflicting X-Forwarded-Proto headers rejected.
    - Comma-separated, invalid, empty X-Forwarded-Proto rejected.
    - Direct HTTPS & trusted proxy HTTPS/HTTP behavior.
  - C. Rate-limiting consistency:
    - Rate limiter uses validated extract_client_ip() boundary.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.services.security import (
    SlidingWindowRateLimiter,
    extract_client_ip,
    get_security_headers,
    get_security_settings,
    is_request_https,
)


def _make_request(
    scheme: str = "http",
    client_host: str = "10.0.0.5",
    raw_headers: list[tuple[str, str]] | None = None,
) -> Request:
    encoded = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (raw_headers or [])]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": scheme,
        "path": "/api/forms/detect-structure",
        "raw_path": b"/api/forms/detect-structure",
        "query_string": b"",
        "headers": encoded,
        "client": (client_host, 12345),
        "server": ("testserver", 443 if scheme == "https" else 80),
    }
    return Request(scope)


# ---------------------------------------------------------------------------
# A. Client IP Trust Tests (1-12)
# ---------------------------------------------------------------------------

def test_extract_client_ip_trusted_and_untrusted_peers(monkeypatch):
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.5/32,172.16.0.0/12")

    # 1. Trusted RFC1918 proxy with valid X-Forwarded-For
    req_ok = _make_request(client_host="10.0.0.5", raw_headers=[("X-Forwarded-For", "198.51.100.25")])
    assert extract_client_ip(req_ok) == "198.51.100.25"

    # 2. Untrusted public peer with spoofed X-Forwarded-For -> ignored
    req_pub = _make_request(client_host="8.8.8.8", raw_headers=[("X-Forwarded-For", "1.2.3.4")])
    assert extract_client_ip(req_pub) == "8.8.8.8"

    # 3. Untrusted private peer outside explicit TRUSTED_PROXY_CIDRS -> ignored
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.1.0.0/16")
    req_other_priv = _make_request(client_host="192.168.1.50", raw_headers=[("X-Forwarded-For", "1.2.3.4")])
    assert extract_client_ip(req_other_priv) == "192.168.1.50"
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.5/32,172.16.0.0/12")

    # 4. TRUSTED_PROXY=false -> forwarded IP ignored
    monkeypatch.setenv("TRUSTED_PROXY", "false")
    assert extract_client_ip(req_ok) == "10.0.0.5"
    monkeypatch.setenv("TRUSTED_PROXY", "true")

    # 5-7. Malformed, empty, and duplicate X-Forwarded-For -> safe fallback to peer IP
    for bad_hdrs in (
        [("X-Forwarded-For", "not-an-ip")],
        [("X-Forwarded-For", "   ")],
        [("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-For", "5.6.7.8")],
        [("X-Forwarded-For", "1.2.3.4, ")],
    ):
        req_bad = _make_request(client_host="10.0.0.5", raw_headers=bad_hdrs)
        assert extract_client_ip(req_bad) == "10.0.0.5"

    # 8. Multiple forwarded chain values -> strips trusted proxy hops right-to-left
    req_chain = _make_request(
        client_host="10.0.0.5",
        raw_headers=[("X-Forwarded-For", "1.1.1.1, 8.8.4.4, 172.16.0.10")],
    )
    assert extract_client_ip(req_chain) == "8.8.4.4"


def test_ipv4_mapped_ipv6_doc_nets_cgnat_and_testclient_policy(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)

    # 9. IPv4-mapped IPv6 public peer must NOT bypass validation
    monkeypatch.setenv("ENV", "staging")
    req_v6_pub = _make_request(client_host="::ffff:8.8.8.8", raw_headers=[("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-Proto", "https")])
    assert extract_client_ip(req_v6_pub) == "8.8.8.8"
    assert is_request_https(req_v6_pub) is False

    # IPv4-mapped IPv6 loopback unwraps cleanly when explicitly listed
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128")
    req_v6_loop = _make_request(client_host="::ffff:127.0.0.1", raw_headers=[("X-Forwarded-For", "8.8.4.4")])
    assert extract_client_ip(req_v6_loop) == "8.8.4.4"

    # 10. IPv6 loopback (::1) accepted under explicit policy, rejected when unlisted in staging
    req_v6_lo = _make_request(client_host="::1", raw_headers=[("X-Forwarded-For", "8.8.4.4")])
    assert extract_client_ip(req_v6_lo) == "8.8.4.4"
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)
    assert extract_client_ip(req_v6_lo) == "::1"

    # 11. Documentation IPv4 range (203.0.113.0/24) NOT accepted as trusted proxy peer
    req_doc = _make_request(client_host="203.0.113.5", raw_headers=[("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-Proto", "https")])
    assert extract_client_ip(req_doc) == "203.0.113.5"
    assert is_request_https(req_doc) is False

    # 12. CGNAT (100.64.0.0/10) excluded by default, accepted only if explicitly configured
    req_cgnat = _make_request(client_host="100.64.1.10", raw_headers=[("X-Forwarded-For", "1.2.3.4")])
    assert extract_client_ip(req_cgnat) == "100.64.1.10"
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "100.64.0.0/10")
    assert extract_client_ip(req_cgnat) == "1.2.3.4"
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)

    # testclient accepted ONLY in development, NEVER in staging/production
    req_tc = _make_request(client_host="testclient", raw_headers=[("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-Proto", "https")])
    monkeypatch.setenv("ENV", "development")
    assert extract_client_ip(req_tc) == "1.2.3.4"
    assert is_request_https(req_tc) is True

    for strict_env in ("staging", "production"):
        monkeypatch.setenv("ENV", strict_env)
        assert extract_client_ip(req_tc) == "testclient"
        assert is_request_https(req_tc) is False


# ---------------------------------------------------------------------------
# B. HSTS & Protocol Parsing Tests (13-24)
# ---------------------------------------------------------------------------

def test_x_forwarded_proto_strict_parsing_and_hsts(monkeypatch):
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.5/32")
    cfg = get_security_settings()

    # 13-14. Direct HTTP vs Direct HTTPS
    assert "Strict-Transport-Security" not in get_security_headers(cfg, _make_request(scheme="http"))
    assert "Strict-Transport-Security" in get_security_headers(cfg, _make_request(scheme="https"))

    # 15-16. Trusted proxy single valid https vs http
    assert "Strict-Transport-Security" in get_security_headers(
        cfg, _make_request(client_host="10.0.0.5", raw_headers=[("X-Forwarded-Proto", "https")])
    )
    assert "Strict-Transport-Security" not in get_security_headers(
        cfg, _make_request(client_host="10.0.0.5", raw_headers=[("X-Forwarded-Proto", "http")])
    )

    # 17-18. Untrusted peer or TRUSTED_PROXY=false with spoofed https
    assert "Strict-Transport-Security" not in get_security_headers(
        cfg, _make_request(client_host="8.8.8.8", raw_headers=[("X-Forwarded-Proto", "https")])
    )
    monkeypatch.setenv("TRUSTED_PROXY", "false")
    cfg_no_tp = get_security_settings()
    assert "Strict-Transport-Security" not in get_security_headers(
        cfg_no_tp, _make_request(client_host="10.0.0.5", raw_headers=[("X-Forwarded-Proto", "https")])
    )
    monkeypatch.setenv("TRUSTED_PROXY", "true")

    # 19-23. Duplicate identical, conflicting, comma-separated, invalid, empty X-Forwarded-Proto -> fail closed
    for bad_proto_hdrs in (
        [("X-Forwarded-Proto", "https"), ("X-Forwarded-Proto", "https")],
        [("X-Forwarded-Proto", "http"), ("X-Forwarded-Proto", "https")],
        [("X-Forwarded-Proto", "https, http")],
        [("X-Forwarded-Proto", "javascript")],
        [("X-Forwarded-Proto", "   ")],
    ):
        req_bad = _make_request(client_host="10.0.0.5", raw_headers=bad_proto_hdrs)
        assert is_request_https(req_bad, cfg) is False
        assert "Strict-Transport-Security" not in get_security_headers(cfg, req_bad)


# ---------------------------------------------------------------------------
# C. Rate-Limiting Consistency Test
# ---------------------------------------------------------------------------

def test_rate_limiter_enforces_validated_trust_boundary(monkeypatch):
    limiter = SlidingWindowRateLimiter()
    mini_app = FastAPI()

    @mini_app.get("/limited")
    def _limited(request: Request):
        limiter.enforce("form_analysis", request)
        return {"ok": True}

    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("FORM_ANALYSIS_RATE_LIMIT", "1")
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("TRUSTED_PROXY", "true")

    # In staging, TestClient peer ("testclient") is untrusted, so X-Forwarded-For spoofing MUST NOT bypass rate limit
    client = TestClient(mini_app)
    assert client.get("/limited", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert client.get("/limited", headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429

    # Malformed X-Forwarded-For never crashes rate limiter
    limiter.reset()
    assert client.get("/limited", headers={"X-Forwarded-For": "bad!!ip"}).status_code == 200


def test_explicit_trusted_proxy_cidrs_fail_closed_in_staging_and_production(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    for strict_env in ("staging", "production"):
        monkeypatch.setenv("ENV", strict_env)

        # Missing, empty, malformed, hostname, and /0 CIDRs must fail closed for RFC1918/loopback/link-local/ULA/multicast/unspecified
        for bad_cidrs in (None, "", "   ", "not-a-cidr", "proxy.internal", "0.0.0.0/0", "::/0", "203.0.113.0/24"):
            if bad_cidrs is None:
                monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)
            else:
                monkeypatch.setenv("TRUSTED_PROXY_CIDRS", bad_cidrs)
            for peer in ("10.0.0.5", "172.16.0.1", "192.168.1.1", "127.0.0.1", "169.254.1.1", "fd00::1", "224.0.0.1", "0.0.0.0"):
                req = _make_request(client_host=peer, raw_headers=[("X-Forwarded-For", "1.2.3.4"), ("X-Forwarded-Proto", "https")])
                assert extract_client_ip(req) == peer
                assert is_request_https(req) is False

        # IPv6 ULA works ONLY when explicitly listed
        monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "fd00::/8")
        req_ula = _make_request(client_host="fd00::1", raw_headers=[("X-Forwarded-For", "8.8.4.4"), ("X-Forwarded-Proto", "https")])
        assert extract_client_ip(req_ula) == "8.8.4.4"
        assert is_request_https(req_ula) is True
