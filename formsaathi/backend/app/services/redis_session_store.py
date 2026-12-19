"""
Redis-Backed Persistent Session Store for FormSaathi AI (Milestone 4.7e1).

Provides multi-worker session persistence with:
  - Namespaced keys: formsaathi:session:<session-id>
  - Safe UTF-8 JSON + base64 serialization (no pickle)
  - Redis TTL expiration aligned with DEFAULT_SESSION_TTL
  - Optimistic concurrency (WATCH/MULTI/EXEC) for atomic updates
  - Fail-closed behavior on Redis configuration or connectivity errors
"""

import base64
import json
import logging
import secrets
import time
from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import HTTPException
import redis

from app.models import ApplicantProfile, FormDraftState
from app.services.profile_service import (
    DEFAULT_SESSION_TTL,
    MAX_DRAFTS_PER_SESSION,
    SESSION_ID_PATTERN,
    SessionData,
)
from app.services.redis_client import (
    RedisConfigurationError,
    RedisUnavailableError,
    get_redis_client,
)

logger = logging.getLogger(__name__)

DEFAULT_SESSION_KEY_PREFIX = "formsaathi:session:"
MAX_WATCH_RETRIES = 5


class CorruptedSessionError(ValueError):
    """Raised when a serialized Redis session payload fails structural validation."""


class SessionContentionError(RedisUnavailableError):
    """Raised when Redis WATCH/MULTI/EXEC retries are exhausted under high contention."""


def serialize_session_data(sess: SessionData) -> bytes:
    """Serialize SessionData safely to UTF-8 JSON (binary PDFs/forms base64-encoded)."""
    with sess._lock:
        orig_b64 = (
            base64.b64encode(sess.original_form_bytes).decode("ascii")
            if sess.original_form_bytes is not None
            else None
        )
        drafts_out: Dict[str, Dict[str, Any]] = {}
        for did, entry in sess.generated_drafts.items():
            pdf_b = entry.get("pdf_bytes")
            drafts_out[str(did)] = {
                "pdf_b64": base64.b64encode(pdf_b).decode("ascii") if pdf_b is not None else None,
                "metadata": dict(entry.get("metadata") or {}),
                "created_at": float(entry.get("created_at", time.time())),
            }

        payload = {
            "v": 1,
            "session_id": sess.session_id,
            "owner_user_id": sess.owner_user_id,
            "profile": sess.profile.model_dump(mode="json"),
            "last_errors": dict(sess.last_errors),
            "verified_fields": sorted(sess.verified_fields),
            "field_mappings": dict(sess.field_mappings),
            "detected_form": sess.detected_form,
            "form_draft": sess.form_draft.model_dump(mode="json") if sess.form_draft is not None else None,
            "checklist_overrides": dict(sess.checklist_overrides),
            "action_task_overrides": dict(sess.action_task_overrides),
            "original_form_b64": orig_b64,
            "original_form_filename": sess.original_form_filename,
            "page_ocr_meta": {str(k): dict(v) for k, v in sess.page_ocr_meta.items()},
            "generated_drafts": drafts_out,
            "created_at": float(sess.created_at),
            "last_accessed_at": float(sess.last_accessed_at),
        }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def deserialize_session_data(
    raw_bytes: bytes,
    expected_session_id: str,
    session_cls=SessionData,
) -> SessionData:
    """Validate and reconstruct SessionData from UTF-8 JSON bytes."""
    try:
        if isinstance(raw_bytes, bytes):
            data = json.loads(raw_bytes.decode("utf-8"))
        elif isinstance(raw_bytes, str):
            data = json.loads(raw_bytes)
        else:
            raise CorruptedSessionError("Unsupported Redis payload type.")
        if not isinstance(data, dict):
            raise CorruptedSessionError("Session payload must be a JSON object.")

        sess = session_cls(expected_session_id)
        sess.owner_user_id = data.get("owner_user_id")
        sess.profile = ApplicantProfile.model_validate(data.get("profile") or {})
        sess.last_errors = dict(data.get("last_errors") or {})
        sess.verified_fields = set(data.get("verified_fields") or [])
        sess.field_mappings = dict(data.get("field_mappings") or {})
        sess.detected_form = data.get("detected_form")

        raw_draft = data.get("form_draft")
        sess.form_draft = FormDraftState.model_validate(raw_draft) if raw_draft is not None else None

        sess.checklist_overrides = dict(data.get("checklist_overrides") or {})
        sess.action_task_overrides = dict(data.get("action_task_overrides") or {})

        orig_b64 = data.get("original_form_b64")
        sess.original_form_bytes = (
            base64.b64decode(orig_b64.encode("ascii"), validate=True)
            if orig_b64 is not None
            else None
        )
        sess.original_form_filename = data.get("original_form_filename")

        raw_ocr_meta = data.get("page_ocr_meta") or {}
        sess.page_ocr_meta = {int(k): dict(v) for k, v in raw_ocr_meta.items()}

        raw_drafts = data.get("generated_drafts") or {}
        parsed_drafts: Dict[str, Dict[str, Any]] = {}
        for did, entry in raw_drafts.items():
            pdf_b64 = entry.get("pdf_b64")
            parsed_drafts[str(did)] = {
                "pdf_bytes": (
                    base64.b64decode(pdf_b64.encode("ascii"), validate=True)
                    if pdf_b64 is not None
                    else b""
                ),
                "metadata": dict(entry.get("metadata") or {}),
                "created_at": float(entry.get("created_at", time.time())),
            }
        sess.generated_drafts = parsed_drafts
        sess.created_at = float(data.get("created_at", time.time()))
        sess.last_accessed_at = float(data.get("last_accessed_at", time.time()))
        return sess
    except CorruptedSessionError:
        raise
    except Exception as exc:
        raise CorruptedSessionError("Corrupted session payload in Redis.") from exc


class RedisSessionData(SessionData):
    """
    SessionData subclass that routes every mutation through RedisSessionStore.atomic_update()
    (WATCH/MULTI/EXEC optimistic concurrency) to eliminate lost-update race conditions.
    """

    def __init__(self, session_id: str, store: Optional["RedisSessionStore"] = None):
        object.__setattr__(self, "_store", store)
        object.__setattr__(self, "_persist_enabled", False)
        super().__init__(session_id)
        object.__setattr__(self, "_persist_enabled", store is not None)

    def _sync_from(self, updated: SessionData) -> None:
        with self._lock:
            self.owner_user_id = updated.owner_user_id
            self.profile = updated.profile
            self.last_errors = dict(updated.last_errors)
            self.verified_fields = set(updated.verified_fields)
            self.field_mappings = dict(updated.field_mappings)
            object.__setattr__(self, "detected_form", updated.detected_form)
            self.form_draft = updated.form_draft
            self.checklist_overrides = dict(updated.checklist_overrides)
            self.action_task_overrides = dict(updated.action_task_overrides)
            self.original_form_bytes = updated.original_form_bytes
            self.original_form_filename = updated.original_form_filename
            self.page_ocr_meta = dict(updated.page_ocr_meta)
            self.generated_drafts = dict(updated.generated_drafts)
            self.created_at = updated.created_at
            self.last_accessed_at = updated.last_accessed_at

    def _is_atomic_active(self) -> bool:
        store = object.__getattribute__(self, "_store")
        enabled = object.__getattribute__(self, "_persist_enabled")
        return bool(enabled and store is not None)

    def _atomic_mutate(self, mutator: Callable[[SessionData], None]) -> None:
        store = object.__getattribute__(self, "_store")
        updated = store.atomic_update(self.session_id, mutator)
        if updated is None:
            raise HTTPException(
                status_code=404,
                detail="Session expired or no longer exists.",
            )
        self._sync_from(updated)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "detected_form" and getattr(self, "_persist_enabled", False) and self._is_atomic_active():
            self._atomic_mutate(lambda s: SessionData.__setattr__(s, "detected_form", value))
            return
        super().__setattr__(name, value)

    def touch(self) -> None:
        if not self._is_atomic_active():
            super().touch()
            return
        self._atomic_mutate(lambda s: SessionData.touch(s))

    def update_profile(self, new_profile, errors=None, protect_verified: bool = True):
        if not self._is_atomic_active():
            return super().update_profile(new_profile, errors=errors, protect_verified=protect_verified)
        self._atomic_mutate(
            lambda s: SessionData.update_profile(s, new_profile, errors=errors, protect_verified=protect_verified)
        )
        return self.profile

    def confirm_field_mapping(self, target_field: str, confirmed_value: Any, verify: bool = True):
        if not self._is_atomic_active():
            return super().confirm_field_mapping(target_field, confirmed_value, verify=verify)
        self._atomic_mutate(
            lambda s: SessionData.confirm_field_mapping(s, target_field, confirmed_value, verify=verify)
        )
        return self.profile

    def set_field_mappings(self, items) -> None:
        if not self._is_atomic_active():
            super().set_field_mappings(items)
            return
        self._atomic_mutate(lambda s: SessionData.set_field_mappings(s, items))

    def set_form_draft(self, draft: FormDraftState) -> None:
        if not self._is_atomic_active():
            super().set_form_draft(draft)
            return
        self._atomic_mutate(lambda s: SessionData.set_form_draft(s, draft))

    def set_checklist_override(self, checklist_id: str, data: Dict[str, Any]) -> None:
        if not self._is_atomic_active():
            super().set_checklist_override(checklist_id, data)
            return
        self._atomic_mutate(lambda s: SessionData.set_checklist_override(s, checklist_id, data))

    def set_action_task_override(self, task_id: str, data: Dict[str, Any]) -> None:
        if not self._is_atomic_active():
            super().set_action_task_override(task_id, data)
            return
        self._atomic_mutate(lambda s: SessionData.set_action_task_override(s, task_id, data))

    def set_original_form(self, file_bytes: bytes, filename: str) -> None:
        if not self._is_atomic_active():
            super().set_original_form(file_bytes, filename)
            return
        self._atomic_mutate(lambda s: SessionData.set_original_form(s, file_bytes, filename))

    def set_page_ocr_meta(self, meta: Dict[int, Dict[str, Any]]) -> None:
        if not self._is_atomic_active():
            super().set_page_ocr_meta(meta)
            return
        self._atomic_mutate(lambda s: SessionData.set_page_ocr_meta(s, meta))

    def store_generated_draft(
        self,
        draft_id: str,
        pdf_bytes: bytes,
        metadata: Dict[str, Any],
        max_drafts: int = MAX_DRAFTS_PER_SESSION,
    ) -> None:
        if not self._is_atomic_active():
            super().store_generated_draft(draft_id, pdf_bytes, metadata, max_drafts=max_drafts)
            return
        self._atomic_mutate(
            lambda s: SessionData.store_generated_draft(s, draft_id, pdf_bytes, metadata, max_drafts=max_drafts)
        )

    def reset(self) -> None:
        if not self._is_atomic_active():
            super().reset()
            return
        self._atomic_mutate(lambda s: SessionData.reset(s))


class RedisSessionStore:
    """
    Redis-backed persistent SessionStore for multi-worker FormSaathi deployments.
    Never silently falls back to in-memory storage on Redis failure.
    """

    def __init__(
        self,
        ttl: int = DEFAULT_SESSION_TTL,
        client_factory: Optional[Callable[[], Any]] = None,
        key_prefix: str = DEFAULT_SESSION_KEY_PREFIX,
    ):
        self._ttl = max(1, int(ttl))
        self._client_factory = client_factory or get_redis_client
        self._key_prefix = key_prefix

    def _get_client(self):
        try:
            return self._client_factory()
        except RedisConfigurationError as exc:
            raise RedisUnavailableError("Redis configuration invalid or missing.") from exc
        except Exception as exc:
            raise RedisUnavailableError("Redis client initialization failed.") from exc

    def _key(self, session_id: str) -> str:
        return f"{self._key_prefix}{session_id}"

    @staticmethod
    def generate_session_id() -> str:
        return secrets.token_urlsafe(32)

    @classmethod
    def is_valid_session_id(cls, session_id: Optional[str]) -> bool:
        if not session_id or not isinstance(session_id, str):
            return False
        return bool(SESSION_ID_PATTERN.fullmatch(session_id.strip()))

    def save_session(self, sess: SessionData) -> None:
        client = self._get_client()
        key = self._key(sess.session_id)
        payload = serialize_session_data(sess)
        try:
            client.set(key, payload, ex=self._ttl)
        except redis.RedisError as exc:
            logger.warning("Redis session save failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Session storage temporarily unavailable.") from exc

    def atomic_update(
        self,
        session_id: str,
        mutator: Callable[[SessionData], None],
    ) -> Optional[RedisSessionData]:
        """
        Atomically update a session using Redis WATCH/MULTI/EXEC optimistic locking
        to prevent lost updates across concurrent workers.
        """
        if not self.is_valid_session_id(session_id):
            return None
        clean_id = session_id.strip()
        key = self._key(clean_id)
        client = self._get_client()

        for _ in range(MAX_WATCH_RETRIES):
            try:
                with client.pipeline() as pipe:
                    pipe.watch(key)
                    raw = pipe.get(key)
                    if raw is None:
                        pipe.unwatch()
                        return None
                    sess = deserialize_session_data(
                        raw,
                        clean_id,
                        session_cls=lambda sid: RedisSessionData(sid, store=None),
                    )
                    if (time.time() - sess.last_accessed_at) > self._ttl:
                        pipe.unwatch()
                        client.delete(key)
                        return None
                    mutator(sess)
                    sess.last_accessed_at = time.time()
                    new_payload = serialize_session_data(sess)
                    pipe.multi()
                    pipe.set(key, new_payload, ex=self._ttl)
                    pipe.execute()
                    object.__setattr__(sess, "_store", self)
                    object.__setattr__(sess, "_persist_enabled", True)
                    return sess  # type: ignore[return-value]
            except redis.WatchError:
                continue
            except CorruptedSessionError:
                logger.warning("Corrupted session record encountered during atomic update.")
                return None
            except redis.RedisError as exc:
                logger.warning("Redis atomic update failed failure_category=%s", type(exc).__name__)
                raise RedisUnavailableError("Session storage temporarily unavailable.") from exc

        raise SessionContentionError("Concurrent session update contention limit exceeded.")

    def create_session(self, owner_user_id: Optional[str] = None) -> RedisSessionData:
        session_id = self.generate_session_id()
        sess = RedisSessionData(session_id, store=self)
        object.__setattr__(sess, "owner_user_id", owner_user_id)
        self.save_session(sess)
        return sess

    def get_session(self, session_id: Optional[str]) -> Optional[RedisSessionData]:
        if not self.is_valid_session_id(session_id):
            return None
        clean_id = session_id.strip()  # type: ignore[union-attr]
        client = self._get_client()
        key = self._key(clean_id)
        try:
            raw = client.get(key)
            if raw is None:
                return None
            sess = deserialize_session_data(
                raw,
                clean_id,
                session_cls=lambda sid: RedisSessionData(sid, store=None),
            )
            if (time.time() - sess.last_accessed_at) > self._ttl:
                client.delete(key)
                return None
            # Refresh Redis TTL atomically without overwriting concurrent field mutations
            client.expire(key, self._ttl)
            object.__setattr__(sess, "_store", self)
            object.__setattr__(sess, "_persist_enabled", True)
            return sess  # type: ignore[return-value]
        except CorruptedSessionError:
            logger.warning("Corrupted session payload deleted from Redis.")
            try:
                client.delete(key)
            except Exception:
                pass
            return None
        except redis.RedisError as exc:
            logger.warning("Redis session read failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Session storage temporarily unavailable.") from exc

    def get_or_create_session(self, session_id: Optional[str] = None) -> Tuple[RedisSessionData, bool]:
        existing = self.get_session(session_id)
        if existing is not None:
            return existing, False
        return self.create_session(), True

    def reset_session(self, session_id: str) -> Optional[RedisSessionData]:
        sess = self.get_session(session_id)
        if sess is not None:
            sess.reset()
            return sess
        return None

    def delete_session(self, session_id: str) -> bool:
        if not self.is_valid_session_id(session_id):
            return False
        clean_id = session_id.strip()
        client = self._get_client()
        try:
            deleted = client.delete(self._key(clean_id))
            return bool(deleted)
        except redis.RedisError as exc:
            logger.warning("Redis session delete failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Session storage temporarily unavailable.") from exc

    def cleanup_expired_sessions(self) -> int:
        # Redis TTL automatically expires keys; no manual sweep required.
        return 0

    def active_sessions_count(self) -> int:
        client = self._get_client()
        try:
            count = 0
            cursor = 0
            pattern = f"{self._key_prefix}*"
            while True:
                cursor, keys = client.scan(cursor=cursor, match=pattern, count=200)
                count += len(keys)
                if cursor == 0 or count >= 10000:
                    break
            return count
        except redis.RedisError as exc:
            logger.warning("Redis session count failed failure_category=%s", type(exc).__name__)
            return 0

    def ping(self) -> bool:
        try:
            return bool(self._get_client().ping())
        except Exception:
            return False
