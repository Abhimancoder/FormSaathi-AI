"""
External AI Privacy, Consent, PII Redaction & Groq Reliability Layer (Milestone 4.7c).

Enforces fail-closed privacy boundaries before any outbound Groq API request:
  - Explicit opt-in consent validation (default False).
  - Centralized PII redaction (Aadhaar, phone numbers, emails, PAN) on all outbound prompts.
  - Bounded, configurable Groq request timeouts (GROQ_TIMEOUT_SECONDS) and safe failure logging.
"""

import logging
import os
import re
import secrets
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_GROQ_TIMEOUT_SECONDS = 20.0
MIN_GROQ_TIMEOUT_SECONDS = 1.0
MAX_GROQ_TIMEOUT_SECONDS = 120.0
DEFAULT_GROQ_MAX_RETRIES = 1


class PrivacyRedactionError(RuntimeError):
    """Raised when PII sanitization fails so callers fail closed and never transmit unredacted data."""


def get_groq_timeout_seconds() -> float:
    """
    Parse GROQ_TIMEOUT_SECONDS safely as a bounded positive float.
    Rejects non-numeric, <= 0, or > 120s values by falling back to 20.0s.
    """
    raw = os.getenv("GROQ_TIMEOUT_SECONDS")
    if raw is None:
        return DEFAULT_GROQ_TIMEOUT_SECONDS
    stripped = raw.strip()
    if not stripped:
        logger.warning("Empty GROQ_TIMEOUT_SECONDS; using default %.1fs.", DEFAULT_GROQ_TIMEOUT_SECONDS)
        return DEFAULT_GROQ_TIMEOUT_SECONDS
    try:
        val = float(stripped)
    except ValueError:
        logger.warning("Invalid GROQ_TIMEOUT_SECONDS=%r; using default %.1fs.", raw, DEFAULT_GROQ_TIMEOUT_SECONDS)
        return DEFAULT_GROQ_TIMEOUT_SECONDS
    if not (MIN_GROQ_TIMEOUT_SECONDS <= val <= MAX_GROQ_TIMEOUT_SECONDS):
        logger.warning(
            "Out-of-bounds GROQ_TIMEOUT_SECONDS=%s (must be %.1f..%.1fs); using default %.1fs.",
            val,
            MIN_GROQ_TIMEOUT_SECONDS,
            MAX_GROQ_TIMEOUT_SECONDS,
            DEFAULT_GROQ_TIMEOUT_SECONDS,
        )
        return DEFAULT_GROQ_TIMEOUT_SECONDS
    return val


def resolve_external_ai_consent(
    body_consent: Any,
    header_consent: Optional[str] = None,
) -> bool:
    """
    Enforce strict opt-in consent for external AI calls.
    - Missing or non-True body consent -> False.
    - Header cannot override a body denial.
    - If X-Consent-External-AI header is present, it must explicitly equal 'true' (case-insensitive).
    """
    if body_consent is not True:
        return False
    if header_consent is not None:
        if not isinstance(header_consent, str) or header_consent.strip().lower() != "true":
            return False
    return True


# 12-digit Aadhaar patterns: continuous or 4-4-4 grouped with spaces/hyphens (incl. OCR spacing)
_AADHAAR_GROUPED_RE = re.compile(r"(?<!\d)(\d{4})[\s\-]+(\d{4})[\s\-]+(\d{4})(?!\d)")
_AADHAAR_CONT_RE = re.compile(r"(?<!\d)(\d{12})(?!\d)")

# Indian mobile phone patterns: optional +91, 10 digits starting 6-9 with optional space/hyphen
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s\-]?)?([6-9]\d{4})[\s\-]?(\d{5})(?!\d)")

# Email addresses
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

# PAN numbers (5 letters + 4 digits + 1 letter)
_PAN_RE = re.compile(r"\b[A-Z]{5}(\d{4})[A-Z]\b")


def redact_pii_for_external_ai(text: str) -> str:
    """
    Sanitize sensitive applicant PII (Aadhaar, phone, email, PAN) prior to external AI transmission.
    Fails closed by raising PrivacyRedactionError if input is invalid or redaction errors.
    """
    if not isinstance(text, str):
        raise PrivacyRedactionError("External AI payload must be a string.")
    try:
        sanitized = _AADHAAR_GROUPED_RE.sub(lambda m: f"XXXX-XXXX-{m.group(3)}", text)
        sanitized = _AADHAAR_CONT_RE.sub(lambda m: f"XXXX-XXXX-{m.group(1)[-4:]}", sanitized)
        sanitized = _PHONE_RE.sub(lambda m: f"XXXXXX{m.group(2)[-4:]}", sanitized)
        sanitized = _EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", sanitized)
        sanitized = _PAN_RE.sub(lambda m: f"XXXXX{m.group(1)}X", sanitized)
        return sanitized
    except Exception as exc:
        raise PrivacyRedactionError("Failed to sanitize payload for external AI.") from exc


def safe_create_groq_client(api_key: str):
    """Instantiate Groq client with bounded timeout and minimal bounded retries."""
    from groq import Groq

    return Groq(
        api_key=api_key,
        timeout=get_groq_timeout_seconds(),
        max_retries=DEFAULT_GROQ_MAX_RETRIES,
    )


def log_groq_failure(exc: Exception, operation: str) -> str:
    """
    Log only safe operational metadata on Groq failures.
    Never logs raw exception messages, prompts, PII, or API keys.
    """
    error_id = secrets.token_hex(6)
    logger.warning(
        "External AI provider fallback [%s] provider=groq operation=%s failure_category=%s timeout_s=%.1f",
        error_id,
        operation,
        type(exc).__name__,
        get_groq_timeout_seconds(),
    )
    return error_id
