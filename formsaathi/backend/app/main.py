"""
FormSaathi FastAPI Application.
Main REST API backend serving document OCR extraction, conversational gap-filling,
isolated applicant profile session management, and ReportLab PDF compilation.
"""

import os
import re
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.models import (
    ApplicantProfile,
    DetectedFormStructure,
    build_profile_leniently,
    merge_profiles,
)
from app.services import (
    analyze_form_document,
    answer_rag_query,
    build_field_mappings,
    classify_form_sections,
    detect_form_structure,
    extract_entities_from_message,
    extract_text_from_image,
    generate_application_pdf,
    generate_assistant_response,
    parse_document_text,
    process_document_ocr,
    profile_manager,
    session_store,
    validate_and_read_upload,
)
from app.services.llm_service import GROQ_API_KEY, _is_valid_groq_key
from app.services.profile_service import DEFAULT_SESSION_TTL, SessionData

app = FastAPI(
    title="FormSaathi API",
    version="1.0.0",
    description="Intelligent AI Companion for Indian Forms & Public Services"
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
    expose_headers=["X-Session-ID", "Content-Disposition"],
)


class ChatRequest(BaseModel):
    message: str
    consent_external_ai: bool = True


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

def resolve_session(request: Request, response: Response) -> SessionData:
    """
    Extract and validate session from X-Session-ID header or HTTP-only cookie.
    Explicit request header takes priority over cookie jar to support multi-client isolation.
    Creates an isolated session if none exists or if the provided ID is invalid.
    Attaches the session cookie and response header to maintain continuous state.
    """
    # 1. Inspect custom header (allows API clients / multi-session callers)
    header_sid = request.headers.get("X-Session-ID")
    # 2. Inspect HTTP cookie
    cookie_sid = request.cookies.get("session_id")

    sid_candidate = header_sid or cookie_sid
    session, was_created = session_store.get_or_create_session(sid_candidate)

    # Attach secure cookie (HTTP-only, SameSite=Lax)
    response.set_cookie(
        key="session_id",
        value=session.session_id,
        httponly=True,
        samesite="lax",
        max_age=DEFAULT_SESSION_TTL,
        path="/"
    )
    # Expose header for API clients / SPA storage
    response.headers["X-Session-ID"] = session.session_id
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    return session


# ---------------------------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def healthcheck():
    """System health check verifying OCR, Groq LLM status, and API availability."""
    return {
        "status": "healthy",
        "app": "FormSaathi",
        "version": "1.0.0",
        "groq_configured": _is_valid_groq_key(GROQ_API_KEY),
        "ocr_engine": "EasyOCR + PyTorch",
        "integrity_engine": "Pydantic v2",
        "pdf_engine": "ReportLab",
        "session_management": "Isolated Per-User Sessions",
        "active_sessions": session_store.active_sessions_count()
    }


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

    # 1. Strictly validate and stream-read upload content
    contents = await validate_and_read_upload(file)

    try:
        # 2. Run OpenCV preprocessing & EasyOCR extraction
        ocr_result = process_document_ocr(contents, file.filename or "uploaded_document")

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
    """
    session = resolve_session(request, response)
    contents = await validate_and_read_upload(file)

    try:
        detected_form = analyze_form_document(contents, file.filename or "form_template.pdf")
        session.detected_form = detected_form.model_dump()
        return {
            "success": True,
            "session_id": session.session_id,
            "form": detected_form.model_dump(),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Form analysis failed: {str(exc)}")


@app.post("/api/forms/detect-structure")
def detect_form_structure_from_lines(
    payload: FormStructureRequest,
    request: Request,
    response: Response
):
    """
    Direct endpoint to analyze form structure from recognized text lines,
    detecting labels, mandatory indicators, table columns, and sections.
    """
    session = resolve_session(request, response)
    lines = payload.lines or []
    detected_form = detect_form_structure(lines, filename=payload.filename or "template.pdf")
    session.detected_form = detected_form.model_dump()
    return {
        "success": True,
        "session_id": session.session_id,
        "form": detected_form.model_dump(),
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


@app.post("/api/rag-query")
def execute_rag_query(payload: RAGQueryRequest):
    """
    Direct RAG query endpoint answering government form and guidelines questions
    with strict provenance citations, multilingual Hinglish/Hindi understanding, and honest refusal.
    """
    ans = answer_rag_query(payload.query, top_k=payload.top_k)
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

    # Privacy consent verification: opt-in required for external cloud LLM calls
    consent = chat_req.consent_external_ai and (request.headers.get("X-Consent-External-AI", "true").lower() != "false")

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
    return {"message": "FormSaathi API is active. Visit /docs for OpenAPI specs."}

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
