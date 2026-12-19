"""
Milestone 4.8e Automated Password Storage Hardening Tests.

Covers:
  - Versioned OWASP scrypt (v2: N=32768, r=8, p=3) hashing & verification.
  - Malformed, unknown-algorithm, unsupported-version, and oversized-input fail-closed behavior.
  - Backward-compatible legacy v1 (N=16384, r=8, p=1) verification and transparent lazy rehashing.
  - Concurrent login atomic CAS upgrade safety (InMemoryAuthStore and RedisAuthStore).
  - Security: no password/hash in logs, API responses, or frontend; rate limits; Redis fail-closed; CSRF & IDOR.
  - Regression: register, login, logout, /api/auth/me, session ownership, anonymous workflows.
"""

import base64
import concurrent.futures
import hashlib
import json
import logging
import secrets
import time

from fastapi.testclient import TestClient
import redis

from app.main import app
from app.services import auth_service, redis_client
from app.services.auth_service import (
    InvalidCredentialsError,
    InMemoryAuthStore,
    MAX_PASSWORD_LENGTH,
    RedisAuthStore,
    SCRYPT_HASH_VERSION,
    SCRYPT_N,
    SCRYPT_P,
    SCRYPT_R,
    _email_index_suffix,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.services.redis_client import RedisUnavailableError
from tests.test_milestone4_7e1 import FakeRedis


def _make_legacy_v1_hash(password: str, n: int = 16384, r: int = 8, p: int = 1) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return (
        f"scrypt${n}${r}${p}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(digest).decode('ascii')}"
    )


def _seed_legacy_inmemory_user(store: InMemoryAuthStore, email: str, password: str) -> dict:
    uid = f"usr_{secrets.token_hex(12)}"
    created_at = time.time() - 86400
    legacy_hash = _make_legacy_v1_hash(password)
    with store._lock:
        store._users[uid] = {
            "user_id": uid,
            "email": email,
            "password_hash": legacy_hash,
            "created_at": created_at,
            "profile_note": "preserved-field",
        }
        store._email_idx[email] = uid
    return {"user_id": uid, "email": email, "password_hash": legacy_hash, "created_at": created_at}


def _seed_legacy_redis_user(fake_redis: FakeRedis, email: str, password: str, prefix: str = "formsaathi:auth:") -> dict:
    uid = f"usr_{secrets.token_hex(12)}"
    created_at = time.time() - 86400
    legacy_hash = _make_legacy_v1_hash(password)
    user_doc = {
        "user_id": uid,
        "email": email,
        "password_hash": legacy_hash,
        "created_at": created_at,
        "profile_note": "preserved-field",
    }
    fake_redis.set(f"{prefix}email:{_email_index_suffix(email)}", uid.encode("utf-8"))
    fake_redis.set(f"{prefix}user:{uid}", json.dumps(user_doc).encode("utf-8"))
    return user_doc


# ---------------------------------------------------------------------------
# 1. Algorithm & Versioned Hash Format Tests (1-10)
# ---------------------------------------------------------------------------

def test_algorithm_hashing_verification_and_format_metadata():
    pw = "StrongPass#2026"
    h1 = hash_password(pw)
    h2 = hash_password(pw)
    h3 = hash_password("AnotherPass#2026")

    # 1-5: hashing, verification, rejection, salt uniqueness, distinct outputs
    assert verify_password(pw, h1) is True
    assert verify_password("WrongPass#2026", h1) is False
    assert h1 != h2
    assert h1 != h3

    # 6-7: identifies algorithm, version, and cost parameters
    parts = h1.split("$")
    assert len(parts) == 5
    assert parts[0] == "scrypt"
    assert parts[1] == SCRYPT_HASH_VERSION
    assert parts[2] == f"N={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}"
    assert needs_rehash(h1) is False


def test_malformed_unknown_algorithm_and_unsupported_version_rejected():
    pw = "StrongPass#2026"
    valid_v2 = hash_password(pw)
    parts = valid_v2.split("$")

    # 8-10: malformed, unknown algo, unsupported version, plaintext, excessive params
    malformed_cases = [
        "",
        pw,
        "not-a-hash",
        "scrypt$v2$N=32768,r=8,p=3$badbase64!$badbase64!",
        f"argon2id${parts[1]}${parts[2]}${parts[3]}${parts[4]}",
        f"pbkdf2_sha256$600000${parts[3]}${parts[4]}",
        f"scrypt$v3${parts[2]}${parts[3]}${parts[4]}",
        f"scrypt$v0${parts[2]}${parts[3]}${parts[4]}",
        f"scrypt$v2$N=99999,r=8,p=3${parts[3]}${parts[4]}",
        f"scrypt$v2$N=1048576,r=8,p=3${parts[3]}${parts[4]}",
    ]
    for bad in malformed_cases:
        assert verify_password(pw, bad) is False
        assert needs_rehash(bad) is False


# ---------------------------------------------------------------------------
# 2. Legacy Compatibility & Transparent Lazy Rehashing Tests (11-18)
# ---------------------------------------------------------------------------

def test_legacy_v1_verification_and_lazy_rehash_in_memory():
    store = InMemoryAuthStore()
    pw = "LegacyUser#2025"
    seeded = _seed_legacy_inmemory_user(store, "legacy.mem@example.com", pw)

    # 11 & 13 & 15: legacy verifies, wrong password fails without modifying hash
    assert verify_password(pw, seeded["password_hash"]) is True
    assert needs_rehash(seeded["password_hash"]) is True

    try:
        store.authenticate_user("legacy.mem@example.com", "WrongPassword")
        assert False, "Expected InvalidCredentialsError"
    except InvalidCredentialsError:
        pass
    assert store._users[seeded["user_id"]]["password_hash"] == seeded["password_hash"]

    # 12, 14, 16, 17, 18: successful login upgrades hash & preserves identity + metadata
    res = store.authenticate_user("legacy.mem@example.com", pw)
    assert res["user_id"] == seeded["user_id"]
    assert res["email"] == "legacy.mem@example.com"

    upgraded_record = store._users[seeded["user_id"]]
    assert upgraded_record["password_hash"] != seeded["password_hash"]
    assert upgraded_record["password_hash"].startswith(f"scrypt${SCRYPT_HASH_VERSION}$")
    assert needs_rehash(upgraded_record["password_hash"]) is False
    assert verify_password(pw, upgraded_record["password_hash"]) is True
    assert upgraded_record["created_at"] == seeded["created_at"]
    assert upgraded_record["profile_note"] == "preserved-field"


def test_legacy_v1_lazy_rehash_in_redis_store():
    fake = FakeRedis()
    store = RedisAuthStore(client_factory=lambda: fake)
    pw = "LegacyRedis#2025"
    seeded = _seed_legacy_redis_user(fake, "legacy.redis@example.com", pw)

    res = store.authenticate_user("legacy.redis@example.com", pw)
    assert res["user_id"] == seeded["user_id"]

    stored = json.loads(fake.get(f"formsaathi:auth:user:{seeded['user_id']}").decode("utf-8"))
    assert stored["password_hash"] != seeded["password_hash"]
    assert stored["password_hash"].startswith(f"scrypt${SCRYPT_HASH_VERSION}$")
    assert stored["created_at"] == seeded["created_at"]
    assert stored["profile_note"] == "preserved-field"
    assert verify_password(pw, stored["password_hash"]) is True


# ---------------------------------------------------------------------------
# 3. Concurrent Migration & Atomic CAS Safety Tests (19-24)
# ---------------------------------------------------------------------------

def test_concurrent_legacy_logins_in_memory_and_cas_no_stale_overwrite():
    store = InMemoryAuthStore()
    pw = "ConcurrentPass#2026"
    seeded = _seed_legacy_inmemory_user(store, "conc.mem@example.com", pw)

    # 19 & 24: two concurrent logins succeed without duplicate users
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(store.authenticate_user, "conc.mem@example.com", pw)
        f2 = ex.submit(store.authenticate_user, "conc.mem@example.com", pw)
        r1, r2 = f1.result(timeout=15), f2.result(timeout=15)
    assert r1["user_id"] == seeded["user_id"] == r2["user_id"]
    assert len(store._users) == 1
    final_hash = store._users[seeded["user_id"]]["password_hash"]
    assert final_hash.startswith(f"scrypt${SCRYPT_HASH_VERSION}$")
    assert verify_password(pw, final_hash) is True


def test_redis_cas_prevents_stale_hash_overwrite_and_preserves_profile_updates():
    fake = FakeRedis()
    store = RedisAuthStore(client_factory=lambda: fake)
    pw = "CasSafety#2026"
    seeded = _seed_legacy_redis_user(fake, "cas.redis@example.com", pw)
    user_key = f"formsaathi:auth:user:{seeded['user_id']}"

    # 20 & 21: Simulate another worker already upgrading the hash before CAS runs
    newer_hash = hash_password(pw)
    current_doc = json.loads(fake.get(user_key).decode("utf-8"))
    current_doc["password_hash"] = newer_hash
    current_doc["profile_note"] = "updated-concurrently"
    fake.set(user_key, json.dumps(current_doc).encode("utf-8"))

    stale_candidate = hash_password(pw)
    store._cas_upgrade_password_hash(fake, user_key, seeded["password_hash"], stale_candidate)

    after = json.loads(fake.get(user_key).decode("utf-8"))
    assert after["password_hash"] == newer_hash
    assert after["password_hash"] != stale_candidate
    assert after["profile_note"] == "updated-concurrently"


def test_redis_watch_error_contention_fails_safely():
    fake = FakeRedis()
    store = RedisAuthStore(client_factory=lambda: fake)
    pw = "WatchContention#2026"
    seeded = _seed_legacy_redis_user(fake, "watch.redis@example.com", pw)
    user_key = f"formsaathi:auth:user:{seeded['user_id']}"

    class _AlwaysWatchErrorPipeline:
        def watch(self, key):
            pass

        def get(self, key):
            return fake.get(key)

        def unwatch(self):
            pass

        def multi(self):
            pass

        def set(self, key, val):
            pass

        def execute(self):
            raise redis.WatchError("simulated contention")

        def reset(self):
            pass

    orig_pipeline = fake.pipeline
    fake.pipeline = lambda: _AlwaysWatchErrorPipeline()
    try:
        # 23: storage contention during lazy rehash does not crash login or corrupt record
        res = store.authenticate_user("watch.redis@example.com", pw)
        assert res["user_id"] == seeded["user_id"]
    finally:
        fake.pipeline = orig_pipeline


# ---------------------------------------------------------------------------
# 4. Security, Privacy, Rate-Limit & Regression Tests (25-40)
# ---------------------------------------------------------------------------

def test_no_password_or_hash_in_logs_responses_or_frontend(caplog):
    client = TestClient(app)
    secret_pw = "SuperSecret#48e!"
    with caplog.at_level(logging.DEBUG):
        r_reg = client.post("/api/auth/register", json={"email": "noleak.48e@example.com", "password": secret_pw})
        assert r_reg.status_code == 201
        r_log = client.post("/api/auth/login", json={"email": "noleak.48e@example.com", "password": secret_pw})
        assert r_log.status_code == 200
        r_me = client.get("/api/auth/me")
        assert r_me.status_code == 200

    # 25-27: no plaintext password or scrypt hash in logs, API JSON, or frontend HTML/JS
    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_pw not in combined_logs
    assert "scrypt$" not in combined_logs
    for resp in (r_reg, r_log, r_me):
        body_text = resp.text
        assert secret_pw not in body_text
        assert "password_hash" not in body_text
        assert "scrypt$" not in body_text

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "password_hash" not in r_html.text
    assert "scrypt$" not in r_html.text


def test_oversized_password_rejected_safely_and_unicode_supported():
    # 28: oversized password rejected before scrypt
    oversized = "A" * (MAX_PASSWORD_LENGTH + 1)
    client = TestClient(app)
    r_reg = client.post("/api/auth/register", json={"email": "oversize.48e@example.com", "password": oversized})
    assert r_reg.status_code == 400
    r_log = client.post("/api/auth/login", json={"email": "oversize.48e@example.com", "password": oversized})
    assert r_log.status_code == 401
    assert verify_password(oversized, hash_password("ValidPass#2026")) is False

    # Unicode passwords work cleanly
    uni_pw = "पासवर्ड#2026_🔐"
    h = hash_password(uni_pw)
    assert verify_password(uni_pw, h) is True


def test_redis_failure_remains_fail_closed_during_auth(monkeypatch):
    monkeypatch.setenv("SESSION_STORAGE_BACKEND", "redis")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(auth_service, "_redis_auth_store_instance", None)

    def _boom():
        raise redis_client.RedisConfigurationError("missing REDIS_URL")

    store = RedisAuthStore(client_factory=_boom)
    try:
        store.authenticate_user("x@example.com", "StrongPass#2026")
        assert False, "Expected RedisUnavailableError"
    except RedisUnavailableError:
        pass


def test_auth_csrf_idor_rate_limit_and_anonymous_workflows_preserved():
    c1 = TestClient(app)
    c2 = TestClient(app)
    pw = "Regression#2026"

    # 34-39: Register, login, /api/auth/me, CSRF, IDOR, logout, anonymous
    assert c1.post("/api/auth/register", json={"email": "u1.48e@example.com", "password": pw}).status_code == 201
    assert c2.post("/api/auth/register", json={"email": "u2.48e@example.com", "password": pw}).status_code == 201

    l1 = c1.post("/api/auth/login", json={"email": "u1.48e@example.com", "password": pw})
    l2 = c2.post("/api/auth/login", json={"email": "u2.48e@example.com", "password": pw})
    assert l1.status_code == 200 and l2.status_code == 200
    csrf1 = l1.json()["csrf_token"]
    sess1 = l1.json()["session_id"]

    # CSRF required on authenticated mutation
    assert c1.post("/api/profile", json={"personal": {"full_name": "Test User"}}).status_code == 403
    assert c1.post("/api/profile", json={"personal": {"full_name": "Test User"}}, headers={"X-CSRF-Token": csrf1}).status_code == 200

    # IDOR blocked: c2 cannot read c1's session
    assert c2.get("/api/profile", headers={"X-Session-ID": sess1}).status_code == 403

    # Logout revokes token
    assert c1.post("/api/auth/logout", headers={"X-CSRF-Token": csrf1}).status_code == 200
    assert c1.get("/api/auth/me").status_code == 401

    # Anonymous session still works independently
    anon = TestClient(app)
    assert anon.get("/api/health").status_code == 200
    assert anon.get("/api/profile").status_code == 200

    # 29: Login rate limit preserved (10/10m)
    rl_client = TestClient(app)
    for _ in range(10):
        rl_client.post("/api/auth/login", json={"email": "ratelimit.48e@example.com", "password": "WrongPassword1"})
    r_429 = rl_client.post("/api/auth/login", json={"email": "ratelimit.48e@example.com", "password": "WrongPassword1"})
    assert r_429.status_code == 429
