"""
Redis-Backed Atomic Distributed Rate Limiter & Concurrency Guard (Milestone 4.7e1).

Provides:
  - Atomic ZSET sliding-window rate limiting via Redis Lua script using Redis server TIME.
  - Distributed bounded-lease HeavyOperationGuard across multiple Uvicorn workers.
  - Fail-closed behavior (HTTP 503) if Redis is unavailable; never silently falls back to memory.
"""

import logging
import secrets
from typing import Any, Callable, Dict, Optional

from fastapi import HTTPException, Request
import redis

from app.services.redis_client import (
    RedisConfigurationError,
    RedisUnavailableError,
    get_redis_client,
)
from app.services.security import (
    DEFAULT_WINDOW_SECONDS,
    extract_client_ip,
    get_security_settings,
)

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_PREFIX = "formsaathi:rl:"
DEFAULT_HEAVY_SLOT_PREFIX = "formsaathi:heavy_slot:"
DEFAULT_HEAVY_LEASE_MS = 120_000  # 2 minutes bounded lease

# Atomic ZSET sliding window using Redis server TIME (no client-clock skew across workers).
# KEYS[1] = zset key
# ARGV[1] = window_ms, ARGV[2] = limit, ARGV[3] = unique_member_suffix
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local unique_suffix = ARGV[3]

local t = redis.call('TIME')
local now_ms = (tonumber(t[1]) * 1000) + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local current = redis.call('ZCARD', key)

if current >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_after = 1
    if oldest[2] ~= nil then
        local rem_ms = (tonumber(oldest[2]) + window_ms) - now_ms
        if rem_ms > 0 then
            retry_after = math.ceil(rem_ms / 1000)
        end
    end
    redis.call('PEXPIRE', key, window_ms)
    return {0, 0, retry_after}
end

local member = tostring(now_ms) .. ':' .. unique_suffix
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
local remaining = limit - (current + 1)
if remaining < 0 then
    remaining = 0
end
return {1, remaining, 0}
"""

_RELEASE_LEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


class RedisSlidingWindowRateLimiter:
    """Atomic Redis-backed sliding-window rate limiter safe across multiple workers."""

    def __init__(
        self,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
        client_factory: Optional[Callable[[], Any]] = None,
        key_prefix: str = DEFAULT_RATE_LIMIT_PREFIX,
    ):
        self.window_seconds = max(1, int(window_seconds))
        self._client_factory = client_factory or get_redis_client
        self._key_prefix = key_prefix

    def _get_client(self):
        try:
            return self._client_factory()
        except RedisConfigurationError as exc:
            raise RedisUnavailableError("Redis rate-limiter configuration invalid or missing.") from exc
        except Exception as exc:
            raise RedisUnavailableError("Redis rate-limiter client unavailable.") from exc

    def _eval_bucket(self, bucket_key: str, limit: int) -> tuple[bool, int, int]:
        client = self._get_client()
        window_ms = self.window_seconds * 1000
        unique_suffix = secrets.token_hex(8)
        try:
            res = client.eval(_SLIDING_WINDOW_LUA, 1, bucket_key, window_ms, limit, unique_suffix)
            allowed = bool(int(res[0]))
            remaining = int(res[1])
            retry_after = int(res[2])
            return allowed, remaining, retry_after
        except redis.RedisError as exc:
            logger.warning("Redis rate-limit eval failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Rate limiter temporarily unavailable.") from exc

    def enforce(
        self,
        category: str,
        request: Request,
        session_id: Optional[str] = None,
    ) -> Dict[str, str]:
        settings = get_security_settings()
        if not settings.rate_limit_enabled:
            return {}

        limit_map = {
            "upload": settings.upload_rate_limit,
            "form_analysis": settings.form_analysis_rate_limit,
            "pdf_generation": settings.pdf_generation_rate_limit,
            "auth_login": 10,
            "auth_register": 5,
        }
        ip_limit = limit_map.get(category, settings.form_analysis_rate_limit)
        session_limit = settings.session_rate_limit
        client_ip = extract_client_ip(request, trusted_proxy=settings.trusted_proxy)

        ip_key = f"{self._key_prefix}{category}:ip:{client_ip}"
        allowed_ip, rem_ip, retry_ip = self._eval_bucket(ip_key, ip_limit)
        if not allowed_ip:
            raise HTTPException(
                status_code=429,
                detail="Too many requests from this client. Please wait before retrying.",
                headers={
                    "Retry-After": str(max(1, retry_ip)),
                    "X-RateLimit-Limit": str(ip_limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        if session_id:
            sid_key = f"{self._key_prefix}{category}:sid:{session_id}"
            allowed_sid, _, retry_sid = self._eval_bucket(sid_key, session_limit)
            if not allowed_sid:
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests for this session. Please wait before retrying.",
                    headers={
                        "Retry-After": str(max(1, retry_sid)),
                        "X-RateLimit-Limit": str(session_limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )

        return {
            "X-RateLimit-Limit": str(ip_limit),
            "X-RateLimit-Remaining": str(rem_ip),
        }

    def ping(self) -> bool:
        try:
            return bool(self._get_client().ping())
        except Exception:
            return False


class RedisHeavyOperationGuard:
    """
    Distributed concurrency guard across workers using bounded-TTL Redis slot leases.
    Prevents double-release and stale-worker deadlocks via token-checked Lua release.
    """

    def __init__(
        self,
        capacity: Optional[int] = None,
        lease_ms: int = DEFAULT_HEAVY_LEASE_MS,
        client_factory: Optional[Callable[[], Any]] = None,
        key_prefix: str = DEFAULT_HEAVY_SLOT_PREFIX,
    ):
        self._capacity = capacity
        self._lease_ms = max(1000, int(lease_ms))
        self._client_factory = client_factory or get_redis_client
        self._key_prefix = key_prefix
        self._acquired_key: Optional[str] = None
        self._token: Optional[str] = None

    def _get_client(self):
        try:
            return self._client_factory()
        except RedisConfigurationError as exc:
            raise RedisUnavailableError("Redis concurrency guard configuration invalid.") from exc
        except Exception as exc:
            raise RedisUnavailableError("Redis concurrency guard unavailable.") from exc

    def __enter__(self) -> "RedisHeavyOperationGuard":
        cap = self._capacity or get_security_settings().max_concurrent_heavy
        client = self._get_client()
        token = secrets.token_hex(12)
        try:
            for slot in range(max(1, cap)):
                slot_key = f"{self._key_prefix}{slot}"
                if client.set(slot_key, token, nx=True, px=self._lease_ms):
                    self._acquired_key = slot_key
                    self._token = token
                    return self
        except redis.RedisError as exc:
            logger.warning("Redis heavy-op acquire failed failure_category=%s", type(exc).__name__)
            raise RedisUnavailableError("Service temporarily unavailable.") from exc

        raise HTTPException(
            status_code=429,
            detail="Server is currently busy processing other documents. Please retry shortly.",
            headers={"Retry-After": "5"},
        )

    def release(self) -> bool:
        if not self._acquired_key or not self._token:
            return False
        key = self._acquired_key
        token = self._token
        self._acquired_key = None
        self._token = None
        try:
            client = self._get_client()
            res = client.eval(_RELEASE_LEASE_LUA, 1, key, token)
            return bool(int(res))
        except Exception as exc:
            logger.warning("Redis heavy-op release failed failure_category=%s", type(exc).__name__)
            return False

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()
