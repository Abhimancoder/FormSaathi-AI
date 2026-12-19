"""
Production Authentication & Credential Store for FormSaathi AI (Milestone 4.8c + 4.8e).

Provides:
  - Versioned OWASP-compliant scrypt memory-hard password hashing (v2: N=32768, r=8, p=3)
    with backward-compatible legacy v1 verification and atomic lazy rehashing.
  - Bounded scrypt concurrency to prevent memory exhaustion under concurrent logins.
  - Cryptographically random opaque server-validated session tokens (SHA-256 hashed at rest in Redis).
  - Server-generated CSRF tokens bound to each auth session.
  - InMemoryAuthStore (dev/test) and fail-closed RedisAuthStore (prod/redis mode).
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

import redis

from app.services.redis_client import (
    RedisConfigurationError,
    RedisUnavailableError,
    get_redis_client,
    is_redis_required_for_sessions,
)

logger = logging.getLogger(__name__)

AUTH_SESSION_TTL = 7200  # 2 hours
SCRYPT_HASH_VERSION = "v2"
SCRYPT_N = 32768  # 2^15 (OWASP-recommended baseline with r=8, p=3 -> 32 MiB)
SCRYPT_R = 8
SCRYPT_P = 3
SCRYPT_DKLEN = 32
MAX_PASSWORD_LENGTH = 128
MAX_VERIFY_SCRYPT_MEM = 256 * 1024 * 1024  # 256 MiB safety cap against tampered hashes
_SCRYPT_CONCURRENCY_LIMIT = 4
_SCRYPT_SEMAPHORE = threading.BoundedSemaphore(_SCRYPT_CONCURRENCY_LIMIT)
_V2_PARAMS_PATTERN = re.compile(r"^N=(\d+),r=(\d+),p=(\d+)$")

EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


class AuthError(Exception):
    """Base authentication error."""


class DuplicateAccountError(AuthError):
    """Raised when registering an already-registered email."""


class InvalidCredentialsError(AuthError):
    """Raised on invalid email or password."""


def normalize_email(email: str) -> str:
    if not isinstance(email, str):
        return ""
    return email.strip().lower()


def validate_email_and_password(email: str, password: str) -> Tuple[str, str]:
    norm = normalize_email(email)
    if not norm or len(norm) > 254 or not EMAIL_PATTERN.fullmatch(norm):
        raise ValueError("Please provide a valid email address.")
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        raise ValueError("Password must be between 8 and 128 characters.")
    return norm, password


def _validate_scrypt_params(n: int, r: int, p: int, dklen: int) -> int:
    """Validate scrypt cost parameters and return required memory in bytes."""
    if n < 1024 or (n & (n - 1)) != 0 or n > 131072:
        raise ValueError("Invalid scrypt N parameter.")
    if r < 1 or r > 16 or p < 1 or p > 16:
        raise ValueError("Invalid scrypt r/p parameters.")
    if dklen < 16 or dklen > 64:
        raise ValueError("Invalid scrypt dklen parameter.")
    mem_bytes = 128 * n * r
    if mem_bytes > MAX_VERIFY_SCRYPT_MEM:
        raise ValueError("scrypt memory cost exceeds safety limit.")
    return mem_bytes


def _run_scrypt(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    """Execute hashlib.scrypt with bounded concurrency and explicit maxmem safety."""
    if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError("Password length out of bounds.")
    mem_bytes = _validate_scrypt_params(n, r, p, dklen)
    maxmem = max(32 * 1024 * 1024, mem_bytes * 2)
    with _SCRYPT_SEMAPHORE:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=maxmem,
            dklen=dklen,
        )


def _parse_scrypt_hash(stored_hash: str) -> Optional[Tuple[str, int, int, int, bytes, bytes]]:
    """Parse versioned (v2) or legacy (v1) scrypt hash records; fail closed on malformed input."""
    if not isinstance(stored_hash, str) or not stored_hash or len(stored_hash) > 1024:
        return None
    parts = stored_hash.split("$")
    if parts[0] != "scrypt":
        return None
    try:
        if len(parts) == 5 and parts[1] == SCRYPT_HASH_VERSION:
            m = _V2_PARAMS_PATTERN.fullmatch(parts[2])
            if not m:
                return None
            n, r, p = int(m.group(1)), int(m.group(2)), int(m.group(3))
            salt = base64.b64decode(parts[3].encode("ascii"), validate=True)
            expected = base64.b64decode(parts[4].encode("ascii"), validate=True)
            version = SCRYPT_HASH_VERSION
        elif len(parts) == 6 and parts[1].isdigit() and parts[2].isdigit() and parts[3].isdigit():
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt = base64.b64decode(parts[4].encode("ascii"), validate=True)
            expected = base64.b64decode(parts[5].encode("ascii"), validate=True)
            version = "v1"
        else:
            return None
        if len(salt) < 16 or len(expected) < 16:
            return None
        _validate_scrypt_params(n, r, p, len(expected))
        return version, n, r, p, salt, expected
    except Exception:
        return None


def hash_password(password: str) -> str:
    """Hash a password using the current versioned OWASP scrypt configuration."""
    if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError("Password must be between 1 and 128 characters.")
    salt = secrets.token_bytes(16)
    digest = _run_scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_DKLEN)
    return (
        f"scrypt${SCRYPT_HASH_VERSION}$N={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(digest).decode('ascii')}"
    )


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a versioned (v2) or legacy (v1) scrypt hash."""
    if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
        return False
    parsed = _parse_scrypt_hash(stored_hash)
    if parsed is None:
        return False
    _, n, r, p, salt, expected = parsed
    try:
        computed = _run_scrypt(password, salt, n, r, p, len(expected))
        return hmac.compare_digest(computed, expected)
    except Exception:
        return False


def needs_rehash(stored_hash: str) -> bool:
    """Return True if a valid stored hash uses a legacy format or weaker cost parameters."""
    parsed = _parse_scrypt_hash(stored_hash)
    if parsed is None:
        return False
    version, n, r, p, _, _ = parsed
    if version != SCRYPT_HASH_VERSION:
        return True
    return n < SCRYPT_N or r < SCRYPT_R or p < SCRYPT_P


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _email_index_suffix(norm_email: str) -> str:
    return hashlib.sha256(norm_email.encode("utf-8")).hexdigest()


class InMemoryAuthStore:
    """Thread-safe in-memory auth store for local development and unit tests."""

    def __init__(self, ttl: int = AUTH_SESSION_TTL):
        self._ttl = max(1, int(ttl))
        self._lock = threading.Lock()
        self._users: Dict[str, Dict[str, Any]] = {}
        self._email_idx: Dict[str, str] = {}
        self._tokens: Dict[str, Dict[str, Any]] = {}

    def register_user(self, email: str, password: str) -> Dict[str, Any]:
        norm_email, clean_pw = validate_email_and_password(email, password)
        pw_hash = hash_password(clean_pw)
        with self._lock:
            if norm_email in self._email_idx:
                raise DuplicateAccountError("Account already exists.")
            user_id = f"usr_{secrets.token_hex(12)}"
            now = time.time()
            user = {
                "user_id": user_id,
                "email": norm_email,
                "password_hash": pw_hash,
                "created_at": now,
            }
            self._users[user_id] = user
            self._email_idx[norm_email] = user_id
            return {"user_id": user_id, "email": norm_email, "created_at": now}

    def authenticate_user(self, email: str, password: str) -> Dict[str, Any]:
        norm_email = normalize_email(email)
        if not norm_email or not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
            raise InvalidCredentialsError("Invalid email or password.")
        with self._lock:
            uid = self._email_idx.get(norm_email)
            user = self._users.get(uid) if uid else None
            old_hash = user.get("password_hash", "") if user else ""
            user_id = user.get("user_id", "") if user else ""
            user_email = user.get("email", "") if user else ""
        if not user_id or not verify_password(password, old_hash):
            raise InvalidCredentialsError("Invalid email or password.")
        if needs_rehash(old_hash):
            new_hash = hash_password(password)
            with self._lock:
                current = self._users.get(user_id)
                # Atomic CAS: upgrade only if stored hash still matches what we verified
                if current is not None and current.get("password_hash") == old_hash:
                    current["password_hash"] = new_hash
        return {"user_id": user_id, "email": user_email}

    def create_auth_session(self, user_id: str) -> Dict[str, Any]:
        raw_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        token_hash = _hash_token(raw_token)
        now = time.time()
        record = {
            "user_id": user_id,
            "csrf_token": csrf_token,
            "created_at": now,
            "expires_at": now + self._ttl,
        }
        with self._lock:
            self._tokens[token_hash] = record
        return {
            "token": raw_token,
            "csrf_token": csrf_token,
            "user_id": user_id,
            "expires_in": self._ttl,
        }

    def validate_auth_token(self, raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not raw_token or not isinstance(raw_token, str):
            return None
        clean = raw_token.strip()
        if not TOKEN_PATTERN.fullmatch(clean):
            return None
        token_hash = _hash_token(clean)
        with self._lock:
            rec = self._tokens.get(token_hash)
            if not rec:
                return None
            if time.time() > rec["expires_at"]:
                del self._tokens[token_hash]
                return None
            user = self._users.get(rec["user_id"])
            if not user:
                return None
            return {
                "user_id": user["user_id"],
                "email": user["email"],
                "csrf_token": rec["csrf_token"],
            }

    def revoke_auth_token(self, raw_token: Optional[str]) -> bool:
        if not raw_token or not isinstance(raw_token, str):
            return False
        token_hash = _hash_token(raw_token.strip())
        with self._lock:
            return self._tokens.pop(token_hash, None) is not None

    def ping(self) -> bool:
        return True


class RedisAuthStore:
    """Fail-closed Redis-backed auth store for multi-worker production deployments."""

    def __init__(
        self,
        ttl: int = AUTH_SESSION_TTL,
        client_factory: Optional[Callable[[], Any]] = None,
        key_prefix: str = "formsaathi:auth:",
    ):
        self._ttl = max(1, int(ttl))
        self._client_factory = client_factory or get_redis_client
        self._prefix = key_prefix

    def _get_client(self):
        try:
            return self._client_factory()
        except RedisConfigurationError as exc:
            raise RedisUnavailableError("Redis auth store configuration invalid.") from exc
        except Exception as exc:
            raise RedisUnavailableError("Redis auth store unavailable.") from exc

    def register_user(self, email: str, password: str) -> Dict[str, Any]:
        norm_email, clean_pw = validate_email_and_password(email, password)
        pw_hash = hash_password(clean_pw)
        client = self._get_client()
        email_key = f"{self._prefix}email:{_email_index_suffix(norm_email)}"
        user_id = f"usr_{secrets.token_hex(12)}"
        now = time.time()
        user_doc = json.dumps(
            {
                "user_id": user_id,
                "email": norm_email,
                "password_hash": pw_hash,
                "created_at": now,
            }
        ).encode("utf-8")
        try:
            # Atomic SET NX on email index prevents duplicate registration race
            created = client.set(email_key, user_id.encode("utf-8"), nx=True)
            if not created:
                raise DuplicateAccountError("Account already exists.")
            user_key = f"{self._prefix}user:{user_id}"
            client.set(user_key, user_doc)
            return {"user_id": user_id, "email": norm_email, "created_at": now}
        except DuplicateAccountError:
            raise
        except redis.RedisError as exc:
            logger.warning("Redis user registration failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Authentication service temporarily unavailable.") from exc

    def _cas_upgrade_password_hash(
        self, client: Any, user_key: str, expected_old_hash: str, new_hash: str
    ) -> None:
        """Atomically upgrade a user's password hash in Redis using WATCH/MULTI/EXEC CAS."""
        for _ in range(3):
            pipe = client.pipeline()
            try:
                pipe.watch(user_key)
                raw_latest = pipe.get(user_key)
                if not raw_latest:
                    pipe.unwatch()
                    return
                latest_user = json.loads(raw_latest.decode("utf-8"))
                if latest_user.get("password_hash") != expected_old_hash:
                    # Another concurrent request already upgraded or changed the hash
                    pipe.unwatch()
                    return
                latest_user["password_hash"] = new_hash
                pipe.multi()
                pipe.set(user_key, json.dumps(latest_user).encode("utf-8"))
                pipe.execute()
                return
            except redis.WatchError:
                continue
            finally:
                try:
                    pipe.reset()
                except Exception:
                    pass
        logger.warning("Redis lazy rehash skipped after concurrent contention failure_category=WatchError")

    def authenticate_user(self, email: str, password: str) -> Dict[str, Any]:
        norm_email = normalize_email(email)
        if not norm_email or not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
            raise InvalidCredentialsError("Invalid email or password.")
        client = self._get_client()
        email_key = f"{self._prefix}email:{_email_index_suffix(norm_email)}"
        user_key = ""
        try:
            uid_bytes = client.get(email_key)
            if not uid_bytes:
                raise InvalidCredentialsError("Invalid email or password.")
            uid = uid_bytes.decode("utf-8")
            user_key = f"{self._prefix}user:{uid}"
            raw_user = client.get(user_key)
            if not raw_user:
                raise InvalidCredentialsError("Invalid email or password.")
            user = json.loads(raw_user.decode("utf-8"))
        except InvalidCredentialsError:
            raise
        except redis.RedisError as exc:
            logger.warning("Redis authenticate failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Authentication service temporarily unavailable.") from exc

        old_hash = user.get("password_hash", "")
        if not verify_password(password, old_hash):
            raise InvalidCredentialsError("Invalid email or password.")

        if needs_rehash(old_hash):
            new_hash = hash_password(password)
            try:
                self._cas_upgrade_password_hash(client, user_key, old_hash, new_hash)
            except redis.RedisError as exc:
                logger.warning("Redis lazy rehash failed failure_category=%s", type(exc).__name__)
                raise RedisUnavailableError("Authentication service temporarily unavailable.") from exc

        return {"user_id": user["user_id"], "email": user["email"]}

    def create_auth_session(self, user_id: str) -> Dict[str, Any]:
        raw_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        token_key = f"{self._prefix}token:{_hash_token(raw_token)}"
        now = time.time()
        payload = json.dumps(
            {
                "user_id": user_id,
                "csrf_token": csrf_token,
                "created_at": now,
                "expires_at": now + self._ttl,
            }
        ).encode("utf-8")
        client = self._get_client()
        try:
            client.set(token_key, payload, ex=self._ttl)
            return {
                "token": raw_token,
                "csrf_token": csrf_token,
                "user_id": user_id,
                "expires_in": self._ttl,
            }
        except redis.RedisError as exc:
            logger.warning("Redis auth session create failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Authentication service temporarily unavailable.") from exc

    def validate_auth_token(self, raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not raw_token or not isinstance(raw_token, str):
            return None
        clean = raw_token.strip()
        if not TOKEN_PATTERN.fullmatch(clean):
            return None
        client = self._get_client()
        token_key = f"{self._prefix}token:{_hash_token(clean)}"
        try:
            raw_tok = client.get(token_key)
            if not raw_tok:
                return None
            rec = json.loads(raw_tok.decode("utf-8"))
            if time.time() > float(rec.get("expires_at", 0)):
                client.delete(token_key)
                return None
            raw_user = client.get(f"{self._prefix}user:{rec['user_id']}")
            if not raw_user:
                return None
            user = json.loads(raw_user.decode("utf-8"))
            return {
                "user_id": user["user_id"],
                "email": user["email"],
                "csrf_token": rec["csrf_token"],
            }
        except redis.RedisError as exc:
            logger.warning("Redis auth token validate failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Authentication service temporarily unavailable.") from exc
        except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, ValueError):
            return None

    def revoke_auth_token(self, raw_token: Optional[str]) -> bool:
        if not raw_token or not isinstance(raw_token, str):
            return False
        client = self._get_client()
        token_key = f"{self._prefix}token:{_hash_token(raw_token.strip())}"
        try:
            return bool(client.delete(token_key))
        except redis.RedisError as exc:
            logger.warning("Redis auth revoke failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Authentication service temporarily unavailable.") from exc

    def ping(self) -> bool:
        try:
            return bool(self._get_client().ping())
        except Exception:
            return False


_in_memory_auth_store = InMemoryAuthStore()
_redis_auth_store_instance: Optional[RedisAuthStore] = None
_auth_router_lock = threading.Lock()


def _get_active_auth_store():
    global _redis_auth_store_instance
    if is_redis_required_for_sessions():
        with _auth_router_lock:
            if _redis_auth_store_instance is None:
                _redis_auth_store_instance = RedisAuthStore(ttl=AUTH_SESSION_TTL)
            return _redis_auth_store_instance
    return _in_memory_auth_store


class AuthStoreRouter:
    """Routes auth operations to Redis (prod/redis mode) or in-memory (dev/test)."""

    def register_user(self, email: str, password: str) -> Dict[str, Any]:
        return _get_active_auth_store().register_user(email, password)

    def authenticate_user(self, email: str, password: str) -> Dict[str, Any]:
        return _get_active_auth_store().authenticate_user(email, password)

    def create_auth_session(self, user_id: str) -> Dict[str, Any]:
        return _get_active_auth_store().create_auth_session(user_id)

    def validate_auth_token(self, raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
        return _get_active_auth_store().validate_auth_token(raw_token)

    def revoke_auth_token(self, raw_token: Optional[str]) -> bool:
        return _get_active_auth_store().revoke_auth_token(raw_token)

    def ping(self) -> bool:
        return _get_active_auth_store().ping()


auth_store = AuthStoreRouter()
