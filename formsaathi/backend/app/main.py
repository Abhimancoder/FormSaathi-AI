"""
FormSaathi FastAPI Application.
Main REST API backend serving document OCR extraction, conversational gap-filling,
isolated applicant profile session management, and ReportLab PDF compilation.
"""

from contextlib import asynccontextmanager
import hmac
import logging
import os
import re
import secrets
import time
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

from app.models import (
    ActionTasksResponse,
    ApplicantActionTask,
    ApplicantProfile,
    ChecklistRequirementClassification,
    ConfirmFieldStepRequest,
    ConfirmFieldStepResponse,
    DetectedFormStructure,
    DocumentChecklistItem,
    DocumentChecklistResponse,
    DocumentVerificationStatus,
    FieldGuidanceInfo,
    FormDraftState,
    GenerateDraftPDFRequest,
    GeneratedDraftPDFMetadata,
    MissingFieldItem,
    MissingInformationAnalysis,
    UpdateActionTaskStatusRequest,
    UpdateChecklistStatusRequest,
    UpdateDraftFieldRequest,
    UpdateDraftFieldResponse,
    build_profile_leniently,
    merge_profiles,
)
from app.services import (
    DocumentChecklistService,
    DraftPDFGeneratorService,
    FormFillerService,
    FormGuidanceService,
    MissingInformationService,
    analyze_form_document,
    answer_rag_query,
    build_field_mappings,
    classify_form_sections,
    detect_form_structure,
    extract_entities_from_message,
    extract_text_from_image,
    generate_application_pdf,
    generate_assistant_response,
    mask_aadhaar_value,
    parse_document_text,
    process_document_ocr,
    profile_manager,
    session_store,
    validate_and_read_upload,
)
from app.services.ai_privacy import resolve_external_ai_consent
from app.services.ocr_service import OCRDisabledError, is_ocr_enabled
from app.services.auth_service import (
    AUTH_SESSION_TTL,
    DuplicateAccountError,
    InvalidCredentialsError,
    auth_store,
    normalize_email,
)
from app.services.llm_service import GROQ_API_KEY, _is_valid_groq_key
from app.services.logging_service import (
    configure_logging,
    get_current_request_id,
    reset_current_request_id,
    resolve_request_id,
    set_current_request_id,
)
from app.services.profile_service import DEFAULT_SESSION_TTL, SessionData
from app.services.redis_client import (
    RedisUnavailableError,
    close_redis_client,
    is_redis_required_for_rate_limit,
    is_redis_required_for_sessions,
    ping_redis,
)
from app.services.security import (
    DEMO_ROUTE_PATHS,
    DOCS_ROUTE_PATHS,
    HeavyOperationGuard,
    get_security_headers,
    get_security_settings,
    rate_limiter,
)

configure_logging()
_initial_sec_settings = get_security_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Manage FastAPI startup and shutdown lifecycle cleanly."""
    yield
    close_redis_client()


app = FastAPI(
    title="FormSaathi API",
    version="1.0.0",
    description="Intelligent AI Companion for Indian Forms & Public Services",
    docs_url="/docs" if _initial_sec_settings.docs_enabled else None,
    redoc_url="/redoc" if _initial_sec_settings.docs_enabled else None,
    openapi_url="/openapi.json" if _initial_sec_settings.docs_enabled else None,
    lifespan=lifespan,
)

# Configurable trusted origins (no wildcard with credentials)
DEFAULT_ALLOWED_ORIGINS = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
allowed_origins_env = os.getenv("ALLOWED_ORIGINS")
if allowed_origins_env:
    allowed_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]
else:
    allowed_origins = DEFAULT_ALLOWED_ORIGINS

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Session-ID", "X-Request-ID", "Content-Disposition"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    """
    Central middleware for:
      - Request correlation ID lifecycle (contextvars)
      - Production route restrictions (/docs, /redoc, /openapi.json, demo/hub routes)
      - Centralized HTTP security headers
      - Privacy-safe structured request logging
    """
    req_id = resolve_request_id(request.headers.get("X-Request-ID"))
    ctx_token = set_current_request_id(req_id)
    start_ts = time.perf_counter()
    sec_cfg = get_security_settings()
    path = request.url.path

    try:
        if path in DOCS_ROUTE_PATHS and not sec_cfg.docs_enabled:
            response = JSONResponse(status_code=404, content={"detail": "Not Found"})
        elif path in DEMO_ROUTE_PATHS and not sec_cfg.demo_routes_enabled:
            response = JSONResponse(status_code=404, content={"detail": "Not Found"})
        else:
            response = await call_next(request)

        for header_name, header_val in get_security_headers(sec_cfg, request=request).items():
            if header_name not in response.headers:
                response.headers[header_name] = header_val
        response.headers["X-Request-ID"] = req_id

        duration_ms = round((time.perf_counter() - start_ts) * 1000, 2)
        logger.info(
            "HTTP request completed",
            extra={
                "event": "http_request",
                "request_id": req_id,
                "method": request.method,
                "path": path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response
    finally:
        reset_current_request_id(ctx_token)


@app.exception_handler(RedisUnavailableError)
async def redis_unavailable_exception_handler(request: Request, exc: RedisUnavailableError):
    """Fail closed with safe 503 when required Redis storage/rate-limiter is unavailable."""
    req_id = get_current_request_id() or resolve_request_id(request.headers.get("X-Request-ID"))
    headers = get_security_headers(request=request)
    headers["X-Request-ID"] = req_id
    return JSONResponse(
        status_code=503,
        content={"detail": "Service temporarily unavailable. Please try again shortly."},
        headers=headers,
    )


@app.exception_handler(Exception)
async def global_safe_exception_handler(request: Request, exc: Exception):
    """
    Prevent stack traces, filesystem paths, secrets, or applicant PII from leaking on unhandled errors.
    Preserves FastAPI HTTPException and RequestValidationError handlers.
    """
    error_id = secrets.token_hex(6)
    req_id = get_current_request_id() or resolve_request_id(request.headers.get("X-Request-ID"))
    logger.error(
        "Unhandled server error",
        extra={
            "event": "unhandled_exception",
            "error_id": error_id,
            "request_id": req_id,
            "method": request.method,
            "path": request.url.path,
            "exception_type": type(exc).__name__,
        },
    )
    headers = get_security_headers(request=request)
    headers["X-Request-ID"] = req_id
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An internal server error occurred. Please try again later.",
            "error_id": error_id,
        },
        headers=headers,
    )


class ChatRequest(BaseModel):
    message: str
    consent_external_ai: bool = False


class AuthCredentialsRequest(BaseModel):
    email: str
    password: str


def _mask_profile_aadhaar(profile_data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of profile dict with Aadhaar number masked to comply with UIDAI privacy standards."""
    data = dict(profile_data)
    ident = data.get("identity")
    if ident and isinstance(ident, dict) and ident.get("aadhaar_number"):
        raw = str(ident["aadhaar_number"]).replace(" ", "").replace("-", "")
        if len(raw) >= 4:
            ident_copy = dict(ident)
            ident_copy["aadhaar_number"] = f"XXXX-XXXX-{raw[-4:]}"
            data["identity"] = ident_copy
    return data


def _mask_draft_aadhaar(draft_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return a copy of form draft dict with any Aadhaar numbers masked to comply with UIDAI privacy standards."""
    if not draft_data:
        return None
    d = dict(draft_data)
    if "fields" in d and isinstance(d["fields"], list):
        m_fields = []
        for fld in d["fields"]:
            fc = dict(fld)
            prov = fc.get("provenance") or {}
            label = (fc.get("label") or "").lower()
            if prov.get("profile_key") == "identity.aadhaar_number" or "aadhaar" in label or "आधार" in label:
                if fc.get("suggested_value"):
                    fc["suggested_value"] = mask_aadhaar_value(fc["suggested_value"])
                if fc.get("final_value"):
                    fc["final_value"] = mask_aadhaar_value(fc["final_value"])
            m_fields.append(fc)
        d["fields"] = m_fields

    if "sections" in d and isinstance(d["sections"], list):
        m_secs = []
        for sec in d["sections"]:
            sc = dict(sec)
            if "fields" in sc and isinstance(sc["fields"], list):
                m_sec_fields = []
                for fld in sc["fields"]:
                    fc = dict(fld)
                    prov = fc.get("provenance") or {}
                    label = (fc.get("label") or "").lower()
                    if prov.get("profile_key") == "identity.aadhaar_number" or "aadhaar" in label or "आधार" in label:
                        if fc.get("suggested_value"):
                            fc["suggested_value"] = mask_aadhaar_value(fc["suggested_value"])
                        if fc.get("final_value"):
                            fc["final_value"] = mask_aadhaar_value(fc["final_value"])
                    m_sec_fields.append(fc)
                sc["fields"] = m_sec_fields
            m_secs.append(sc)
        d["sections"] = m_secs

    return d


class ProfileUpdateRequest(BaseModel):
    personal: Optional[Dict[str, Any]] = None
    academic: Optional[Dict[str, Any]] = None
    identity: Optional[Dict[str, Any]] = None
    address: Optional[Dict[str, Any]] = None


class SectionsRequest(BaseModel):
    lines: Optional[list[str]] = None


class RAGQueryRequest(BaseModel):
    query: str
    top_k: int = 3
    consent_external_ai: bool = False


class ConfirmMappingRequest(BaseModel):
    target_field: str
    confirmed_value: Any
    is_verified: bool = True


class FormStructureRequest(BaseModel):
    lines: Optional[list[str]] = None
    filename: Optional[str] = "form_template.pdf"


# ---------------------------------------------------------------------------
# Session Resolution Helper
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Authentication & Session Ownership Helpers (Milestone 4.8c)
# ---------------------------------------------------------------------------

def _extract_auth_token(request: Request) -> tuple[Optional[str], bool]:
    """Extract auth token from Authorization: Bearer or HttpOnly auth_session cookie."""
    auth_hdr = request.headers.get("Authorization")
    if auth_hdr is not None:
        parts = auth_hdr.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise HTTPException(status_code=401, detail="Malformed Authorization header.")
        return parts[1].strip(), False
    cookie_tok = request.cookies.get("auth_session")
    if cookie_tok:
        return cookie_tok.strip(), True
    return None, False


def _resolve_auth_user(request: Request, required: bool = False) -> Optional[Dict[str, Any]]:
    """
    Validate server-side auth session token and enforce CSRF on cookie-authenticated mutations.
    Never silently falls back to anonymous when an invalid/revoked credential is supplied.
    """
    raw_token, via_cookie = _extract_auth_token(request)
    if raw_token is None:
        if required:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return None

    user = auth_store.validate_auth_token(raw_token)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid, expired, or revoked authentication session.")

    if (
        via_cookie
        and request.method in ("POST", "PUT", "PATCH", "DELETE")
        and request.url.path not in ("/api/auth/login", "/api/auth/register")
    ):
        csrf_hdr = request.headers.get("X-CSRF-Token") or ""
        if not hmac.compare_digest(csrf_hdr, user.get("csrf_token") or ""):
            raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")

    return user


def resolve_session(request: Request, response: Response) -> SessionData:
    """
    Extract and validate session from X-Session-ID header or HTTP-only cookie,
    enforcing strict server-side user ownership and session fixation protection.
    """
    auth_user = _resolve_auth_user(request, required=False)

    header_sid = request.headers.get("X-Session-ID")
    cookie_sid = request.cookies.get("session_id")
    sid_candidate = header_sid or cookie_sid

    existing = session_store.get_session(sid_candidate) if sid_candidate else None
    if existing is not None:
        if existing.owner_user_id is not None:
            if auth_user is None:
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required to access this session.",
                )
            if existing.owner_user_id != auth_user["user_id"]:
                raise HTTPException(
                    status_code=403,
                    detail="You do not have permission to access this session.",
                )
            session = existing
        else:
            if auth_user is not None:
                if header_sid:
                    raise HTTPException(
                        status_code=403,
                        detail="Cannot access or claim an unowned session.",
                    )
                # Mint a fresh owned session on authenticated request (prevents session fixation)
                session = session_store.create_session(owner_user_id=auth_user["user_id"])
            else:
                session = existing
    else:
        if auth_user is not None:
            session = session_store.create_session(owner_user_id=auth_user["user_id"])
        else:
            session, _ = session_store.get_or_create_session(None)

    sec_settings = get_security_settings()
    response.set_cookie(
        key="session_id",
        value=session.session_id,
        httponly=True,
        samesite="lax",
        secure=sec_settings.secure_cookies,
        max_age=DEFAULT_SESSION_TTL,
        path="/",
    )
    response.headers["X-Session-ID"] = session.session_id
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    return session


# ---------------------------------------------------------------------------
# Authentication Endpoints (Milestone 4.8c)
# ---------------------------------------------------------------------------

@app.post("/api/auth/register", status_code=201)
def register_account(payload: AuthCredentialsRequest, request: Request):
    """Register a new applicant account with scrypt password hashing."""
    rate_limiter.enforce("auth_register", request)
    try:
        user = auth_store.register_user(payload.email, payload.password)
    except DuplicateAccountError:
        raise HTTPException(
            status_code=409,
            detail="Unable to complete registration with the provided details.",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"user": user}


@app.post("/api/auth/login")
def login_account(payload: AuthCredentialsRequest, request: Request, response: Response):
    """Authenticate user credentials, mint opaque server-side auth session & fresh owned app session."""
    norm_acct = normalize_email(payload.email)
    rate_limiter.enforce("auth_login", request, session_id=norm_acct or None)
    try:
        user = auth_store.authenticate_user(payload.email, payload.password)
    except InvalidCredentialsError:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    auth_sess = auth_store.create_auth_session(user["user_id"])
    # Mint a fresh owned application session to prevent session fixation
    app_sess = session_store.create_session(owner_user_id=user["user_id"])
    sec_settings = get_security_settings()

    response.set_cookie(
        key="auth_session",
        value=auth_sess["token"],
        httponly=True,
        samesite="lax",
        secure=sec_settings.secure_cookies,
        max_age=AUTH_SESSION_TTL,
        path="/",
    )
    response.set_cookie(
        key="session_id",
        value=app_sess.session_id,
        httponly=True,
        samesite="lax",
        secure=sec_settings.secure_cookies,
        max_age=DEFAULT_SESSION_TTL,
        path="/",
    )
    response.headers["X-Session-ID"] = app_sess.session_id
    response.headers["X-CSRF-Token"] = auth_sess["csrf_token"]
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    return {
        "user": user,
        "session_id": app_sess.session_id,
        "csrf_token": auth_sess["csrf_token"],
        "expires_in": auth_sess["expires_in"],
    }


@app.post("/api/auth/logout")
def logout_account(request: Request, response: Response):
    """Revoke current authentication token and clear auth_session cookie."""
    _resolve_auth_user(request, required=True)
    raw_token, _ = _extract_auth_token(request)
    if raw_token:
        auth_store.revoke_auth_token(raw_token)
    response.delete_cookie("auth_session", path="/")
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    return {"status": "logged_out"}


@app.get("/api/auth/me")
def get_current_user(request: Request, response: Response):
    """
    Return the currently authenticated user identity and session-bound CSRF token
    so page reloads can restore CSRF protection in JS memory without storing secrets in browser storage.
    """
    user = _resolve_auth_user(request, required=True)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    return {
        "user_id": user["user_id"],
        "email": user["email"],
        "csrf_token": user["csrf_token"],
    }


# ---------------------------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def healthcheck():
    """System health check verifying OCR, Groq LLM status, and API availability."""
    try:
        active_sessions = session_store.active_sessions_count()
    except Exception:
        active_sessions = None
    return {
        "status": "healthy",
        "app": "FormSaathi",
        "version": "1.0.0",
        "groq_configured": _is_valid_groq_key(GROQ_API_KEY),
        "ocr_engine": "EasyOCR + PyTorch",
        "integrity_engine": "Pydantic v2",
        "pdf_engine": "ReportLab",
        "session_management": "Isolated Per-User Sessions",
        "active_sessions": active_sessions,
    }


def _check_runtime_readiness() -> bool:
    """
    Lightweight, bounded readiness check for required core components.
    In production or explicit Redis mode, verifies Redis connectivity, session store,
    and distributed rate limiter. Does not contact optional Groq or require PYTHON_ML_URL.
    """
    try:
        if is_redis_required_for_sessions() or is_redis_required_for_rate_limit():
            if not ping_redis():
                return False
            if is_redis_required_for_sessions() and (not session_store.ping() or not auth_store.ping()):
                return False
            if is_redis_required_for_rate_limit() and not rate_limiter.ping():
                return False
        else:
            if session_store is None or session_store.active_sessions_count() < 0:
                return False

        kb_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge_base", "documents")
        if not os.path.isdir(kb_dir):
            return False
        import pypdfium2  # noqa: F401
        import reportlab  # noqa: F401
        return True
    except Exception:
        return False


@app.get("/api/ready")
def readiness_check():
    """
    Readiness probe returning 200 when core runtime components are initialized,
    or 503 when required dependencies are unavailable.
    """
    if not _check_runtime_readiness():
        return JSONResponse(status_code=503, content={"status": "not_ready"})
    return {"status": "ready"}


@app.get("/api/profile")
def get_current_profile(request: Request, response: Response):
    """Retrieve the isolated applicant profile for the calling session."""
    session = resolve_session(request, response)
    profile = session.profile
    return {
        "session_id": session.session_id,
        "profile": _mask_profile_aadhaar(profile.model_dump()),
        "completion_percentage": profile.completion_percentage(),
        "missing_fields": profile.missing_fields(),
        "last_errors": session.last_errors
    }


@app.post("/api/profile")
def update_profile(payload: ProfileUpdateRequest, request: Request, response: Response):
    """Manually update or correct any profile section within the calling session."""
    session = resolve_session(request, response)
    raw_dict = payload.model_dump(exclude_unset=True)
    new_profile, errors = build_profile_leniently(raw_dict)
    updated_profile = session.update_profile(new_profile, errors)

    return {
        "success": True,
        "session_id": session.session_id,
        "profile": _mask_profile_aadhaar(updated_profile.model_dump()),
        "completion_percentage": updated_profile.completion_percentage(),
        "missing_fields": updated_profile.missing_fields(),
        "errors": errors
    }


@app.post("/api/upload")
async def upload_document(
    request: Request,
    response: Response,
    file: UploadFile = File(...)
):
    """
    Secure multi-format document upload endpoint (JPEG, PNG, and multi-page PDF).
    Enforces 10MB limit, 5000px dimension ceiling, 20-page cap, OpenCV image
    preprocessing, and detailed EasyOCR extraction with confidence scores.
    """
    session = resolve_session(request, response)
    rl_headers = rate_limiter.enforce("upload", request, session_id=session.session_id)
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv

    # 1. Fail closed before reading/processing if OCR is disabled in this deployment profile
    if not is_ocr_enabled():
        raise HTTPException(
            status_code=503,
            detail="OCR processing is disabled in this deployment profile (OCR_ENABLED=false).",
        )

    # 2. Strictly validate and stream-read upload content
    contents = await validate_and_read_upload(file)

    try:
        with HeavyOperationGuard():
            # 3. Run OpenCV preprocessing & EasyOCR extraction off the asyncio event loop
            ocr_result = await run_in_threadpool(
                process_document_ocr,
                contents,
                file.filename or "uploaded_document",
            )

        # 3. Form section understanding
        section_result = classify_form_sections(ocr_result.combined_lines)

        # 4. Smart field mapping and conflict detection
        field_mappings = build_field_mappings(
            extracted_entities=ocr_result.parsed_fields,
            current_profile=session.profile,
            verified_fields=session.verified_fields,
            source_document=file.filename or "uploaded_document",
            source_page_number=1,
            default_ocr_confidence=ocr_result.overall_confidence,
        )
        session.set_field_mappings(field_mappings)

        # 5. Isolated session profile update thread-safely (protecting verified fields)
        new_profile, errors = build_profile_leniently(ocr_result.parsed_fields)
        updated_profile = session.update_profile(new_profile, errors, protect_verified=True)

        completion_pct = updated_profile.completion_percentage()
        missing = updated_profile.missing_fields()

        return {
            "success": True,
            "session_id": session.session_id,
            "filename": file.filename,
            "total_pages": ocr_result.total_pages,
            "overall_confidence": ocr_result.overall_confidence,
            "low_confidence_count": ocr_result.low_confidence_count,
            "requires_manual_review": ocr_result.requires_manual_review,
            "pages": [p.model_dump() for p in ocr_result.pages],
            "extracted_lines_count": len(ocr_result.combined_lines),
            "sample_lines": ocr_result.combined_lines[:10],
            "parsed_fields": ocr_result.parsed_fields,
            "sections": section_result.model_dump(),
            "field_mappings": [m.model_dump() for m in field_mappings],
            "profile": _mask_profile_aadhaar(updated_profile.model_dump()),
            "completion_percentage": completion_pct,
            "missing_fields": missing,
            "errors": errors,
            "assistant_message": ocr_result.assistant_message
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"OCR extraction failed: {str(exc)}")


@app.post("/api/sections")
def analyze_sections(payload: Optional[SectionsRequest] = None, request: Request = None, response: Response = None):
    """
    Classify form sections (Personal Info, Education, Category/Reservation, Domicile, etc.)
    from document OCR text lines with explainable confidence and evidence lines.
    """
    lines = payload.lines if payload and payload.lines else []
    result = classify_form_sections(lines)
    return result.model_dump()


@app.get("/api/field-mappings")
def get_field_mappings(request: Request, response: Response):
    """
    Retrieve current field mapping proposals for calling session,
    including conflicts, verification status, and source attributions.
    """
    session = resolve_session(request, response)
    mappings = session.get_field_mappings()
    conflicts_count = sum(1 for m in mappings if m.get("has_conflict"))
    verified_count = sum(1 for m in mappings if m.get("is_verified"))
    return {
        "session_id": session.session_id,
        "items": mappings,
        "total_items": len(mappings),
        "conflicts_count": conflicts_count,
        "verified_count": verified_count,
    }


@app.post("/api/field-mappings/confirm")
def confirm_field_mapping(payload: ConfirmMappingRequest, request: Request, response: Response):
    """
    Confirm or correct an extracted field, protecting it from future automatic overwrites.
    """
    session = resolve_session(request, response)
    updated_profile = session.confirm_field_mapping(
        target_field=payload.target_field,
        confirmed_value=payload.confirmed_value,
        verify=payload.is_verified
    )
    # Update mapping status in session
    mappings = session.get_field_mappings()
    for m in mappings:
        if m.get("target_field") == payload.target_field:
            m["is_verified"] = payload.is_verified
            m["has_conflict"] = False
            m["suggested_action"] = "protected"
            m["current_profile_value"] = str(payload.confirmed_value)
            break
    session.set_field_mappings(mappings)

    return {
        "success": True,
        "session_id": session.session_id,
        "target_field": payload.target_field,
        "confirmed_value": payload.confirmed_value,
        "profile": _mask_profile_aadhaar(updated_profile.model_dump()),
        "completion_percentage": updated_profile.completion_percentage(),
        "missing_fields": updated_profile.missing_fields()
    }


# ---------------------------------------------------------------------------
# Phase 4: Form Structure Detection Endpoints (Milestone 4.1)
# ---------------------------------------------------------------------------

@app.post("/api/forms/analyze")
async def analyze_form_upload(
    request: Request,
    response: Response,
    file: UploadFile = File(...)
):
    """
    Ingests an application form template (PDF or image), performs OpenCV preprocessing
    and EasyOCR extraction, and returns structured detected form fields, mandatory indicators,
    and sections with full page and bounding box provenance.
    Also maps active ApplicantProfile to generate initial form draft.
    """
    session = resolve_session(request, response)
    rl_headers = rate_limiter.enforce("form_analysis", request, session_id=session.session_id)
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv
    if not is_ocr_enabled():
        raise HTTPException(
            status_code=503,
            detail="OCR processing is disabled in this deployment profile (OCR_ENABLED=false).",
        )
    contents = await validate_and_read_upload(file)

    try:
        with HeavyOperationGuard():
            session.set_original_form(contents, file.filename or "form_template.pdf")
            detected_form = await run_in_threadpool(
                analyze_form_document,
                contents,
                file.filename or "form_template.pdf",
            )
            session.detected_form = detected_form.model_dump()
            session.set_page_ocr_meta(detected_form.page_ocr_meta)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
            return {
                "success": True,
                "session_id": session.session_id,
                "form": detected_form.model_dump(),
                "draft": _mask_draft_aadhaar(draft.model_dump()),
            }
    except OCRDisabledError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Form analysis failed due to an internal processing error.")


@app.post("/api/forms/detect-structure")
def detect_form_structure_from_lines(
    payload: FormStructureRequest,
    request: Request,
    response: Response
):
    """
    Direct endpoint to analyze form structure from recognized text lines,
    detecting labels, mandatory indicators, table columns, and sections.
    Also maps active ApplicantProfile to generate initial form draft.
    """
    session = resolve_session(request, response)
    rl_headers = rate_limiter.enforce("form_analysis", request, session_id=session.session_id)
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv
    lines = payload.lines or []
    with HeavyOperationGuard():
        detected_form = detect_form_structure(lines, filename=payload.filename or "template.pdf")
    session.detected_form = detected_form.model_dump()
    draft = FormFillerService.map_profile_to_form(
        profile=session.profile,
        form=detected_form,
        verified_fields=session.verified_fields,
        field_mappings=session.get_field_mappings(),
    )
    session.set_form_draft(draft)
    return {
        "success": True,
        "session_id": session.session_id,
        "form": detected_form.model_dump(),
        "draft": _mask_draft_aadhaar(draft.model_dump()),
    }


@app.get("/api/forms/detected")
def get_current_detected_form(request: Request, response: Response):
    """Retrieve the currently analyzed form structure for calling session."""
    session = resolve_session(request, response)
    return {
        "session_id": session.session_id,
        "has_form": session.detected_form is not None,
        "form": session.detected_form,
    }


@app.get("/api/forms/draft")
def get_current_form_draft(request: Request, response: Response):
    """
    Retrieve the active form draft for the calling session,
    including mapped profile values, provenance, and conflict statuses.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None and session.detected_form is not None:
        try:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        except Exception:
            draft = None

    return {
        "session_id": session.session_id,
        "has_draft": draft is not None,
        "draft_revision_hash": session.compute_draft_revision_hash() if draft else None,
        "draft": _mask_draft_aadhaar(draft.model_dump()) if draft else None,
    }


@app.post("/api/forms/draft/update-field")
def update_draft_field_endpoint(
    payload: UpdateDraftFieldRequest,
    request: Request,
    response: Response,
):
    """
    Update a draft field value, resolve conflicts, accept suggested profile values,
    or lock/unlock verified fields.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form first."
            )

    try:
        updated_field, message = FormFillerService.update_draft_field(
            draft=draft,
            request=payload,
            session_verified_fields=session.verified_fields,
        )
        session.set_form_draft(draft)

        field_dict = updated_field.model_dump()
        prov = field_dict.get("provenance") or {}
        if prov.get("profile_key") == "identity.aadhaar_number":
            field_dict["final_value"] = mask_aadhaar_value(field_dict.get("final_value"))
            field_dict["suggested_value"] = mask_aadhaar_value(field_dict.get("suggested_value"))

        return {
            "success": True,
            "message": message,
            "field": field_dict,
            "draft_summary": {
                "mapped": draft.mapped_fields_count,
                "unmapped": draft.unmapped_fields_count,
                "conflicts": draft.conflict_fields_count,
                "needs_review": draft.needs_review_count,
                "locked": draft.locked_fields_count,
                "completion_percentage": draft.completion_percentage,
            },
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Phase 4: Missing Information & Document Checklist Endpoints (Milestone 4.4)
# ---------------------------------------------------------------------------

@app.get("/api/forms/missing-information")
def get_missing_information_analysis_endpoint(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Audit active application draft to identify missing fields, unconfirmed values,
    conflicts, and dynamic readiness score without guessing mandatory status.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    analysis = MissingInformationService.analyze_application(
        draft=draft,
        profile=session.profile,
        session_verified_fields=session.verified_fields,
        language=lang,
    )
    return {
        "success": True,
        "session_id": session.session_id,
        "analysis": analysis.model_dump(),
    }


@app.get("/api/forms/document-checklist")
def get_document_checklist_endpoint(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Generate applicant-specific supporting document checklist grounded in
    the 4-Level Evidence Hierarchy (Form Evidence, Official Guidelines, General Guidance, Insufficient Evidence).
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    detected_form_obj = None
    if session.detected_form is not None:
        try:
            detected_form_obj = DetectedFormStructure.model_validate(session.detected_form)
        except Exception:
            pass

    checklist = DocumentChecklistService.generate_checklist(
        draft=draft,
        detected_form=detected_form_obj,
        profile=session.profile,
        session_field_mappings=session.get_field_mappings(),
        checklist_overrides=session.get_checklist_overrides(),
        language=lang,
    )
    return {
        "success": True,
        "session_id": session.session_id,
        "checklist": checklist.model_dump(),
    }


@app.get("/api/forms/action-tasks")
def get_action_tasks_endpoint(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Retrieve prioritized actionable tasks (missing info, unconfirmed review, conflicts, documents)
    for the applicant to complete prior to final submission.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    analysis = MissingInformationService.analyze_application(
        draft=draft,
        profile=session.profile,
        session_verified_fields=session.verified_fields,
        language=lang,
    )
    tasks = MissingInformationService.generate_action_tasks(
        draft=draft,
        analysis=analysis,
        language=lang,
        task_overrides=session.get_action_task_overrides(),
    )
    pending_count = sum(1 for t in tasks if t.status == "pending")
    completed_count = sum(1 for t in tasks if t.status == "completed")
    high_pri_count = sum(1 for t in tasks if t.priority == "high" and t.status != "completed")

    return {
        "success": True,
        "session_id": session.session_id,
        "total_tasks": len(tasks),
        "pending_tasks_count": pending_count,
        "completed_tasks_count": completed_count,
        "high_priority_count": high_pri_count,
        "tasks": [t.model_dump() for t in tasks],
    }


@app.post("/api/forms/document-checklist/update-status")
def update_checklist_status_endpoint(
    payload: UpdateChecklistStatusRequest,
    request: Request,
    response: Response,
):
    """
    Update applicant document checklist status (uploaded, under_review, needs_replacement, etc.).
    Blocks applicant self-verification ('verified') and enforces allowed state transitions.
    Guarantees session isolation and validates status enumeration.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None and session.detected_form is None:
        raise HTTPException(
            status_code=400,
            detail="No active form draft found in this session."
        )

    # H-2: Applicants cannot self-assign system-verified status
    if payload.status == DocumentVerificationStatus.VERIFIED:
        raise HTTPException(
            status_code=403,
            detail="Applicants cannot mark documents as 'verified'. Only an authorized verification workflow can assign 'verified'."
        )

    # M-3: Enforce valid state-machine transitions for applicant-controlled updates
    existing_override = session.get_checklist_overrides().get(payload.checklist_id, {})
    current_status = DocumentVerificationStatus.NOT_PROVIDED
    if existing_override and "status" in existing_override:
        try:
            current_status = DocumentVerificationStatus(existing_override["status"])
        except ValueError:
            current_status = DocumentVerificationStatus.NOT_PROVIDED
    elif draft is not None:
        detected_form_obj = None
        if session.detected_form is not None:
            try:
                detected_form_obj = DetectedFormStructure.model_validate(session.detected_form)
            except Exception:
                pass
        current_checklist = DocumentChecklistService.generate_checklist(
            draft=draft,
            detected_form=detected_form_obj,
            profile=session.profile,
            session_field_mappings=session.get_field_mappings(),
            checklist_overrides=session.get_checklist_overrides(),
        )
        matched = next((i for i in current_checklist.items if i.checklist_id == payload.checklist_id), None)
        if matched is not None:
            current_status = matched.verification_status

    allowed_transitions = {
        DocumentVerificationStatus.NOT_PROVIDED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.UPLOADED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.UNDER_REVIEW: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.REJECTED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.EXPIRED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.NEEDS_REPLACEMENT: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.VERIFIED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
    }
    allowed_next = allowed_transitions.get(current_status, set())
    if payload.status not in allowed_next:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid status transition from '{current_status.value}' to '{payload.status.value}'. "
                f"Allowed transitions: {sorted(s.value for s in allowed_next)}"
            ),
        )

    # Store override thread-safely in session
    session.set_checklist_override(
        checklist_id=payload.checklist_id,
        data={
            "status": payload.status.value,
            "uploaded_filename": payload.uploaded_filename,
            "notes": payload.notes,
            "updated_at": time.time(),
        }
    )
    return {
        "success": True,
        "message": f"Updated checklist status for '{payload.checklist_id}' to '{payload.status.value}'.",
        "checklist_id": payload.checklist_id,
        "previous_status": current_status.value,
        "new_status": payload.status.value,
    }


@app.post("/api/forms/action-tasks/update-status")
def update_action_task_status_endpoint(
    payload: UpdateActionTaskStatusRequest,
    request: Request,
    response: Response,
):
    """
    Update an actionable task status (completed, skipped, in_progress, pending).
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None and session.detected_form is None:
        raise HTTPException(
            status_code=400,
            detail="No active form draft found in this session."
        )

    valid_statuses = {"pending", "in_progress", "completed", "skipped"}
    if payload.status.lower() not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid task status '{payload.status}'. Valid choices: {sorted(valid_statuses)}"
        )

    session.set_action_task_override(
        task_id=payload.task_id,
        data={
            "status": payload.status.lower(),
            "notes": payload.notes,
            "updated_at": time.time(),
        }
    )
    return {
        "success": True,
        "message": f"Task '{payload.task_id}' updated to '{payload.status.lower()}'.",
        "task_id": payload.task_id,
        "status": payload.status.lower(),
    }


# ---------------------------------------------------------------------------
# Phase 4: Multilingual Guided Form Completion Endpoints (Milestone 4.3)
# ---------------------------------------------------------------------------

@app.get("/api/forms/guidance/step/current")
def get_current_guidance_step(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Retrieve pedagogical field guidance for the current step in the confirmation workflow.
    Supports English ('en'), Hindi ('hi'), and Hinglish ('hinglish').
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form first."
            )

    try:
        step_info = FormGuidanceService.get_current_step(draft, language=lang)
        return {
            "success": True,
            "session_id": session.session_id,
            "step": step_info.model_dump(),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/forms/guidance/{field_id}")
def get_field_guidance_endpoint(
    field_id: str,
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Retrieve multilingual explanation, purpose, format, requirement status, and examples
    for a specific form field.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form first."
            )

    try:
        guidance = FormGuidanceService.get_field_guidance(draft, field_id=field_id, language=lang)
        return {
            "success": True,
            "session_id": session.session_id,
            "guidance": guidance.model_dump(),
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/forms/guidance/confirm-step")
def confirm_guidance_step_endpoint(
    payload: ConfirmFieldStepRequest,
    request: Request,
    response: Response,
):
    """
    Process applicant interactive confirmation action (accept, edit, reject, skip, previous, next)
    for a field during guided form completion.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form first."
            )

    try:
        step_response = FormGuidanceService.confirm_field_step(
            draft=draft,
            request=payload,
            session_verified_fields=session.verified_fields,
        )
        session.set_form_draft(draft)
        return step_response.model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Phase 4: Missing Information & Document Checklist Endpoints (Milestone 4.4)
# ---------------------------------------------------------------------------

@app.get(
    "/api/forms/missing-information",
    operation_id="legacy_shadow_get_missing_information_analysis",
)
def get_missing_information_analysis_endpoint(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Audit active application draft to identify missing fields, unconfirmed values,
    conflicts, and dynamic readiness score without guessing mandatory status.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    analysis = MissingInformationService.analyze_application(
        draft=draft,
        profile=session.profile,
        session_verified_fields=session.verified_fields,
        language=lang,
    )
    return {
        "success": True,
        "session_id": session.session_id,
        "analysis": analysis.model_dump(),
    }


@app.get("/api/forms/document-checklist", operation_id="legacy_shadow_get_document_checklist")
def get_document_checklist_endpoint(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Generate applicant-specific supporting document checklist grounded in
    the 4-Level Evidence Hierarchy (Form Evidence, Official Guidelines, General Guidance, Insufficient Evidence).
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    detected_form_obj = None
    if session.detected_form is not None:
        try:
            detected_form_obj = DetectedFormStructure.model_validate(session.detected_form)
        except Exception:
            pass

    checklist = DocumentChecklistService.generate_checklist(
        draft=draft,
        detected_form=detected_form_obj,
        profile=session.profile,
        session_field_mappings=session.get_field_mappings(),
        checklist_overrides=session.get_checklist_overrides(),
        language=lang,
    )
    return {
        "success": True,
        "session_id": session.session_id,
        "checklist": checklist.model_dump(),
    }


@app.get("/api/forms/action-tasks", operation_id="legacy_shadow_get_action_tasks")
def get_action_tasks_endpoint(
    request: Request,
    response: Response,
    lang: str = "en",
):
    """
    Retrieve prioritized actionable tasks (missing info, unconfirmed review, conflicts, documents)
    for the applicant to complete prior to final submission.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None:
        if session.detected_form is not None:
            detected_form = DetectedFormStructure.model_validate(session.detected_form)
            draft = FormFillerService.map_profile_to_form(
                profile=session.profile,
                form=detected_form,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(draft)
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    analysis = MissingInformationService.analyze_application(
        draft=draft,
        profile=session.profile,
        session_verified_fields=session.verified_fields,
        language=lang,
    )
    tasks = MissingInformationService.generate_action_tasks(
        draft=draft,
        analysis=analysis,
        language=lang,
        task_overrides=session.get_action_task_overrides(),
    )
    pending_count = sum(1 for t in tasks if t.status == "pending")
    completed_count = sum(1 for t in tasks if t.status == "completed")
    high_pri_count = sum(1 for t in tasks if t.priority == "high" and t.status != "completed")

    return {
        "success": True,
        "session_id": session.session_id,
        "total_tasks": len(tasks),
        "pending_tasks_count": pending_count,
        "completed_tasks_count": completed_count,
        "high_priority_count": high_pri_count,
        "tasks": [t.model_dump() for t in tasks],
    }


@app.post("/api/forms/document-checklist/update-status", operation_id="legacy_shadow_update_checklist_status")
def update_checklist_status_endpoint(
    payload: UpdateChecklistStatusRequest,
    request: Request,
    response: Response,
):
    """
    Update applicant document checklist status (uploaded, under_review, needs_replacement, etc.).
    Blocks applicant self-verification ('verified') and enforces allowed state transitions.
    Guarantees session isolation and validates status enumeration.
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None and session.detected_form is None:
        raise HTTPException(
            status_code=400,
            detail="No active form draft found in this session."
        )

    # H-2: Applicants cannot self-assign system-verified status
    if payload.status == DocumentVerificationStatus.VERIFIED:
        raise HTTPException(
            status_code=403,
            detail="Applicants cannot mark documents as 'verified'. Only an authorized verification workflow can assign 'verified'."
        )

    # M-3: Enforce valid state-machine transitions for applicant-controlled updates
    existing_override = session.get_checklist_overrides().get(payload.checklist_id, {})
    current_status = DocumentVerificationStatus.NOT_PROVIDED
    if existing_override and "status" in existing_override:
        try:
            current_status = DocumentVerificationStatus(existing_override["status"])
        except ValueError:
            current_status = DocumentVerificationStatus.NOT_PROVIDED
    elif draft is not None:
        detected_form_obj = None
        if session.detected_form is not None:
            try:
                detected_form_obj = DetectedFormStructure.model_validate(session.detected_form)
            except Exception:
                pass
        current_checklist = DocumentChecklistService.generate_checklist(
            draft=draft,
            detected_form=detected_form_obj,
            profile=session.profile,
            session_field_mappings=session.get_field_mappings(),
            checklist_overrides=session.get_checklist_overrides(),
        )
        matched = next((i for i in current_checklist.items if i.checklist_id == payload.checklist_id), None)
        if matched is not None:
            current_status = matched.verification_status

    allowed_transitions = {
        DocumentVerificationStatus.NOT_PROVIDED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.UPLOADED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.UNDER_REVIEW: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.REJECTED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.EXPIRED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.NEEDS_REPLACEMENT: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.UNDER_REVIEW,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
        DocumentVerificationStatus.VERIFIED: {
            DocumentVerificationStatus.UPLOADED,
            DocumentVerificationStatus.NEEDS_REPLACEMENT,
        },
    }
    allowed_next = allowed_transitions.get(current_status, set())
    if payload.status not in allowed_next:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid status transition from '{current_status.value}' to '{payload.status.value}'. "
                f"Allowed transitions: {sorted(s.value for s in allowed_next)}"
            ),
        )

    # Store override thread-safely in session
    session.set_checklist_override(
        checklist_id=payload.checklist_id,
        data={
            "status": payload.status.value,
            "uploaded_filename": payload.uploaded_filename,
            "notes": payload.notes,
            "updated_at": time.time(),
        }
    )
    return {
        "success": True,
        "message": f"Updated checklist status for '{payload.checklist_id}' to '{payload.status.value}'.",
        "checklist_id": payload.checklist_id,
        "previous_status": current_status.value,
        "new_status": payload.status.value,
    }


@app.post("/api/forms/action-tasks/update-status", operation_id="legacy_shadow_update_action_task_status")
def update_action_task_status_endpoint(
    payload: UpdateActionTaskStatusRequest,
    request: Request,
    response: Response,
):
    """
    Update an actionable task status (completed, skipped, in_progress, pending).
    """
    session = resolve_session(request, response)
    draft = session.get_form_draft()
    if draft is None and session.detected_form is None:
        raise HTTPException(
            status_code=400,
            detail="No active form draft found in this session."
        )

    valid_statuses = {"pending", "in_progress", "completed", "skipped"}
    if payload.status.lower() not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid task status '{payload.status}'. Valid choices: {sorted(valid_statuses)}"
        )

    session.set_action_task_override(
        task_id=payload.task_id,
        data={
            "status": payload.status.lower(),
            "notes": payload.notes,
            "updated_at": time.time(),
        }
    )
    return {
        "success": True,
        "message": f"Task '{payload.task_id}' updated to '{payload.status.lower()}'.",
        "task_id": payload.task_id,
        "status": payload.status.lower(),
    }


# ---------------------------------------------------------------------------
# Phase 4: Original Form-Preserving Draft PDF Generation Endpoints (Milestone 4.5)
# ---------------------------------------------------------------------------

@app.post("/api/forms/draft/generate")
def generate_draft_pdf_endpoint(
    payload: GenerateDraftPDFRequest,
    request: Request,
    response: Response,
):
    """
    Generate a watermarked, applicant-reviewed Draft PDF preserving the original form layout
    when reliable alignment is achieved, or falling back to a structured draft PDF.
    Requires explicit applicant confirmation (applicant_confirmed=True).
    """
    session = resolve_session(request, response)
    rl_headers = rate_limiter.enforce("pdf_generation", request, session_id=session.session_id)
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv
    if not payload.applicant_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Explicit applicant confirmation (applicant_confirmed=True) is required before generating a Draft PDF."
        )

    # M-C: Strictly validate mandatory draft revision hash format (32-char lowercase hex)
    if not re.fullmatch(r"^[0-9a-f]{32}$", payload.expected_draft_hash or ""):
        raise HTTPException(
            status_code=400,
            detail="Invalid or malformed expected_draft_hash. Must be a 32-character lowercase hexadecimal SHA-256 revision hash."
        )

    # L-3: Capture atomic snapshot under session._lock (no mutable session reads outside lock)
    draft, orig_bytes, orig_filename, page_ocr_meta, current_hash, detected_form_dict, profile_snap = (
        session.snapshot_for_pdf_generation()
    )

    if draft is None:
        if detected_form_dict is not None:
            detected_form_tmp = DetectedFormStructure.model_validate(detected_form_dict)
            mapped_draft = FormFillerService.map_profile_to_form(
                profile=profile_snap,
                form=detected_form_tmp,
                verified_fields=session.verified_fields,
                field_mappings=session.get_field_mappings(),
            )
            session.set_form_draft(mapped_draft)
            draft, orig_bytes, orig_filename, page_ocr_meta, current_hash, detected_form_dict, profile_snap = (
                session.snapshot_for_pdf_generation()
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="No active form draft found in this session. Please upload a form template first."
            )

    if draft is None:
        raise HTTPException(
            status_code=400,
            detail="No active form draft found in this session. Please upload a form template first."
        )

    detected_form_obj = None
    if detected_form_dict is not None:
        try:
            detected_form_obj = DetectedFormStructure.model_validate(detected_form_dict)
        except Exception:
            pass

    if payload.expected_draft_hash != current_hash:
        raise HTTPException(
            status_code=409,
            detail="Form draft or original document changed after review. Please re-review and re-confirm before generating Draft PDF."
        )

    try:
        with HeavyOperationGuard():
            pdf_bytes, metadata = DraftPDFGeneratorService.generate_draft_pdf(
                draft=draft,
                profile=profile_snap,
                detected_form=detected_form_obj,
                original_bytes=orig_bytes,
                original_filename=orig_filename,
                confirmed_field_ids=set(payload.confirmed_field_ids),
                applicant_confirmed=payload.applicant_confirmed,
                language=payload.language,
                page_ocr_meta=page_ocr_meta,
            )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Draft PDF generation failed cleanly. No personal details exposed."
        )

    meta_dict = metadata.model_dump()
    session.store_generated_draft(metadata.draft_id, pdf_bytes, meta_dict)

    return {
        "success": True,
        "metadata": meta_dict,
    }


@app.get("/api/forms/draft/download/{draft_id}")
def download_draft_pdf_endpoint(
    draft_id: str,
    request: Request,
    response: Response,
):
    """
    Stream a generated Draft PDF strictly to the owning session.
    Blocks cross-session downloads and enforces private no-store cache headers.
    """
    session = resolve_session(request, response)
    entry = session.get_generated_draft(draft_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Draft PDF not found for this session."
        )

    pdf_bytes = entry["pdf_bytes"]
    filename = entry["metadata"].get("filename", "FormSaathi_Draft.pdf")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Session-ID": session.session_id,
            "Cache-Control": "no-store, no-cache, must-revalidate, private",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/forms/draft/original-preview")
def preview_original_form_endpoint(
    request: Request,
    response: Response,
):
    """
    Stream the calling session's uploaded original form (PDF or image) for preview
    in the Draft PDF Review section, strictly isolated to the owning session.
    """
    session = resolve_session(request, response)
    orig_bytes, orig_filename = session.get_original_form()
    if not orig_bytes:
        raise HTTPException(status_code=404, detail="No original form uploaded in this session.")

    fname_lower = (orig_filename or "").lower()
    if orig_bytes.startswith(b"%PDF") or fname_lower.endswith(".pdf"):
        media_type = "application/pdf"
    elif fname_lower.endswith(".png"):
        media_type = "image/png"
    else:
        media_type = "image/jpeg"

    return Response(
        content=orig_bytes,
        media_type=media_type,
        headers={
            "X-Session-ID": session.session_id,
            "Cache-Control": "no-store, no-cache, must-revalidate, private",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/api/rag-query")
def execute_rag_query(payload: RAGQueryRequest, request: Request):
    """
    Direct RAG query endpoint answering government form and guidelines questions
    with strict provenance citations, multilingual Hinglish/Hindi understanding, and honest refusal.
    """
    consent = resolve_external_ai_consent(
        payload.consent_external_ai,
        request.headers.get("X-Consent-External-AI"),
    )
    ans = answer_rag_query(payload.query, top_k=payload.top_k, allow_cloud_ai=consent)
    return ans.model_dump()


@app.post("/api/chat")
def handle_chat_message(
    chat_req: ChatRequest,
    request: Request,
    response: Response
):
    """
    Conversational gap-filling endpoint isolated to the calling user session,
    with intelligent routing between profile entity updates and official RAG guideline answers.
    Respects user privacy consent before calling external cloud AI services.
    """
    session = resolve_session(request, response)
    text = chat_req.message.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    # Privacy consent verification: explicit opt-in required for external cloud LLM calls
    consent = resolve_external_ai_consent(
        chat_req.consent_external_ai,
        request.headers.get("X-Consent-External-AI"),
    )

    # 1. Check if the message is seeking official guidelines, eligibility, validity, or advice
    rag_triggers = [
        "?", "eligibility", "kya", "validity", "income", "ews", "obc", "upsc", "nsp",
        "certificate", "rules", "format", "kaun", "rule", "criteria", "limit",
        "chhatravritti", "documents", "marksheet", "digilocker", "domicile", "sc", "st"
    ]
    is_guideline_query = any(kw in text.lower() for kw in rag_triggers)
    rag_answer = None

    if is_guideline_query:
        rag_res = answer_rag_query(text, allow_cloud_ai=consent)
        if rag_res.is_grounded:
            rag_answer = rag_res

    # 2. Extract applicant entities (e.g. user sharing their name, dob, phone, etc.)
    extracted_entities = extract_entities_from_message(text, allow_cloud_ai=consent)

    # 3. Update calling session profile thread-safely
    new_profile, errors = build_profile_leniently(extracted_entities)
    updated_profile = session.update_profile(new_profile, errors, protect_verified=True)

    completion_pct = updated_profile.completion_percentage()
    missing = updated_profile.missing_fields()

    # 4. Generate conversational reply
    if rag_answer and rag_answer.is_grounded:
        reply = rag_answer.answer
        if rag_answer.citations:
            citation_lines = "\n\n**Official Sources Cited:**\n" + "\n".join(
                f"- [{c.title}]({c.source_url}) ({c.issuing_authority}, Page {c.page_number})"
                for c in rag_answer.citations
            )
            reply += citation_lines
    else:
        reply = generate_assistant_response(extracted_entities, missing, completion_pct)

    return {
        "reply": reply,
        "session_id": session.session_id,
        "extracted_entities": extracted_entities,
        "profile": _mask_profile_aadhaar(updated_profile.model_dump()),
        "completion_percentage": completion_pct,
        "missing_fields": missing,
        "errors": errors,
        "rag": rag_answer.model_dump() if rag_answer else None
    }


@app.get("/api/export-pdf")
def export_application_pdf(request: Request, response: Response):
    """
    Generate and stream the official ReportLab PDF dossier for the calling session.
    """
    session = resolve_session(request, response)
    rl_headers = rate_limiter.enforce("pdf_generation", request, session_id=session.session_id)
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv
    with HeavyOperationGuard():
        pdf_bytes = generate_application_pdf(session.profile)

    candidate_name = session.profile.personal.full_name or "Applicant"
    safe_name = re.sub(r"[^\w\-]", "_", candidate_name)
    filename = f"FormSaathi_{safe_name}_Dossier.pdf"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Session-ID": session.session_id,
            "Cache-Control": "no-store, no-cache, must-revalidate, private",
            "Pragma": "no-cache"
        }
    )


@app.post("/api/reset")
def reset_profile(request: Request, response: Response):
    """Reset ONLY the current calling session's profile to empty state."""
    session = resolve_session(request, response)
    session.reset()
    return {
        "status": "success",
        "session_id": session.session_id,
        "message": "Applicant profile for your session has been reset.",
        "profile": _mask_profile_aadhaar(session.profile.model_dump()),
        "completion_percentage": 0,
        "missing_fields": session.profile.missing_fields()
    }


# ---------------------------------------------------------------------------
# Static Frontend & Presentation Routes
# ---------------------------------------------------------------------------

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
formsaathi_root = os.path.dirname(backend_dir)

candidates = [
    os.path.join(formsaathi_root, "frontend"),
    os.path.join(backend_dir, "frontend"),
]
frontend_dir = candidates[0]
for c in candidates:
    if os.path.exists(os.path.join(c, "index.html")):
        frontend_dir = c
        break

def _find_workspace_root():
    cur = os.path.abspath(__file__)
    for _ in range(6):
        cur = os.path.dirname(cur)
        if os.path.exists(os.path.join(cur, "FormSaathi_Presentation.html")):
            return cur
    return os.path.abspath(".")

workspace_root = _find_workspace_root()

if os.path.exists(frontend_dir):
    app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="frontend")

@app.get("/")
def serve_index():
    """Serve the full-stack web application frontend."""
    index_file = os.path.join(frontend_dir, "index.html")
    if os.path.exists(index_file):
        return FileResponse(index_file)
    return {"message": "FormSaathi API is active."}

@app.get("/hub")
def serve_hub():
    """Serve the multi-asset project hub."""
    hub_file = os.path.join(workspace_root, "index.html")
    if os.path.exists(hub_file):
        return FileResponse(hub_file)
    return FileResponse(os.path.join(frontend_dir, "index.html"))

@app.get("/FormSaathi_Presentation.html")
def serve_presentation():
    return FileResponse(os.path.join(workspace_root, "FormSaathi_Presentation.html"))

@app.get("/FormSaathi_Presentation.pptx")
def serve_pptx():
    return FileResponse(
        os.path.join(workspace_root, "FormSaathi_Presentation.pptx"),
        filename="FormSaathi_Presentation.pptx",
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )

@app.get("/FormSaathi_Presentation_Guide.md")
def serve_guide():
    return FileResponse(os.path.join(workspace_root, "FormSaathi_Presentation_Guide.md"))

@app.get("/demo_app.html")
def serve_demo_app():
    return FileResponse(os.path.join(workspace_root, "demo_app.html"))

@app.get("/class10_marksheet.jpg")
def serve_sample_marksheet():
    return FileResponse(os.path.join(workspace_root, "class10_marksheet.jpg"))
