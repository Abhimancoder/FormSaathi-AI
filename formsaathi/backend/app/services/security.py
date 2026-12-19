"""
Production API Security Controls for FormSaathi AI (Milestone 4.7b).

Provides:
  - Environment-driven HTTPS Secure cookie & HSTS configuration.
  - Centralized HTTP security headers (CSP, X-Frame-Options, nosniff, Referrer-Policy, HSTS).
  - Thread-safe, bounded-memory sliding-window rate limiter with trusted-proxy IP extraction.
  - Non-blocking concurrency guard for CPU/memory-intensive OCR and PDF endpoints.
"""

from collections import deque
from dataclasses import dataclass
import ipaddress
import logging
import math
import os
import threading
import time
from typing import Callable, Deque, Dict, Optional, Tuple

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_SECONDS = 600  # 10 minutes
DEFAULT_UPLOAD_RATE_LIMIT = 5
DEFAULT_FORM_ANALYSIS_RATE_LIMIT = 10
DEFAULT_PDF_GENERATION_RATE_LIMIT = 10
DEFAULT_SESSION_RATE_LIMIT = 15
DEFAULT_MAX_CONCURRENT_HEAVY = 4
DEFAULT_MAX_TRACKED_BUCKETS = 10000
DEV_ENVIRONMENTS = {"development", "dev", "local", "test"}
STAGING_ENVIRONMENTS = {"stage", "staging"}
DEMO_ROUTE_PATHS = frozenset({
    "/hub",
    "/FormSaathi_Presentation.html",
    "/FormSaathi_Presentation.pptx",
    "/FormSaathi_Presentation_Guide.md",
    "/demo_app.html",
    "/class10_marksheet.jpg",
})
DOCS_ROUTE_PATHS = frozenset({
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/openapi.json",
})


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    logger.warning("Invalid boolean env %s=%r; using default %s.", name, raw, default)
    return default


def _parse_positive_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    stripped = raw.strip()
    if not stripped:
        logger.warning("Empty integer env %s; using default %d.", name, default)
        return default
    try:
        parsed = int(stripped)
    except ValueError:
        logger.warning("Invalid integer env %s=%r; using default %d.", name, raw, default)
        return default
    if parsed <= 0:
        logger.warning("Non-positive integer env %s=%d; using default %d.", name, parsed, default)
        return default
    return parsed


@dataclass(frozen=True)
class SecuritySettings:
    env: str
    secure_cookies: bool
    hsts_enabled: bool
    trusted_proxy: bool
    rate_limit_enabled: bool
    upload_rate_limit: int
    form_analysis_rate_limit: int
    pdf_generation_rate_limit: int
    session_rate_limit: int
    max_concurrent_heavy: int
    docs_enabled: bool
    demo_routes_enabled: bool
    json_logging: bool


def is_staging_or_production_env(env: str) -> bool:
    """Return True for staging or production environments requiring strict security headers."""
    norm = (env or "").strip().lower()
    return norm in ("prod", "production") or norm in STAGING_ENVIRONMENTS


def get_security_settings() -> SecuritySettings:
    """Resolve current security settings from environment variables safely."""
    env = (os.getenv("ENV") or "development").strip().lower()
    is_prod = env in ("prod", "production")
    is_staging = env in STAGING_ENVIRONMENTS
    is_strict_env = is_prod or is_staging
    is_known_dev = env in DEV_ENVIRONMENTS

    raw_secure = os.getenv("SECURE_COOKIES")
    if is_prod:
        if raw_secure is not None and raw_secure.strip().lower() in ("0", "false", "no", "off"):
            logger.warning(
                "SECURE_COOKIES=false is ignored when ENV=%s; enforcing Secure cookies in production.",
                env,
            )
        secure_cookies = True
        hsts_enabled = True
    elif is_staging:
        # Staging defaults to HTTPS-safe cookies; HSTS is enabled when secure cookies/HTTPS are active.
        secure_cookies = _parse_bool_env("SECURE_COOKIES", True)
        hsts_enabled = secure_cookies
    else:
        secure_cookies = _parse_bool_env("SECURE_COOKIES", False)
        hsts_enabled = False

    # Fail-safe route exposure: only default-enabled in known local/dev environments.
    # Production, staging, and unknown/invalid ENV values disable docs and demo routes unless explicitly opted in.
    default_dev_expose = is_known_dev and not is_strict_env
    docs_enabled = _parse_bool_env("ENABLE_API_DOCS", default_dev_expose)
    demo_routes_enabled = _parse_bool_env("ENABLE_DEMO_ROUTES", default_dev_expose)

    raw_log_fmt = (os.getenv("LOG_FORMAT") or "").strip().lower()
    json_logging = is_strict_env or (raw_log_fmt == "json")

    return SecuritySettings(
        env=env,
        secure_cookies=secure_cookies,
        hsts_enabled=hsts_enabled,
        trusted_proxy=_parse_bool_env("TRUSTED_PROXY", False),
        rate_limit_enabled=_parse_bool_env("RATE_LIMIT_ENABLED", True),
        upload_rate_limit=_parse_positive_int_env("UPLOAD_RATE_LIMIT", DEFAULT_UPLOAD_RATE_LIMIT),
        form_analysis_rate_limit=_parse_positive_int_env(
            "FORM_ANALYSIS_RATE_LIMIT", DEFAULT_FORM_ANALYSIS_RATE_LIMIT
        ),
        pdf_generation_rate_limit=_parse_positive_int_env(
            "PDF_GENERATION_RATE_LIMIT", DEFAULT_PDF_GENERATION_RATE_LIMIT
        ),
        session_rate_limit=_parse_positive_int_env("SESSION_RATE_LIMIT", DEFAULT_SESSION_RATE_LIMIT),
        max_concurrent_heavy=_parse_positive_int_env(
            "MAX_CONCURRENT_HEAVY_REQUESTS", DEFAULT_MAX_CONCURRENT_HEAVY
        ),
        docs_enabled=docs_enabled,
        demo_routes_enabled=demo_routes_enabled,
        json_logging=json_logging,
    )


STRICT_PRODUCTION_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "font-src 'self'; "
    "img-src 'self' data: blob:; "
    "frame-src 'self' blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)


DEFAULT_DEV_LOOPBACK_CIDRS = ("127.0.0.0/8", "::1/128")
DOCUMENTATION_NETWORKS = (
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("2001:db8::/32"),
)


def _normalize_ip(raw_ip: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse an IP string and unwrap IPv4-mapped IPv6 addresses to IPv4."""
    try:
        ip = ipaddress.ip_address(raw_ip.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_disallowed_special_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Reject unspecified, multicast, documentation, and reserved addresses as proxy peers."""
    if ip.is_unspecified or ip.is_multicast:
        return True
    if any(ip in doc_net for doc_net in DOCUMENTATION_NETWORKS):
        return True
    if isinstance(ip, ipaddress.IPv4Address) and int(ip) >= int(ipaddress.IPv4Address("240.0.0.0")):
        return True
    return False


def _parse_trusted_proxy_cidrs(
    raw_cidrs: Optional[str],
) -> Tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """
    Parse and validate explicit trusted-proxy CIDRs.
    Rejects hostnames, overly broad /0 networks, and disallowed special/documentation ranges.
    """
    if raw_cidrs is None or not raw_cidrs.strip():
        return ()
    nets = []
    for token in raw_cidrs.split(","):
        tok = token.strip()
        if not tok:
            continue
        try:
            net = ipaddress.ip_network(tok, strict=False)
        except ValueError:
            logger.warning("Ignoring invalid CIDR in TRUSTED_PROXY_CIDRS: %r", tok)
            continue
        if net.prefixlen == 0:
            logger.warning("Rejecting overly broad /0 CIDR in TRUSTED_PROXY_CIDRS: %r", tok)
            continue
        if _is_disallowed_special_ip(net.network_address) or _is_disallowed_special_ip(net.broadcast_address):
            logger.warning("Rejecting disallowed special CIDR in TRUSTED_PROXY_CIDRS: %r", tok)
            continue
        nets.append(net)
    return tuple(nets)


def _get_trusted_proxy_networks(
    cfg: Optional[SecuritySettings] = None,
) -> Tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """
    Resolve explicit trusted proxy CIDRs:
    - Staging/Production: ONLY explicit TRUSTED_PROXY_CIDRS (fail closed if missing/empty/invalid).
    - Development: TRUSTED_PROXY_CIDRS if set, otherwise loopback-only default.
    """
    settings = cfg or get_security_settings()
    raw = os.getenv("TRUSTED_PROXY_CIDRS")
    if raw is not None:
        return _parse_trusted_proxy_cidrs(raw)
    if is_staging_or_production_env(settings.env) or settings.env not in DEV_ENVIRONMENTS:
        return ()
    return tuple(ipaddress.ip_network(c) for c in DEFAULT_DEV_LOOPBACK_CIDRS)


def _is_ip_trusted_proxy(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    cfg: Optional[SecuritySettings] = None,
) -> bool:
    """Check whether a normalized IP belongs to the active trusted-proxy CIDR allowlist."""
    if _is_disallowed_special_ip(ip):
        return False
    return any(ip in net for net in _get_trusted_proxy_networks(cfg))


def _is_trusted_proxy_peer(
    request: Optional[Request],
    settings: Optional[SecuritySettings] = None,
    trusted_proxy_override: Optional[bool] = None,
) -> bool:
    """
    Single shared trust boundary for immediate ASGI peer validation.
    - Requires TRUSTED_PROXY=true.
    - Accepts 'testclient' ONLY in DEV_ENVIRONMENTS (never in staging/production).
    - Normalizes IPv4-mapped IPv6 and checks explicit TRUSTED_PROXY_CIDRS (fail-closed in staging/prod).
    """
    if request is None or not request.client or not request.client.host:
        return False
    cfg = settings or get_security_settings()
    use_proxy = cfg.trusted_proxy if trusted_proxy_override is None else trusted_proxy_override
    if not use_proxy:
        return False
    host = request.client.host.strip()
    if host == "testclient":
        return cfg.env in DEV_ENVIRONMENTS
    ip = _normalize_ip(host)
    if ip is None:
        return False
    return _is_ip_trusted_proxy(ip, cfg)


def _extract_trusted_forwarded_proto(
    request: Optional[Request], settings: Optional[SecuritySettings] = None
) -> Optional[str]:
    """
    Strictly parse X-Forwarded-Proto from a verified trusted proxy peer.
    Rejects duplicate headers, comma-separated values, empty values, and non-http(s) schemes.
    """
    if not _is_trusted_proxy_peer(request, settings):
        return None
    assert request is not None
    values = request.headers.getlist("x-forwarded-proto")
    if len(values) != 1:
        return None
    val = values[0].strip().lower()
    if not val or "," in val or val not in ("http", "https"):
        return None
    return val


def is_request_https(
    request: Optional[Request], settings: Optional[SecuritySettings] = None
) -> bool:
    """
    Determine whether the incoming request is genuinely HTTPS.
    - Direct HTTPS scheme is always trusted.
    - X-Forwarded-Proto is trusted only via _extract_trusted_forwarded_proto().
    """
    if request is None:
        return False
    if request.url.scheme.lower() == "https":
        return True
    return _extract_trusted_forwarded_proto(request, settings) == "https"


def get_security_headers(
    settings: Optional[SecuritySettings] = None,
    request: Optional[Request] = None,
) -> Dict[str, str]:
    """Return baseline HTTP security headers; enforces strict CSP in staging and production."""
    cfg = settings or get_security_settings()
    is_prod = cfg.env in ("prod", "production")
    is_strict = is_staging_or_production_env(cfg.env)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Content-Security-Policy": STRICT_PRODUCTION_CSP if is_strict else "frame-ancestors 'none'",
    }
    if cfg.hsts_enabled:
        # In staging, emit HSTS only when the request is verified HTTPS.
        # In production, preserve existing HSTS behavior unless an explicit trusted proxy reports HTTP.
        if is_prod:
            emit_hsts = _extract_trusted_forwarded_proto(request, cfg) != "http"
        else:
            emit_hsts = is_request_https(request, cfg)
        if emit_hsts:
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers


def extract_client_ip(request: Request, trusted_proxy: Optional[bool] = None) -> str:
    """
    Extract client IP safely using the same trusted-peer boundary as HTTPS detection.
    - Untrusted peers: always return normalized immediate peer IP (or 'unknown').
    - Trusted peers: reject duplicate/empty/malformed X-Forwarded-For headers; walk
      right-to-left stripping trusted proxy hops to pick the rightmost non-proxy client IP.
    """
    cfg = get_security_settings()
    if _is_trusted_proxy_peer(request, cfg, trusted_proxy_override=trusted_proxy):
        xff_headers = request.headers.getlist("x-forwarded-for")
        if len(xff_headers) == 1 and xff_headers[0].strip():
            parts = [p.strip() for p in xff_headers[0].split(",")]
            parsed_chain = []
            valid = True
            for part in parts:
                if not part:
                    valid = False
                    break
                ip_obj = _normalize_ip(part)
                if ip_obj is None:
                    valid = False
                    break
                parsed_chain.append(ip_obj)
            if valid and parsed_chain:
                for ip_obj in reversed(parsed_chain):
                    if not _is_ip_trusted_proxy(ip_obj, cfg):
                        return str(ip_obj)
                return str(parsed_chain[0])

    if request.client and request.client.host:
        host = request.client.host.strip()
        norm = _normalize_ip(host)
        if norm is not None:
            return str(norm)
        return host[:64] if host else "unknown"
    return "unknown"


class SlidingWindowRateLimiter:
    """
    Thread-safe, bounded-memory in-memory sliding-window rate limiter.
    Note: Per-process only; shared/distributed limiter (e.g. Redis) is required for multi-worker scaling.
    """

    def __init__(
        self,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
        max_buckets: int = DEFAULT_MAX_TRACKED_BUCKETS,
        clock: Optional[Callable[[], float]] = None,
    ):
        self.window_seconds = max(1, window_seconds)
        self.max_buckets = max(10, max_buckets)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._buckets: Dict[Tuple[str, str, str], Deque[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self.window_seconds
        expired_keys = []
        for k, dq in self._buckets.items():
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                expired_keys.append(k)
        for k in expired_keys:
            del self._buckets[k]

        # Bounded memory fallback: evict oldest bucket if still above cap
        while len(self._buckets) >= self.max_buckets:
            oldest_key = min(self._buckets, key=lambda k: self._buckets[k][0] if self._buckets[k] else 0.0)
            del self._buckets[oldest_key]

    def _check_bucket_locked(
        self, key: Tuple[str, str, str], limit: int, now: float
    ) -> Tuple[bool, int, int]:
        cutoff = now - self.window_seconds
        dq = self._buckets.get(key)
        if dq is None:
            if len(self._buckets) >= self.max_buckets:
                self._prune_locked(now)
            dq = deque()
            self._buckets[key] = dq
        else:
            while dq and dq[0] <= cutoff:
                dq.popleft()

        if len(dq) >= limit:
            oldest = dq[0]
            retry_after = max(1, int(math.ceil(self.window_seconds - (now - oldest))))
            return False, 0, retry_after

        dq.append(now)
        remaining = max(0, limit - len(dq))
        return True, remaining, 0

    def enforce(
        self,
        category: str,
        request: Request,
        session_id: Optional[str] = None,
    ) -> Dict[str, str]:
        """
        Enforce IP-level and session-level rate limits for `category`.
        Returns rate-limit metadata headers on success, or raises HTTPException(429).
        """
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
        now = self._clock()

        with self._lock:
            allowed_ip, rem_ip, retry_ip = self._check_bucket_locked(
                (category, "ip", client_ip), ip_limit, now
            )
            if not allowed_ip:
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests from this client. Please wait before retrying.",
                    headers={
                        "Retry-After": str(retry_ip),
                        "X-RateLimit-Limit": str(ip_limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )

            if session_id:
                allowed_sid, rem_sid, retry_sid = self._check_bucket_locked(
                    (category, "sid", session_id), session_limit, now
                )
                if not allowed_sid:
                    raise HTTPException(
                        status_code=429,
                        detail="Too many requests for this session. Please wait before retrying.",
                        headers={
                            "Retry-After": str(retry_sid),
                            "X-RateLimit-Limit": str(session_limit),
                            "X-RateLimit-Remaining": "0",
                        },
                    )

        return {
            "X-RateLimit-Limit": str(ip_limit),
            "X-RateLimit-Remaining": str(rem_ip),
        }


# Global rate limiter instance (routes to Redis in prod/redis mode, or in-memory in dev/test)
_in_memory_rate_limiter = SlidingWindowRateLimiter()
_redis_rate_limiter_instance = None
_rl_router_lock = threading.Lock()


def _get_active_rate_limiter():
    global _redis_rate_limiter_instance
    from app.services.redis_client import is_redis_required_for_rate_limit

    if is_redis_required_for_rate_limit():
        with _rl_router_lock:
            if _redis_rate_limiter_instance is None:
                from app.services.redis_rate_limiter import RedisSlidingWindowRateLimiter

                _redis_rate_limiter_instance = RedisSlidingWindowRateLimiter()
            return _redis_rate_limiter_instance
    return _in_memory_rate_limiter


class RateLimiterRouter:
    """Routes rate-limiting calls to atomic Redis limiter (prod/redis) or in-memory (dev/test)."""

    def enforce(self, category: str, request: Request, session_id: Optional[str] = None) -> Dict[str, str]:
        return _get_active_rate_limiter().enforce(category, request, session_id=session_id)

    def reset(self) -> None:
        _in_memory_rate_limiter.reset()

    def ping(self) -> bool:
        limiter = _get_active_rate_limiter()
        if hasattr(limiter, "ping"):
            return bool(limiter.ping())
        return True


rate_limiter = RateLimiterRouter()

# Bounded concurrency semaphore for heavy OCR / PDF operations
_heavy_sem_lock = threading.Lock()
_heavy_sem_capacity = get_security_settings().max_concurrent_heavy
_heavy_semaphore = threading.BoundedSemaphore(_heavy_sem_capacity)


def _get_heavy_semaphore() -> threading.BoundedSemaphore:
    global _heavy_sem_capacity, _heavy_semaphore
    desired = get_security_settings().max_concurrent_heavy
    with _heavy_sem_lock:
        if desired != _heavy_sem_capacity:
            _heavy_sem_capacity = desired
            _heavy_semaphore = threading.BoundedSemaphore(desired)
        return _heavy_semaphore


class HeavyOperationGuard:
    """
    Concurrency guard for expensive OCR / PDF endpoints.
    Uses distributed Redis slot leases when Redis rate limiting is active,
    and a process-local BoundedSemaphore in dev/test memory mode.
    """

    def __init__(self) -> None:
        self._sem: Optional[threading.BoundedSemaphore] = None
        self._acquired = False
        self._redis_guard = None

    def __enter__(self) -> "HeavyOperationGuard":
        from app.services.redis_client import is_redis_required_for_rate_limit

        if is_redis_required_for_rate_limit():
            from app.services.redis_rate_limiter import RedisHeavyOperationGuard

            self._redis_guard = RedisHeavyOperationGuard()
            self._redis_guard.__enter__()
            return self

        self._sem = _get_heavy_semaphore()
        self._acquired = self._sem.acquire(blocking=False)
        if not self._acquired:
            raise HTTPException(
                status_code=429,
                detail="Server is currently busy processing other documents. Please retry shortly.",
                headers={"Retry-After": "5"},
            )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._redis_guard is not None:
            self._redis_guard.__exit__(exc_type, exc_val, exc_tb)
            self._redis_guard = None
            return
        if self._acquired and self._sem is not None:
            self._sem.release()
            self._acquired = False
