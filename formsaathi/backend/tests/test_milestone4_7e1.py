"""
Milestone 4.7e1 Automated Test Suite:
  - Redis-backed persistent session storage (cross-instance, TTL, Unicode, binary drafts, WatchError, corruption).
  - Atomic Redis-backed distributed rate limiting (multi-instance, concurrency, Retry-After, proxy trust, fail-closed).
  - Distributed RedisHeavyOperationGuard (capacity, lease expiry, double-release protection).
  - Production fail-closed Redis configuration & /api/ready vs /api/health integration.
"""

from concurrent.futures import ThreadPoolExecutor
import fnmatch
import math
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi.testclient import TestClient
import pytest
import redis

from app.main import app
from app.models import ApplicantProfile, DetectedFormField, DetectedFormStructure
from app.services import redis_client
from app.services.redis_rate_limiter import (
    RedisHeavyOperationGuard,
    RedisSlidingWindowRateLimiter,
)
from app.services.redis_session_store import RedisSessionStore


class FakeRedis:
    """Thread-safe in-memory Redis double supporting TTL, WATCH/MULTI/EXEC, and Lua eval."""

    def __init__(self, initial_time: float = 1000.0):
        self._lock = threading.RLock()
        self._kv: Dict[str, Tuple[bytes, Optional[float]]] = {}
        self._zsets: Dict[str, Tuple[Dict[str, float], Optional[float]]] = {}
        self._versions: Dict[str, int] = {}
        self._now = initial_time
        self.fail_mode: Optional[Exception] = None

    def advance_time(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds

    def _check_fail(self) -> None:
        if self.fail_mode is not None:
            raise self.fail_mode

    def _purge_if_expired(self, key: str) -> None:
        if key in self._kv:
            _, exp = self._kv[key]
            if exp is not None and self._now >= exp:
                del self._kv[key]
        if key in self._zsets:
            _, exp = self._zsets[key]
            if exp is not None and self._now >= exp:
                del self._zsets[key]

    def ping(self) -> bool:
        self._check_fail()
        return True

    def close(self) -> None:
        return None

    def get(self, key: str) -> Optional[bytes]:
        self._check_fail()
        with self._lock:
            self._purge_if_expired(key)
            entry = self._kv.get(key)
            return entry[0] if entry else None

    def set(self, key: str, value: Any, ex: Optional[int] = None, px: Optional[int] = None, nx: bool = False) -> bool:
        self._check_fail()
        with self._lock:
            self._purge_if_expired(key)
            if nx and key in self._kv:
                return False
            raw = value if isinstance(value, bytes) else str(value).encode("utf-8")
            exp = None
            if px is not None:
                exp = self._now + (px / 1000.0)
            elif ex is not None:
                exp = self._now + float(ex)
            self._kv[key] = (raw, exp)
            self._versions[key] = self._versions.get(key, 0) + 1
            return True

    def delete(self, *keys: str) -> int:
        self._check_fail()
        with self._lock:
            count = 0
            for k in keys:
                if k in self._kv:
                    del self._kv[k]
                    self._versions[k] = self._versions.get(k, 0) + 1
                    count += 1
            return count

    def expire(self, key: str, seconds: int) -> bool:
        self._check_fail()
        with self._lock:
            self._purge_if_expired(key)
            if key in self._kv:
                raw, _ = self._kv[key]
                self._kv[key] = (raw, self._now + float(seconds))
                return True
            if key in self._zsets:
                z, _ = self._zsets[key]
                self._zsets[key] = (z, self._now + float(seconds))
                return True
            return False

    def ttl(self, key: str) -> int:
        self._check_fail()
        with self._lock:
            self._purge_if_expired(key)
            entry = self._kv.get(key) or self._zsets.get(key)
            if not entry:
                return -2
            _, exp = entry
            if exp is None:
                return -1
            return max(0, int(math.ceil(exp - self._now)))

    def scan(self, cursor: int = 0, match: str = "*", count: int = 200) -> Tuple[int, List[bytes]]:
        self._check_fail()
        with self._lock:
            for k in list(self._kv.keys()):
                self._purge_if_expired(k)
            matched = [k.encode("utf-8") for k in self._kv.keys() if fnmatch.fnmatch(k, match)]
            return 0, matched

    def pipeline(self):
        return _FakePipeline(self)

    def eval(self, script: str, numkeys: int, *args):
        self._check_fail()
        with self._lock:
            if "ZREMRANGEBYSCORE" in script:
                key = args[0]
                window_ms = int(args[1])
                limit = int(args[2])
                suffix = str(args[3])
                self._purge_if_expired(key)
                now_ms = int(self._now * 1000)
                cutoff = now_ms - window_ms
                zset, _ = self._zsets.get(key, ({}, None))
                zset = {m: sc for m, sc in zset.items() if sc > cutoff}
                exp = self._now + (window_ms / 1000.0)
                if len(zset) >= limit:
                    oldest_sc = min(zset.values())
                    rem_ms = (oldest_sc + window_ms) - now_ms
                    retry_after = max(1, int(math.ceil(rem_ms / 1000.0))) if rem_ms > 0 else 1
                    self._zsets[key] = (zset, exp)
                    return [0, 0, retry_after]
                member = f"{now_ms}:{suffix}"
                zset[member] = float(now_ms)
                self._zsets[key] = (zset, exp)
                return [1, max(0, limit - len(zset)), 0]

            if "redis.call('GET'" in script:
                key = args[0]
                token = str(args[1]).encode("utf-8")
                self._purge_if_expired(key)
                cur = self._kv.get(key)
                if cur and cur[0] == token:
                    del self._kv[key]
                    return 1
                return 0
        raise NotImplementedError("Unsupported Lua script in FakeRedis")


class _FakePipeline:
    def __init__(self, r: FakeRedis):
        self._r = r
        self._watched: Dict[str, int] = {}
        self._cmds: List[Tuple[str, tuple, dict]] = []
        self._in_multi = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._watched.clear()
        self._cmds.clear()

    def watch(self, key: str):
        with self._r._lock:
            self._watched[key] = self._r._versions.get(key, 0)

    def unwatch(self):
        self._watched.clear()

    def get(self, key: str):
        return self._r.get(key)

    def multi(self):
        self._in_multi = True

    def set(self, *args, **kwargs):
        self._cmds.append(("set", args, kwargs))

    def execute(self):
        self._r._check_fail()
        with self._r._lock:
            for k, ver in self._watched.items():
                if self._r._versions.get(k, 0) != ver:
                    raise redis.WatchError("Watched key modified concurrently")
            results = []
            for name, args, kwargs in self._cmds:
                results.append(getattr(self._r, name)(*args, **kwargs))
            return results


# ---------------------------------------------------------------------------
# 1. Redis Session Store Tests
# ---------------------------------------------------------------------------

def test_redis_session_crud_cross_instance_unicode_and_ttl():
    fake = FakeRedis()
    store_a = RedisSessionStore(ttl=60, client_factory=lambda: fake)
    store_b = RedisSessionStore(ttl=60, client_factory=lambda: fake)

    sess_a = store_a.create_session()
    sid = sess_a.session_id
    assert fake.ttl(f"formsaathi:session:{sid}") == 60

    # Mutate profile (with Hindi/Devanagari), detected_form, original bytes, and generated PDF draft
    sess_a.update_profile(ApplicantProfile(personal={"full_name": "प्रिया वर्मा"}))
    sess_a.detected_form = DetectedFormStructure(
        form_id="frm1",
        filename="form.pdf",
        page_count=1,
        fields=[DetectedFormField(field_id="f1", label_raw="नाम", label_clean="नाम")],
    ).model_dump()
    sess_a.set_original_form(b"%PDF-1.4 sample", "form.pdf")
    sess_a.store_generated_draft("d1", b"%PDF-1.4 draft", {"draft_id": "d1"})

    # Independent Store B retrieves exact state
    sess_b = store_b.get_session(sid)
    assert sess_b is not None
    assert sess_b.profile.personal.full_name == "प्रिया वर्मा"
    assert sess_b.detected_form["form_id"] == "frm1"
    orig_b, orig_n = sess_b.get_original_form()
    assert orig_b == b"%PDF-1.4 sample" and orig_n == "form.pdf"
    assert sess_b.get_generated_draft("d1")["pdf_bytes"] == b"%PDF-1.4 draft"
    _, _, _, _, rev_hash, _, prof_snap = sess_b.snapshot_for_pdf_generation()
    assert len(rev_hash) == 32 and prof_snap.personal.full_name == "प्रिया वर्मा"

    # Expiration rejects session
    fake.advance_time(61.0)
    assert store_b.get_session(sid) is None

    # Create + delete
    sess_c = store_a.create_session()
    assert store_b.delete_session(sess_c.session_id) is True
    assert store_a.get_session(sess_c.session_id) is None


def test_redis_session_corrupted_payload_and_concurrent_atomic_update():
    fake = FakeRedis()
    store_a = RedisSessionStore(ttl=120, client_factory=lambda: fake)
    store_b = RedisSessionStore(ttl=120, client_factory=lambda: fake)

    sess = store_a.create_session()
    sid = sess.session_id

    # Concurrent atomic_update from two stores preserves both updates via WATCH/MULTI/EXEC
    def _set_name(s):
        s.profile.personal.full_name = "Rahul Sharma"

    def _set_father(s):
        s.profile.personal.father_name = "Mahesh Sharma"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(store_a.atomic_update, sid, _set_name)
        f2 = pool.submit(store_b.atomic_update, sid, _set_father)
        f1.result()
        f2.result()

    final = store_a.get_session(sid)
    assert final.profile.personal.full_name == "Rahul Sharma"
    assert final.profile.personal.father_name == "Mahesh Sharma"

    # Corrupted JSON in Redis is handled safely (returns None, purges key)
    fake.set(f"formsaathi:session:{sid}", b"{corrupted-json", ex=60)
    assert store_a.get_session(sid) is None


# ---------------------------------------------------------------------------
# 2. Redis Distributed Rate Limiter & HeavyOperationGuard Tests
# ---------------------------------------------------------------------------

def test_redis_rate_limiter_cross_worker_concurrency_expiry_and_ttl(monkeypatch):
    from starlette.datastructures import Headers

    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("FORM_ANALYSIS_RATE_LIMIT", "3")
    monkeypatch.setenv("SESSION_RATE_LIMIT", "10")
    monkeypatch.setenv("TRUSTED_PROXY", "true")
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.5/32")

    fake = FakeRedis()
    limiter_w1 = RedisSlidingWindowRateLimiter(window_seconds=600, client_factory=lambda: fake)
    limiter_w2 = RedisSlidingWindowRateLimiter(window_seconds=600, client_factory=lambda: fake)

    class _Req:
        def __init__(self, ip: str):
            self.headers = Headers({"X-Forwarded-For": ip})
            self.client = type("Client", (), {"host": "10.0.0.5"})()

    req = _Req("203.0.113.50")

    def _hit(i: int) -> int:
        lim = limiter_w1 if i % 2 == 0 else limiter_w2
        try:
            lim.enforce("form_analysis", req, session_id="sess_shared_1234567890")
            return 200
        except Exception as exc:
            return getattr(exc, "status_code", 500)

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(_hit, range(7)))

    assert codes.count(200) == 3
    assert codes.count(429) == 4
    assert fake.ttl("formsaathi:rl:form_analysis:ip:203.0.113.50") > 0

    # Window expires -> allowed again
    fake.advance_time(601.0)
    hdrs = limiter_w2.enforce("form_analysis", req, session_id="sess_shared_1234567890")
    assert hdrs["X-RateLimit-Remaining"] == "2"


def test_redis_heavy_operation_guard_distributed_and_lease_expiry():
    fake = FakeRedis()
    g1 = RedisHeavyOperationGuard(capacity=1, lease_ms=5000, client_factory=lambda: fake)
    g2 = RedisHeavyOperationGuard(capacity=1, lease_ms=5000, client_factory=lambda: fake)

    with g1:
        with pytest.raises(Exception) as exc_info:
            with g2:
                pass
        assert getattr(exc_info.value, "status_code", None) == 429

    # Double release is safe no-op
    assert g1.release() is False

    # Worker crash simulation: g1 enters without exiting, lease expires after 5s -> g2 succeeds
    g1.__enter__()
    fake.advance_time(6.0)
    with g2:
        pass


# ---------------------------------------------------------------------------
# 3. Configuration, Fail-Closed Production & Readiness Tests
# ---------------------------------------------------------------------------

def test_production_without_redis_url_or_down_redis_fails_closed_503(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(redis_client, "_cached_client", None)

    client = TestClient(app)

    # Readiness returns 503 safely without leaking credentials/details
    r_ready = client.get("/api/ready")
    assert r_ready.status_code == 503
    assert r_ready.json() == {"status": "not_ready"}

    # Liveness /api/health remains 200 even when Redis is unavailable
    assert client.get("/api/health").status_code == 200

    # Protected endpoints fail closed with 503 (never silently fall back to memory)
    r_prof = client.get("/api/profile")
    assert r_prof.status_code == 503
    assert "REDIS_URL" not in r_prof.text


def test_invalid_redis_url_and_secret_protection():
    with pytest.raises(redis_client.RedisConfigurationError):
        redis_client.validate_redis_url("http://user:supersecret@bad-host:6379")
    assert redis_client.validate_redis_url("rediss://user:pass@redis.example.com:6380").startswith("rediss://")


def test_production_readiness_200_with_working_redis_and_optional_services_unset(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "rediss://user:secret_pass@redis.internal:6380/0")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("PYTHON_ML_URL", raising=False)
    monkeypatch.setattr(redis_client, "get_redis_client", lambda url_override=None: fake)

    # Also point cached routers at fake Redis
    from app.services import auth_service, profile_service, security
    from app.services.auth_service import RedisAuthStore
    monkeypatch.setattr(auth_service, "_redis_auth_store_instance", RedisAuthStore(client_factory=lambda: fake))
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", RedisSessionStore(client_factory=lambda: fake))
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", RedisSlidingWindowRateLimiter(client_factory=lambda: fake))

    client = TestClient(app)
    r_ready = client.get("/api/ready")
    assert r_ready.status_code == 200
    assert r_ready.json() == {"status": "ready"}

    # Simulated Redis outage -> readiness flips to 503 immediately while /api/health stays 200
    fake.fail_mode = redis.ConnectionError("secret_pass@redis.internal connection refused")
    r_ready_down = client.get("/api/ready")
    assert r_ready_down.status_code == 503
    assert "secret_pass" not in r_ready_down.text
    assert client.get("/api/health").status_code == 200
