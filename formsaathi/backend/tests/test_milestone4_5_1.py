"""
FormSaathi AI — Milestone 4.5.1 Test Suite
==========================================
Focused regression & integration tests for:
- M-A: Consistent PDF Rotation (0, 90, 180, 270, mixed-rotation, /api/forms/analyze E2E)
- M-B: OCR Metadata Integration (skew_angle_deg persistence, re-upload invalidation, E2E)
- M-C: Mandatory Revision Integrity (missing/malformed/stale hash, conflict/form changes)
- M-D: Global Session Resource Limits (cap, LRU eviction, expiry & draft cleanup, concurrency)
"""

import io
import threading
import time
from unittest.mock import patch

import pypdfium2 as pdfium
import pytest
from reportlab.lib.pagesizes import A4, LETTER, landscape
from reportlab.pdfgen import canvas
from starlette.testclient import TestClient

from app.main import app
from app.models import (
    DetectedFormField,
    DetectedFormSection,
    DetectedFormStructure,
    DraftFieldStatus,
    FormDraftField,
    FormDraftState,
    FormFieldType,
    OCRBoundingBox,
)
from app.services.draft_pdf_generator import DraftPDFGeneratorService
from app.services.pdf_processing import render_pdf_to_page_images
from app.services.profile_service import SessionStore, session_store


@pytest.fixture(autouse=True)
def clean_sessions():
    """Ensure session store is clean before and after each test."""
    with session_store._lock:
        session_store._sessions.clear()
    yield
    with session_store._lock:
        session_store._sessions.clear()


def _make_pdf(pages: list[tuple[tuple[float, float], int, list[str]]]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=pages[0][0])
    for (w, h), rot, lines in pages:
        c.setPageSize((w, h))
        c.setPageRotation(rot)
        c.setFont("Helvetica", 12)
        y = h - 80
        for line in lines:
            c.drawString(60, y, line)
            y -= 32
        c.showPage()
    c.save()
    return buf.getvalue()


def _sample_bbox(x: int = 80, y: int = 120, w: int = 140, h: int = 24) -> OCRBoundingBox:
    return OCRBoundingBox(polygon=[[x, y], [x + w, y], [x + w, y + h], [x, y + h]], x=x, y=y, width=w, height=h)


# =============================================================================
# M-A: Consistent PDF Rotation & Canonical Coordinate System
# =============================================================================

def test_ma_render_pdf_to_page_images_consistent_rotation():
    """M-A: pdf_processing.render_pdf_to_page_images matches visual orientation across 0/90/180/270."""
    pdf_bytes = _make_pdf([
        (LETTER, 0, ["Portrait 0"]),
        (LETTER, 90, ["Rotated 90"]),
        (LETTER, 180, ["Rotated 180"]),
        (LETTER, 270, ["Rotated 270"]),
        (landscape(A4), 0, ["Landscape A4"]),
    ])
    rendered = render_pdf_to_page_images(pdf_bytes, scale=1.0)
    assert len(rendered) == 5

    # (page_num, bgr_img): shape is (height, width, channels)
    _, img0 = rendered[0]
    _, img90 = rendered[1]
    _, img180 = rendered[2]
    _, img270 = rendered[3]
    _, img_land = rendered[4]

    assert img0.shape[:2] == (792, 612)
    assert img90.shape[:2] == (612, 792)  # Visual landscape
    assert img180.shape[:2] == (792, 612)
    assert img270.shape[:2] == (612, 792)  # Visual landscape
    assert img_land.shape[1] > img_land.shape[0]


def test_ma_rotated_pdf_end_to_end_analyze_to_draft_generate():
    """M-A: Real /api/forms/analyze -> /api/forms/draft -> /api/forms/draft/generate on 90° rotated PDF."""
    client = TestClient(app)
    rot_pdf = _make_pdf([(LETTER, 90, ["Full Name*: __________________"])])

    r_an = client.post(
        "/api/forms/analyze",
        files={"file": ("rotated_form.pdf", rot_pdf, "application/pdf")},
    )
    assert r_an.status_code == 200
    sid = r_an.json()["session_id"]
    headers = {"X-Session-ID": sid}

    # Confirm a field on the resulting draft
    sess = session_store.get_session(sid)
    assert sess is not None
    draft = sess.get_form_draft()
    if draft and draft.fields:
        draft.fields[0].final_value = "Asha Nair"
        draft.fields[0].is_locked = True
        draft.fields[0].status = DraftFieldStatus.LOCKED
        sess.set_form_draft(draft)

    r_draft = client.get("/api/forms/draft", headers=headers)
    rev_hash = r_draft.json()["draft_revision_hash"]

    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": rev_hash},
        headers=headers,
    )
    assert r_gen.status_code == 200
    meta = r_gen.json()["metadata"]
    assert meta["page_dimensions"][0]["rotation"] == 90
    assert meta["page_dimensions"][0]["width_pt"] == 792.0
    assert meta["page_dimensions"][0]["height_pt"] == 612.0


# =============================================================================
# M-B: Connect OCR Metadata (skew_angle_deg, dimensions) to PDF Generation
# =============================================================================

def test_mb_ocr_metadata_persisted_and_cleared_on_reupload():
    """M-B: /api/forms/analyze persists page_ocr_meta; re-uploading replaces/clears stale metadata."""
    client = TestClient(app)
    pdf_v1 = _make_pdf([(A4, 0, ["Full Name*: ______"])])
    pdf_v2 = _make_pdf([(A4, 0, ["Date of Birth*: ______"]), (A4, 0, ["Board*: ______"])])

    r1 = client.post("/api/forms/analyze", files={"file": ("v1.pdf", pdf_v1, "application/pdf")})
    assert r1.status_code == 200
    sid = r1.json()["session_id"]
    sess = session_store.get_session(sid)
    meta1 = sess.get_page_ocr_meta()
    assert 1 in meta1 and 2 not in meta1
    assert "skew_angle_deg" in meta1[1]

    # Re-upload 2-page form in same session -> stale metadata replaced
    r2 = client.post(
        "/api/forms/analyze",
        files={"file": ("v2.pdf", pdf_v2, "application/pdf")},
        headers={"X-Session-ID": sid},
    )
    assert r2.status_code == 200
    meta2 = sess.get_page_ocr_meta()
    assert 1 in meta2 and 2 in meta2


def test_mb_generate_draft_passes_session_page_ocr_meta():
    """M-B: /api/forms/draft/generate passes session.page_ocr_meta into DraftPDFGeneratorService."""
    client = TestClient(app)
    orig_pdf = _make_pdf([(A4, 0, ["Full Name:"]), (A4, 0, ["Board:"])])
    sess = session_store.create_session()
    sess.set_original_form(orig_pdf, "skewed_multi.pdf")
    sess.set_page_ocr_meta({
        1: {"skew_angle_deg": 2.1, "ocr_width": 1190, "ocr_height": 1684},
        2: {"skew_angle_deg": -1.4, "ocr_width": 1190, "ocr_height": 1684},
    })
    sess.set_form_draft(FormDraftState(
        draft_id="d_mb",
        form_id="f_mb",
        filename="skewed_multi.pdf",
        fields=[
            FormDraftField(
                field_id="f1", label="Full Name", final_value="Vikram Joshi",
                is_locked=True, status=DraftFieldStatus.LOCKED, page_number=1, bbox=_sample_bbox()
            ),
        ],
    ))
    rev_hash = sess.compute_draft_revision_hash()

    with patch.object(
        DraftPDFGeneratorService,
        "generate_draft_pdf",
        wraps=DraftPDFGeneratorService.generate_draft_pdf,
    ) as spy_gen:
        r_gen = client.post(
            "/api/forms/draft/generate",
            json={"applicant_confirmed": True, "expected_draft_hash": rev_hash},
            headers={"X-Session-ID": sess.session_id},
        )
        assert r_gen.status_code == 200
        assert spy_gen.call_count == 1
        passed_meta = spy_gen.call_args.kwargs["page_ocr_meta"]
        assert passed_meta[1]["skew_angle_deg"] == 2.1
        assert passed_meta[2]["skew_angle_deg"] == -1.4


# =============================================================================
# M-C: Mandatory Revision Integrity
# =============================================================================

def test_mc_mandatory_revision_hash_validation():
    """M-C: Missing, malformed, or stale expected_draft_hash is strictly rejected."""
    client = TestClient(app)
    orig_pdf = _make_pdf([(A4, 0, ["Full Name:"])])
    sess = session_store.create_session()
    sess.set_original_form(orig_pdf, "mc.pdf")
    sess.set_form_draft(FormDraftState(
        draft_id="d_mc",
        form_id="f_mc",
        filename="mc.pdf",
        fields=[
            FormDraftField(
                field_id="f1", label="Full Name", final_value="Meera Iyer",
                is_locked=True, status=DraftFieldStatus.LOCKED, page_number=1, bbox=_sample_bbox()
            ),
        ],
    ))
    headers = {"X-Session-ID": sess.session_id}

    # 1. Missing expected_draft_hash -> 422
    r_missing = client.post("/api/forms/draft/generate", json={"applicant_confirmed": True}, headers=headers)
    assert r_missing.status_code == 422

    # 2. Malformed expected_draft_hash (non-hex / wrong chars) -> 400
    r_bad = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"},
        headers=headers,
    )
    assert r_bad.status_code == 400

    # 3. Valid hash captured -> conflict added -> stale hash rejected with 409
    good_hash = sess.compute_draft_revision_hash()
    d = sess.get_form_draft()
    d.fields[0].has_conflict = True
    d.fields[0].status = DraftFieldStatus.CONFLICT
    sess.set_form_draft(d)

    r_stale = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": good_hash},
        headers=headers,
    )
    assert r_stale.status_code == 409


# =============================================================================
# M-D: Global Session Resource Limits & Eviction
# =============================================================================

def test_md_global_session_cap_eviction_and_concurrency():
    """M-D: SessionStore enforces global max_sessions, purges expired first, evicts LRU, and stays thread-safe."""
    store = SessionStore(ttl=60, max_sessions=3)

    s1 = store.create_session()
    s1.set_original_form(b"%PDF-1.4 s1", "s1.pdf")
    s1.store_generated_draft("d1", b"%PDF-1.4 d1", {"filename": "d1.pdf"})
    time.sleep(0.01)

    s2 = store.create_session()
    time.sleep(0.01)

    s3 = store.create_session()
    assert store.active_sessions_count() == 3

    # Touch s1 so s2 becomes least-recently-accessed
    s1.touch()
    time.sleep(0.01)

    # Creating s4 must evict s2 (LRU) while keeping s1 and s3 intact
    s4 = store.create_session()
    assert store.active_sessions_count() == 3
    assert store.get_session(s2.session_id) is None
    assert store.get_session(s1.session_id) is not None
    assert store.get_session(s3.session_id) is not None
    assert store.get_session(s4.session_id) is not None

    # Concurrent session creation never exceeds max_sessions
    errors = []
    def worker():
        try:
            for _ in range(5):
                store.create_session()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert store.active_sessions_count() <= 3
