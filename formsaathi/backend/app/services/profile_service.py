"""
Profile State Management and Session Isolation Service for FormSaathi.

Provides secure, thread-safe, isolated per-session profile storage
to eliminate multi-user state collisions and data leakage.
"""

import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from app.models import ApplicantProfile, build_profile_leniently, merge_profiles

# Default session time-to-live: 2 hours (7200 seconds)
DEFAULT_SESSION_TTL = 7200

# Strict regex pattern for validating session IDs (prevents injection / directory traversal)
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


class SessionData:
    """Encapsulates isolated state for a single applicant session with thread-safe mutations."""

    def __init__(self, session_id: str):
        self.session_id: str = session_id
        self._lock = threading.Lock()
        self.profile: ApplicantProfile = ApplicantProfile()
        self.last_errors: Dict[str, str] = {}
        self.verified_fields: set[str] = set()
        self.field_mappings: Dict[str, Dict[str, Any]] = {}
        self.detected_form: Optional[Dict[str, Any]] = None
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

    def reset(self) -> None:
        """Reset profile state to clean defaults while retaining session metadata."""
        with self._lock:
            self.profile = ApplicantProfile()
            self.last_errors = {}
            self.verified_fields = set()
            self.field_mappings = {}
            self.detected_form = None
            self.last_accessed_at = time.time()


class SessionStore:
    """Thread-safe in-memory store for isolated user sessions."""

    def __init__(self, ttl: int = DEFAULT_SESSION_TTL):
        self._sessions: Dict[str, SessionData] = {}
        self._lock = threading.Lock()
        self._ttl = ttl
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

    def create_session(self) -> SessionData:
        """Create and store a new isolated session."""
        with self._lock:
            session_id = self.generate_session_id()
            session = SessionData(session_id)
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
                del self._sessions[clean_id]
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


# Global session store instance
session_store = SessionStore()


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
