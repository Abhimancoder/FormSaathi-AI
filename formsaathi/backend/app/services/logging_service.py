"""
Privacy-Safe Structured JSON Logging & Request Correlation Service (Milestone 4.7d).

Provides:
  - Async-safe per-request correlation IDs via contextvars.
  - Centralized PII & secret sanitization reusing ai_privacy.redact_pii_for_external_ai().
  - Structured single-line JSON log formatting for production observability.
"""

from contextvars import ContextVar, Token
from datetime import datetime, timezone
import json
import logging
import re
import secrets
from typing import Any, Dict, Optional

from app.services.ai_privacy import redact_pii_for_external_ai
from app.services.security import get_security_settings

_request_id_ctx: ContextVar[Optional[str]] = ContextVar("formsaathi_request_id", default=None)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

_GROQ_KEY_RE = re.compile(r"\bgsk_[A-Za-z0-9_-]{6,}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_SESSION_RE = re.compile(r"(?i)(session[_-]?id[=:\s]+)[A-Za-z0-9_-]{8,}")


def resolve_request_id(header_value: Optional[str]) -> str:
    """Validate client X-Request-ID or generate a safe 24-char server-side correlation ID."""
    if header_value is not None:
        candidate = header_value.strip()
        if _REQUEST_ID_PATTERN.fullmatch(candidate):
            return candidate
    return secrets.token_hex(12)


def get_current_request_id() -> Optional[str]:
    return _request_id_ctx.get()


def set_current_request_id(request_id: str) -> Token:
    return _request_id_ctx.set(request_id)


def reset_current_request_id(token: Token) -> None:
    _request_id_ctx.reset(token)


def sanitize_log_text(value: Any) -> str:
    """
    Sanitize log text against Aadhaar, phone, email, PAN, Groq keys, Bearer tokens, and session IDs.
    Fails closed to a placeholder if sanitization raises.
    """
    try:
        raw = str(value)
        cleaned = redact_pii_for_external_ai(raw)
        cleaned = _GROQ_KEY_RE.sub("gsk_***", cleaned)
        cleaned = _BEARER_RE.sub("Bearer ***", cleaned)
        cleaned = _SESSION_RE.sub(r"\1***", cleaned)
        return cleaned
    except Exception:
        return "[REDACTED_LOG_VALUE]"


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line UTC ISO-8601 JSON objects without PII or secrets."""

    _EXTRA_FIELDS = (
        "event",
        "request_id",
        "method",
        "path",
        "status_code",
        "duration_ms",
        "error_id",
        "exception_type",
    )

    def format(self, record: logging.LogRecord) -> str:
        settings = get_security_settings()
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        payload: Dict[str, Any] = {
            "timestamp": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": sanitize_log_text(record.getMessage()),
            "environment": settings.env,
        }

        ctx_req_id = _request_id_ctx.get()
        if ctx_req_id and "request_id" not in record.__dict__:
            payload["request_id"] = ctx_req_id

        for field in self._EXTRA_FIELDS:
            val = record.__dict__.get(field)
            if val is not None:
                payload[field] = sanitize_log_text(val) if isinstance(val, str) else val

        # Never emit stack traces in production
        if record.exc_info and settings.env not in ("prod", "production"):
            payload["exc_info"] = sanitize_log_text(self.formatException(record.exc_info))

        return json.dumps(payload, ensure_ascii=False)


class SafeTextFormatter(logging.Formatter):
    """Human-readable development formatter that still enforces PII/secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        req_id = record.__dict__.get("request_id") or _request_id_ctx.get() or "-"
        msg = sanitize_log_text(record.getMessage())
        return f"[{record.levelname}] [{req_id}] {record.name}: {msg}"


def configure_logging(force_json: Optional[bool] = None) -> logging.Logger:
    """Configure the 'app' logger with privacy-safe JSON (prod) or text (dev) formatting."""
    settings = get_security_settings()
    use_json = settings.json_logging if force_json is None else force_json
    app_logger = logging.getLogger("app")
    app_logger.setLevel(logging.INFO)

    formatter: logging.Formatter = StructuredJsonFormatter() if use_json else SafeTextFormatter()
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        app_logger.addHandler(handler)
    else:
        for h in app_logger.handlers:
            h.setFormatter(formatter)
    return app_logger
