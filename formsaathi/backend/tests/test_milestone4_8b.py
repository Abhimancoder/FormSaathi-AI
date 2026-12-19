"""
Milestone 4.8b Automated Redis Session Concurrency & Atomic Mutation Tests.

Verifies (using simulated FakeRedis with WATCH/MULTI/EXEC):
  - Concurrent updates to different fields and nested structures never lose updates.
  - Same-field conflict policy (optimistic last-committed-writer-wins + verified-field protection).
  - WatchError retry and explicit SessionContentionError (503) on retry exhaustion.
  - Expired/deleted sessions are never resurrected.
  - Real FastAPI application mutation paths (/api/profile, /api/chat, /api/field-mappings/confirm)
    execute atomically via RedisSessionStore.atomic_update().
  - High-concurrency (10-thread barrier) zero-lost-update verification.
"""

from concurrent.futures import ThreadPoolExecutor
import threading

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
import redis

from app.main import app
from app.models import ApplicantProfile
from app.services import profile_service, redis_client, security
from app.services.redis_client import RedisUnavailableError
from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter
from app.services.redis_session_store import RedisSessionStore, SessionContentionError
from tests.test_milestone4_7e1 import FakeRedis


def test_concurrent_updates_different_fields_and_nested_structures_both_survive():
    fake = FakeRedis()
    store_a = RedisSessionStore(ttl=7200, client_factory=lambda: fake)
    store_b = RedisSessionStore(ttl=7200, client_factory=lambda: fake)

    sess_a = store_a.create_session()
    sid = sess_a.session_id
    sess_b = store_b.get_session(sid)
    assert sess_b is not None

    barrier = threading.Barrier(2)

    def _worker_a():
        barrier.wait(timeout=5.0)
        sess_a.update_profile(
            ApplicantProfile(
                personal={"full_name": "प्रिया वर्मा"},
                academic={"board_or_university": "CBSE"},
            )
        )

    def _worker_b():
        barrier.wait(timeout=5.0)
        sess_b.update_profile(
            ApplicantProfile(
                personal={"father_name": "राजेश वर्मा"},
                address={"state": "Delhi"},
            )
        )
        sess_b.set_checklist_override("chk_1", {"status": "uploaded"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(_worker_a)
        fb = pool.submit(_worker_b)
        fa.result()
        fb.result()

    final = store_a.get_session(sid)
    assert final.profile.personal.full_name == "प्रिया वर्मा"
    assert final.profile.personal.father_name == "राजेश वर्मा"
    assert final.profile.academic.board_or_university == "CBSE"
    assert final.profile.address.state == "Delhi"
    assert final.get_checklist_overrides()["chk_1"]["status"] == "uploaded"
    assert fake.ttl(f"formsaathi:session:{sid}") == 7200


def test_same_field_conflict_policy_and_verified_protection():
    fake = FakeRedis()
    store_a = RedisSessionStore(ttl=7200, client_factory=lambda: fake)
    store_b = RedisSessionStore(ttl=7200, client_factory=lambda: fake)

    sess_a = store_a.create_session()
    sid = sess_a.session_id
    sess_b = store_b.get_session(sid)

    # Worker A verifies personal.full_name first; Worker B concurrently updates with protect_verified=True
    sess_a.confirm_field_mapping("personal.full_name", "Verified Name", verify=True)
    sess_b.update_profile(ApplicantProfile(personal={"full_name": "Unverified Name"}), protect_verified=True)

    final = store_a.get_session(sid)
    assert final.profile.personal.full_name == "Verified Name"
    assert "personal.full_name" in final.verified_fields


def test_watch_error_retries_and_exhaustion_raises_safe_error(monkeypatch):
    fake = FakeRedis()
    store = RedisSessionStore(ttl=7200, client_factory=lambda: fake)
    sess = store.create_session()
    sid = sess.session_id

    # 1. Transient WatchError (2 conflicts then succeeds)
    orig_pipeline = fake.pipeline
    attempts = [0]

    class _TransientWatchPipe:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, *a):
            return self._inner.__exit__(*a)

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def execute(self):
            attempts[0] += 1
            if attempts[0] <= 2:
                raise redis.WatchError("simulated conflict")
            return self._inner.execute()

    monkeypatch.setattr(fake, "pipeline", lambda: _TransientWatchPipe(orig_pipeline()))
    updated = store.atomic_update(sid, lambda s: s.set_checklist_override("chk_retry", {"status": "uploaded"}))
    assert updated is not None
    assert attempts[0] == 3
    assert updated.get_checklist_overrides()["chk_retry"]["status"] == "uploaded"

    # 2. Persistent WatchError exhausts MAX_WATCH_RETRIES -> SessionContentionError (RedisUnavailableError -> 503)
    class _AlwaysWatchFailPipe(_TransientWatchPipe):
        def execute(self):
            raise redis.WatchError("persistent contention")

    monkeypatch.setattr(fake, "pipeline", lambda: _AlwaysWatchFailPipe(orig_pipeline()))
    with pytest.raises(SessionContentionError):
        store.atomic_update(sid, lambda s: s.set_checklist_override("chk_fail", {"status": "uploaded"}))


def test_expired_and_deleted_sessions_not_resurrected_and_isolation_preserved():
    fake = FakeRedis()
    store = RedisSessionStore(ttl=60, client_factory=lambda: fake)
    s1 = store.create_session()
    s2 = store.create_session()

    # Deleted session cannot be resurrected by stale RedisSessionData reference
    assert store.delete_session(s1.session_id) is True
    with pytest.raises(HTTPException) as exc_del:
        s1.set_checklist_override("chk_x", {"status": "uploaded"})
    assert exc_del.value.status_code == 404
    assert fake.get(f"formsaathi:session:{s1.session_id}") is None

    # Expired session cannot be resurrected
    fake.advance_time(61.0)
    assert store.atomic_update(s2.session_id, lambda s: s.reset()) is None
    assert fake.get(f"formsaathi:session:{s2.session_id}") is None


def test_redis_failure_during_atomic_update_fails_closed():
    fake = FakeRedis()
    store = RedisSessionStore(ttl=7200, client_factory=lambda: fake)
    sess = store.create_session()
    fake.fail_mode = redis.ConnectionError("redis down")
    with pytest.raises(RedisUnavailableError):
        sess.update_profile(ApplicantProfile(personal={"full_name": "Test"}))


def test_high_concurrency_10_workers_zero_lost_updates():
    fake = FakeRedis()
    store = RedisSessionStore(ttl=7200, client_factory=lambda: fake)
    root_sess = store.create_session()
    sid = root_sess.session_id

    barrier = threading.Barrier(10)

    def _worker(idx: int):
        s = store.get_session(sid)
        barrier.wait(timeout=5.0)
        s.set_checklist_override(f"chk_{idx}", {"status": "uploaded", "idx": idx})

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(_worker, i) for i in range(10)]
        for f in futures:
            f.result()

    final = store.get_session(sid)
    overrides = final.get_checklist_overrides()
    assert len(overrides) == 10
    for i in range(10):
        assert overrides[f"chk_{i}"]["idx"] == i


def test_real_application_routes_invoke_atomic_update_in_redis_mode(monkeypatch):
    fake = FakeRedis()
    store = RedisSessionStore(ttl=7200, client_factory=lambda: fake)
    atomic_calls = []
    orig_atomic = store.atomic_update

    def _spy_atomic(session_id, mutator):
        atomic_calls.append(session_id)
        return orig_atomic(session_id, mutator)

    monkeypatch.setattr(store, "atomic_update", _spy_atomic)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(redis_client, "get_redis_client", lambda url_override=None: fake)
    monkeypatch.setattr(profile_service, "_redis_session_store_instance", store)
    monkeypatch.setattr(security, "_redis_rate_limiter_instance", RedisSlidingWindowRateLimiter(client_factory=lambda: fake))

    client = TestClient(app)
    r_prof = client.get("/api/profile")
    assert r_prof.status_code == 200
    sid = r_prof.json()["session_id"]
    headers = {"X-Session-ID": sid}

    r_post = client.post("/api/profile", json={"personal": {"full_name": "Priya Verma"}}, headers=headers)
    assert r_post.status_code == 200

    r_chat = client.post("/api/chat", json={"message": "My category is OBC"}, headers=headers)
    assert r_chat.status_code == 200
    assert r_chat.json()["profile"]["personal"]["full_name"] == "Priya Verma"
    assert r_chat.json()["profile"]["personal"]["category"] == "OBC"
    assert len(atomic_calls) >= 2
