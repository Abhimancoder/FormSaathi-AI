"""
Managed Redis Client Lifecycle & Configuration Service (Milestone 4.7e1).

Provides:
  - Provider-independent REDIS_URL validation (redis:// and rediss:// TLS).
  - Bounded connection pool and connect/socket timeouts.
  - Safe error handling (never logs credentials or hostnames).
  - Clean shutdown lifecycle hook.
"""

import logging
import os
import threading
from typing import Optional
from urllib.parse import urlparse

import redis

logger = logging.getLogger(__name__)

DEFAULT_REDIS_CONNECT_TIMEOUT = 5.0
DEFAULT_REDIS_SOCKET_TIMEOUT = 5.0
DEFAULT_REDIS_MAX_CONNECTIONS = 20


class RedisConfigurationError(RuntimeError):
    """Raised when Redis is required but REDIS_URL is missing or invalid."""


class RedisUnavailableError(RuntimeError):
    """Raised when a required Redis operation fails due to connectivity/availability."""


def _parse_bounded_float(name: str, default: float, min_val: float = 0.5, max_val: float = 30.0) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        logger.warning("Invalid float env %s; using default %.1f.", name, default)
        return default
    if not (min_val <= val <= max_val):
        logger.warning("Out-of-bounds env %s; using default %.1f.", name, default)
        return default
    return val


def _parse_bounded_int(name: str, default: int, min_val: int = 2, max_val: int = 200) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        logger.warning("Invalid int env %s; using default %d.", name, default)
        return default
    if not (min_val <= val <= max_val):
        logger.warning("Out-of-bounds env %s; using default %d.", name, default)
        return default
    return val


def validate_redis_url(raw_url: Optional[str]) -> str:
    """Validate that REDIS_URL is a well-formed redis:// or rediss:// URL."""
    if not raw_url or not isinstance(raw_url, str) or not raw_url.strip():
        raise RedisConfigurationError("REDIS_URL is required for Redis storage backend.")
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("redis", "rediss") or not parsed.hostname:
        raise RedisConfigurationError("REDIS_URL must use redis:// or rediss:// with a valid host.")
    return url


def is_redis_required_for_sessions() -> bool:
    env = (os.getenv("ENV") or "development").strip().lower()
    is_prod = env in ("prod", "production")
    backend = (os.getenv("SESSION_STORAGE_BACKEND") or "").strip().lower()
    if is_prod:
        if backend and backend != "redis":
            logger.warning("SESSION_STORAGE_BACKEND=%r ignored in production; enforcing redis.", backend)
        return True
    return backend == "redis"


def is_redis_required_for_rate_limit() -> bool:
    env = (os.getenv("ENV") or "development").strip().lower()
    is_prod = env in ("prod", "production")
    backend = (os.getenv("RATE_LIMIT_STORAGE_BACKEND") or "").strip().lower()
    if is_prod:
        if backend and backend != "redis":
            logger.warning("RATE_LIMIT_STORAGE_BACKEND=%r ignored in production; enforcing redis.", backend)
        return True
    return backend == "redis"


_client_lock = threading.Lock()
_cached_url: Optional[str] = None
_cached_client: Optional[redis.Redis] = None


def get_redis_client(url_override: Optional[str] = None) -> redis.Redis:
    """
    Return a shared, pooled Redis client configured with bounded timeouts.
    Raises RedisConfigurationError if REDIS_URL is missing or invalid.
    """
    global _cached_url, _cached_client
    url = validate_redis_url(url_override if url_override is not None else os.getenv("REDIS_URL"))

    with _client_lock:
        if _cached_client is not None and _cached_url == url:
            return _cached_client

        if _cached_client is not None:
            try:
                _cached_client.close()
            except Exception:
                pass
            _cached_client = None

        connect_timeout = _parse_bounded_float("REDIS_CONNECT_TIMEOUT_SECONDS", DEFAULT_REDIS_CONNECT_TIMEOUT)
        socket_timeout = _parse_bounded_float("REDIS_SOCKET_TIMEOUT_SECONDS", DEFAULT_REDIS_SOCKET_TIMEOUT)
        max_conns = _parse_bounded_int("REDIS_MAX_CONNECTIONS", DEFAULT_REDIS_MAX_CONNECTIONS)

        pool = redis.ConnectionPool.from_url(
            url,
            max_connections=max_conns,
            socket_connect_timeout=connect_timeout,
            socket_timeout=socket_timeout,
            decode_responses=False,
            health_check_interval=30,
        )
        _cached_client = redis.Redis(connection_pool=pool)
        _cached_url = url
        return _cached_client


def close_redis_client() -> None:
    """Cleanly close the shared Redis client and connection pool on shutdown."""
    global _cached_url, _cached_client
    with _client_lock:
        if _cached_client is not None:
            try:
                _cached_client.close()
            except Exception:
                pass
            _cached_client = None
            _cached_url = None


def ping_redis(client: Optional[redis.Redis] = None) -> bool:
    """Lightweight Redis connectivity check. Never exposes credentials or hostnames."""
    try:
        c = client or get_redis_client()
        return bool(c.ping())
    except Exception as exc:
        logger.warning("Redis readiness ping failed failure_category=%s", type(exc).__name__)
        return False
