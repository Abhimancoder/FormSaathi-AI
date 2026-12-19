"""
Profile State Management and Session Isolation Service for FormSaathi.

Provides secure, thread-safe, isolated per-session profile storage
to eliminate multi-user state collisions and data leakage.
"""

import copy
import hashlib
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

from app.models import (
    ApplicantProfile,
    FormDraftState,
    build_profile_leniently,
    merge_profiles,
)

# Default session time-to-live: 2 hours (7200 seconds)
DEFAULT_SESSION_TTL = 7200
MAX_DRAFTS_PER_SESSION = 5
DEFAULT_MAX_ACTIVE_SESSIONS = 100


def parse_max_active_sessions(raw_value: Optional[str] = None, default: int = DEFAULT_MAX_ACTIVE_SESSIONS) -> int:
    """
    Safely parse FORMSAATHI_MAX_ACTIVE_SESSIONS as a positive integer.
    Falls back to `default` (100) with a warning for invalid, empty, zero, or negative values.
    """
    env_val = os.getenv("FORMSAATHI_MAX_ACTIVE_SESSIONS") if raw_value is None else raw_value
    if env_val is None:
        return default

    stripped = str(env_val).strip()
    if not stripped:
        logger.warning(
            "Invalid FORMSAATHI_MAX_ACTIVE_SESSIONS (empty string); falling back to default %d.",
            default,
        )
        return default

    try:
        parsed = int(stripped)
    except ValueError:
        logger.warning(
            "Invalid FORMSAATHI_MAX_ACTIVE_SESSIONS=%r (non-integer); falling back to default %d.",
            env_val,
            default,
        )
        return default

    if parsed <= 0:
        logger.warning(
            "Invalid FORMSAATHI_MAX_ACTIVE_SESSIONS=%d (must be positive); falling back to default %d.",
            parsed,
            default,
        )
        return default

    return parsed


MAX_ACTIVE_SESSIONS = parse_max_active_sessions()

# Strict regex pattern for validating session IDs (prevents injection / directory traversal)
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


class SessionData:
    """Encapsulates isolated state for a single applicant session with thread-safe mutations."""

    def __init__(self, session_id: str, owner_user_id: Optional[str] = None):
        self.session_id: str = session_id
        self.owner_user_id: Optional[str] = owner_user_id
        self._lock = threading.Lock()
        self.profile: ApplicantProfile = ApplicantProfile()
        self.last_errors: Dict[str, str] = {}
        self.verified_fields: set[str] = set()
        self.field_mappings: Dict[str, Dict[str, Any]] = {}
        self.detected_form: Optional[Dict[str, Any]] = None
        self.form_draft: Optional[FormDraftState] = None
        self.checklist_overrides: Dict[str, Dict[str, Any]] = {}
        self.action_task_overrides: Dict[str, Dict[str, Any]] = {}
        self.original_form_bytes: Optional[bytes] = None
        self.original_form_filename: Optional[str] = None
        self.page_ocr_meta: Dict[int, Dict[str, Any]] = {}
        self.generated_drafts: Dict[str, Dict[str, Any]] = {}
        self.created_at: float = time.time()
        self.last_accessed_at: float = time.time()

    def touch(self) -> None:
        """Update last accessed timestamp thread-safely."""
        with self._lock:
            self.last_accessed_at = time.time()

    def is_expired(self, ttl: int = DEFAULT_SESSION_TTL) -> bool:
        """Check if session has expired."""
        with self._lock:
            return (time.time() - self.last_accessed_at) > ttl

    def update_profile(
        self,
        new_profile: ApplicantProfile,
        errors: Optional[Dict[str, str]] = None,
        protect_verified: bool = True
    ) -> ApplicantProfile:
        """Atomically merge incoming profile changes while optionally protecting verified fields."""
        with self._lock:
            if protect_verified and self.verified_fields:
                # Retain verified field values from current profile
                preserved = {}
                for v_field in self.verified_fields:
                    parts = v_field.split(".", 1)
                    if len(parts) == 2:
                        sec, fld = parts
                        sec_obj = getattr(self.profile, sec, None)
                        if sec_obj and hasattr(sec_obj, fld):
                            preserved[v_field] = getattr(sec_obj, fld)

                merged = merge_profiles(self.profile, new_profile)
                merged_dict = merged.model_dump()
                for v_field, preserved_val in preserved.items():
                    sec, fld = v_field.split(".", 1)
                    if sec in merged_dict and preserved_val is not None:
                        merged_dict[sec][fld] = preserved_val
                self.profile = ApplicantProfile.model_validate(merged_dict)
            else:
                self.profile = merge_profiles(self.profile, new_profile)

            if errors is not None:
                self.last_errors = errors
            self.last_accessed_at = time.time()
            return self.profile

    def confirm_field_mapping(
        self,
        target_field: str,
        confirmed_value: Any,
        verify: bool = True
    ) -> ApplicantProfile:
        """
        Confirm or manually correct a field value and optionally mark it verified.
        Ensures invalid values that fail Pydantic validation are NEVER added to verified_fields.
        """
        with self._lock:
            parts = target_field.split(".", 1)
            if len(parts) == 2:
                sec, fld = parts
                profile_dict = self.profile.model_dump()
                if sec in profile_dict:
                    profile_dict[sec][fld] = confirmed_value
                    # Build profile through lenient validation
                    updated_profile, errs = build_profile_leniently(profile_dict)
                    self.profile = updated_profile
                    if errs:
                        self.last_errors.update(errs)
                        if target_field in errs:
                            self.verified_fields.discard(target_field)
                    else:
                        self.last_errors.pop(target_field, None)

                    # Only verify if valid non-null value exists and no error occurred on this field
                    field_val = getattr(getattr(self.profile, sec, None), fld, None)
                    if verify and target_field not in errs and field_val is not None:
                        self.verified_fields.add(target_field)
                    elif target_field in errs or field_val is None:
                        self.verified_fields.discard(target_field)
            self.last_accessed_at = time.time()
            return self.profile

    def set_field_mappings(self, items: List[Any]) -> None:
        """Store field mappings for this session."""
        with self._lock:
            for item in items:
                key = item.target_field if hasattr(item, "target_field") else item.get("target_field")
                data = item.model_dump() if hasattr(item, "model_dump") else item
                if key:
                    self.field_mappings[key] = data
            self.last_accessed_at = time.time()

    def get_field_mappings(self) -> List[Dict[str, Any]]:
        """Retrieve current field mapping proposals."""
        with self._lock:
            return list(self.field_mappings.values())

    def get_profile_snapshot(self) -> ApplicantProfile:
        """Return a thread-safe deep copy snapshot of current applicant profile."""
        with self._lock:
            return self.profile.model_copy(deep=True)

    def set_form_draft(self, draft: FormDraftState) -> None:
        """Store form draft state thread-safely."""
        with self._lock:
            self.form_draft = draft
            self.last_accessed_at = time.time()

    def get_form_draft(self) -> Optional[FormDraftState]:
        """Retrieve current form draft state thread-safely."""
        with self._lock:
            return self.form_draft.model_copy(deep=True) if self.form_draft else None

    def set_checklist_override(self, checklist_id: str, data: Dict[str, Any]) -> None:
        """Store status override for a document checklist item."""
        with self._lock:
            self.checklist_overrides[checklist_id] = data
            self.last_accessed_at = time.time()

    def get_checklist_overrides(self) -> Dict[str, Dict[str, Any]]:
        """Retrieve all document checklist status overrides."""
        with self._lock:
            return dict(self.checklist_overrides)

    def set_action_task_override(self, task_id: str, data: Dict[str, Any]) -> None:
        """Store status override for an applicant action task."""
        with self._lock:
            self.action_task_overrides[task_id] = data
            self.last_accessed_at = time.time()

    def get_action_task_overrides(self) -> Dict[str, Dict[str, Any]]:
        """Retrieve all applicant action task status overrides."""
        with self._lock:
            return dict(self.action_task_overrides)

    def set_original_form(self, file_bytes: bytes, filename: str) -> None:
        """Store original uploaded form template bytes and clear stale OCR metadata."""
        with self._lock:
            self.original_form_bytes = bytes(file_bytes)
            self.original_form_filename = filename
            self.page_ocr_meta = {}
            self.last_accessed_at = time.time()

    def get_original_form(self) -> Tuple[Optional[bytes], Optional[str]]:
        """Retrieve original uploaded form template bytes and filename."""
        with self._lock:
            return self.original_form_bytes, self.original_form_filename

    def set_page_ocr_meta(self, meta: Dict[int, Dict[str, Any]]) -> None:
        """Store per-page OCR metadata (skew_angle_deg, dimensions, rotation) thread-safely."""
        with self._lock:
            self.page_ocr_meta = {int(k): dict(v) for k, v in (meta or {}).items()}
            self.last_accessed_at = time.time()

    def get_page_ocr_meta(self) -> Dict[int, Dict[str, Any]]:
        """Retrieve per-page OCR metadata copy thread-safely."""
        with self._lock:
            return {int(k): dict(v) for k, v in self.page_ocr_meta.items()}

    def store_generated_draft(
        self,
        draft_id: str,
        pdf_bytes: bytes,
        metadata: Dict[str, Any],
        max_drafts: int = MAX_DRAFTS_PER_SESSION,
    ) -> None:
        """Store generated draft PDF bytes and metadata strictly inside this session, evicting oldest if over cap."""
        with self._lock:
            while len(self.generated_drafts) >= max(1, max_drafts) and draft_id not in self.generated_drafts:
                oldest_id = min(
                    self.generated_drafts.items(),
                    key=lambda kv: kv[1].get("created_at", 0.0),
                )[0]
                del self.generated_drafts[oldest_id]

            self.generated_drafts[draft_id] = {
                "pdf_bytes": bytes(pdf_bytes),
                "metadata": dict(metadata),
                "created_at": time.time(),
            }
            self.last_accessed_at = time.time()

    def _compute_draft_revision_hash_unlocked(self) -> str:
        """Internal helper computing deterministic SHA-256 hash without re-acquiring self._lock."""
        h = hashlib.sha256()
        if self.original_form_bytes:
            h.update(hashlib.sha256(self.original_form_bytes).digest())
        h.update((self.original_form_filename or "").encode("utf-8", errors="replace"))
        if self.form_draft is not None:
            h.update((self.form_draft.form_id or "").encode("utf-8", errors="replace"))
            h.update((self.form_draft.filename or "").encode("utf-8", errors="replace"))
            for fld in self.form_draft.fields:
                is_ver = bool(fld.provenance and fld.provenance.is_profile_verified)
                src_t = fld.provenance.source_type if fld.provenance else ""
                parts = (
                    fld.field_id,
                    str(fld.final_value or ""),
                    str(fld.suggested_value or ""),
                    fld.status.value if hasattr(fld.status, "value") else str(fld.status),
                    str(bool(fld.has_conflict)),
                    str(bool(fld.is_locked)),
                    str(bool(fld.requires_review)),
                    str(bool(fld.is_required)),
                    str(is_ver),
                    str(src_t),
                )
                h.update("|".join(parts).encode("utf-8", errors="replace"))
        return h.hexdigest()[:32]

    def compute_draft_revision_hash(self) -> str:
        """
        Compute a deterministic SHA-256 hash of the current draft fields and original form
        so stale applicant confirmations are invalidated whenever fields, conflicts, or form bytes change.
        """
        with self._lock:
            return self._compute_draft_revision_hash_unlocked()

    def snapshot_for_pdf_generation(
        self,
    ) -> Tuple[
        Optional[FormDraftState],
        Optional[bytes],
        Optional[str],
        Dict[int, Dict[str, Any]],
        str,
        Optional[Dict[str, Any]],
        ApplicantProfile,
    ]:
        """
        Atomically snapshot draft, original form bytes, OCR metadata, revision hash,
        detected_form, and profile under one lock to prevent TOCTOU race conditions.
        """
        with self._lock:
            draft_copy = self.form_draft.model_copy(deep=True) if self.form_draft else None
            orig_bytes = bytes(self.original_form_bytes) if self.original_form_bytes is not None else None
            orig_name = self.original_form_filename
            ocr_meta = {int(k): dict(v) for k, v in self.page_ocr_meta.items()}
            rev_hash = self._compute_draft_revision_hash_unlocked()
            detected_form_copy = copy.deepcopy(self.detected_form) if self.detected_form is not None else None
            profile_copy = self.profile.model_copy(deep=True)
            self.last_accessed_at = time.time()
            return draft_copy, orig_bytes, orig_name, ocr_meta, rev_hash, detected_form_copy, profile_copy

    def get_generated_draft(self, draft_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve generated draft PDF bytes and metadata from this session only."""
        with self._lock:
            entry = self.generated_drafts.get(draft_id)
            return dict(entry) if entry else None

    def reset(self) -> None:
        """Reset profile state to clean defaults while retaining session metadata."""
        with self._lock:
            self.profile = ApplicantProfile()
            self.last_errors = {}
            self.verified_fields = set()
            self.field_mappings = {}
            self.detected_form = None
            self.form_draft = None
            self.checklist_overrides = {}
            self.action_task_overrides = {}
            self.original_form_bytes = None
            self.original_form_filename = None
            self.page_ocr_meta = {}
            self.generated_drafts = {}
            self.last_accessed_at = time.time()


class SessionStore:
    """Thread-safe in-memory store for isolated user sessions with bounded global capacity."""

    def __init__(self, ttl: int = DEFAULT_SESSION_TTL, max_sessions: Optional[int] = None):
        self._sessions: Dict[str, SessionData] = {}
        self._lock = threading.Lock()
        self._ttl = ttl
        if max_sessions is None:
            self._max_sessions = MAX_ACTIVE_SESSIONS
        elif max_sessions <= 0:
            logger.warning("Invalid max_sessions=%r; falling back to %d.", max_sessions, DEFAULT_MAX_ACTIVE_SESSIONS)
            self._max_sessions = DEFAULT_MAX_ACTIVE_SESSIONS
        else:
            self._max_sessions = int(max_sessions)
        self._access_counter: int = 0

    @staticmethod
    def generate_session_id() -> str:
        """Generate a cryptographically secure, unpredictable session ID."""
        return secrets.token_urlsafe(32)

    @classmethod
    def is_valid_session_id(cls, session_id: Optional[str]) -> bool:
        """Validate session ID format to reject arbitrary or malformed inputs."""
        if not session_id or not isinstance(session_id, str):
            return False
        return bool(SESSION_ID_PATTERN.fullmatch(session_id.strip()))

    def _evict_expired_and_enforce_cap_unlocked(self) -> None:
        """Purge expired sessions first; if still at global capacity, evict least-recently-accessed session."""
        now = time.time()
        expired = [
            sid for sid, s in self._sessions.items()
            if (now - s.last_accessed_at) > self._ttl
        ]
        for sid in expired:
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                sess.reset()

        while len(self._sessions) >= self._max_sessions:
            oldest_sid = min(
                self._sessions.items(),
                key=lambda kv: kv[1].last_accessed_at,
            )[0]
            evicted = self._sessions.pop(oldest_sid, None)
            if evicted is not None:
                evicted.reset()

    def create_session(self, owner_user_id: Optional[str] = None) -> SessionData:
        """Create and store a new isolated session under global capacity bounds."""
        with self._lock:
            self._evict_expired_and_enforce_cap_unlocked()
            session_id = self.generate_session_id()
            session = SessionData(session_id, owner_user_id=owner_user_id)
            self._sessions[session_id] = session
            return session

    def get_session(self, session_id: Optional[str]) -> Optional[SessionData]:
        """
        Retrieve an active session by ID.
        Returns None if session does not exist, is invalid, or has expired.
        """
        if not self.is_valid_session_id(session_id):
            return None

        clean_id = session_id.strip() # type: ignore
        with self._lock:
            session = self._sessions.get(clean_id)
            if not session:
                return None

            if session.is_expired(self._ttl):
                evicted = self._sessions.pop(clean_id, None)
                if evicted is not None:
                    evicted.reset()
                return None

            session.touch()
            return session

    def get_or_create_session(self, session_id: Optional[str] = None) -> Tuple[SessionData, bool]:
        """
        Retrieve existing valid session or create a new one.
        Periodically purges expired sessions to eliminate memory bloat (VULN-3).
        Returns (SessionData, was_newly_created).
        """
        with self._lock:
            self._access_counter += 1
            if self._access_counter % 20 == 0:
                now = time.time()
                expired = [
                    sid for sid, s in self._sessions.items()
                    if (now - s.last_accessed_at) > self._ttl
                ]
                for sid in expired:
                    del self._sessions[sid]

        existing = self.get_session(session_id)
        if existing:
            return existing, False

        new_session = self.create_session()
        return new_session, True

    def reset_session(self, session_id: str) -> Optional[SessionData]:
        """Reset only the specified session's profile state."""
        session = self.get_session(session_id)
        if session:
            session.reset()
            return session
        return None

    def delete_session(self, session_id: str) -> bool:
        """Explicitly purge a session."""
        if not self.is_valid_session_id(session_id):
            return False

        clean_id = session_id.strip()
        with self._lock:
            if clean_id in self._sessions:
                del self._sessions[clean_id]
                return True
            return False

    def cleanup_expired_sessions(self) -> int:
        """Purge all expired sessions to reclaim memory. Returns purged count."""
        with self._lock:
            now = time.time()
            expired_keys = [
                sid for sid, s in self._sessions.items()
                if (now - s.last_accessed_at) > self._ttl
            ]
            for sid in expired_keys:
                del self._sessions[sid]
            return len(expired_keys)

    def active_sessions_count(self) -> int:
        """Return count of active sessions."""
        with self._lock:
            return len(self._sessions)


# Global session store instance (routes dynamically to Redis in production/redis mode, or in-memory in dev/test)
_in_memory_session_store = SessionStore()
_redis_session_store_instance = None
_store_router_lock = threading.Lock()


def _get_active_session_store():
    global _redis_session_store_instance
    from app.services.redis_client import is_redis_required_for_sessions

    if is_redis_required_for_sessions():
        with _store_router_lock:
            if _redis_session_store_instance is None:
                from app.services.redis_session_store import RedisSessionStore

                _redis_session_store_instance = RedisSessionStore(ttl=DEFAULT_SESSION_TTL)
            return _redis_session_store_instance
    return _in_memory_session_store


class SessionStoreRouter:
    """Routes session store operations to Redis (prod/redis mode) or in-memory (dev/test)."""

    @staticmethod
    def generate_session_id() -> str:
        return SessionStore.generate_session_id()

    @classmethod
    def is_valid_session_id(cls, session_id: Optional[str]) -> bool:
        return SessionStore.is_valid_session_id(session_id)

    def create_session(self, owner_user_id: Optional[str] = None):
        return _get_active_session_store().create_session(owner_user_id=owner_user_id)

    def get_session(self, session_id: Optional[str]):
        return _get_active_session_store().get_session(session_id)

    def get_or_create_session(self, session_id: Optional[str] = None):
        return _get_active_session_store().get_or_create_session(session_id)

    def reset_session(self, session_id: str):
        return _get_active_session_store().reset_session(session_id)

    def delete_session(self, session_id: str) -> bool:
        return _get_active_session_store().delete_session(session_id)

    def cleanup_expired_sessions(self) -> int:
        return _get_active_session_store().cleanup_expired_sessions()

    def active_sessions_count(self) -> int:
        return _get_active_session_store().active_sessions_count()

    def __getattr__(self, name: str):
        return getattr(_get_active_session_store(), name)

    def ping(self) -> bool:
        store = _get_active_session_store()
        if hasattr(store, "ping"):
            return bool(store.ping())
        return True


session_store = SessionStoreRouter()


# ---------------------------------------------------------------------------
# ProfileManager Facade (maintains backward compatibility while enforcing sessions)
# ---------------------------------------------------------------------------

class ProfileManager:
    """
    Facade providing backward-compatible access to profile operations
    while delegating to isolated SessionStore.
    """

    def __init__(self, store: SessionStore):
        self._store = store
        self._default_session_id = "default-fallback-session-key-000000"

    def _ensure_session(self, session_id: Optional[str]) -> SessionData:
        """Helper to resolve or create session."""
        if not session_id:
            # Fallback for unauthenticated direct calls / legacy tests
            session = self._store.get_session(self._default_session_id)
            if not session:
                with self._store._lock:
                    session = SessionData(self._default_session_id)
                    self._store._sessions[self._default_session_id] = session
            return session

        session, _ = self._store.get_or_create_session(session_id)
        return session

    def get_profile(self, session_id: Optional[str] = None) -> ApplicantProfile:
        return self._ensure_session(session_id).profile

    def update_with_raw_dict(
        self, raw_data: Dict[str, Any], session_id: Optional[str] = None
    ) -> Tuple[ApplicantProfile, Dict[str, str]]:
        session = self._ensure_session(session_id)
        new_profile, errors = build_profile_leniently(raw_data)
        updated = session.update_profile(new_profile, errors)
        return updated, errors

    def update_with_profile(
        self, new_profile: ApplicantProfile, session_id: Optional[str] = None
    ) -> ApplicantProfile:
        session = self._ensure_session(session_id)
        return session.update_profile(new_profile)

    def reset_profile(self, session_id: Optional[str] = None) -> ApplicantProfile:
        session = self._ensure_session(session_id)
        session.reset()
        return session.profile

    def get_last_errors(self, session_id: Optional[str] = None) -> Dict[str, str]:
        return self._ensure_session(session_id).last_errors

    def get_missing_fields(self, session_id: Optional[str] = None) -> List[str]:
        return self._ensure_session(session_id).profile.missing_fields()

    def get_completion_percentage(self, session_id: Optional[str] = None) -> int:
        return self._ensure_session(session_id).profile.completion_percentage()


profile_manager = ProfileManager(session_store)
