"""
FormSaathi AI — Milestone 4.5.2 Test Suite
========================================
Regression tests for L-1 (OCR Page Rotation), L-2 (Safe Env Var Validation),
and L-3 (Atomic Session Snapshot).
"""

import io
import logging
import os
import subprocess
import sys
import threading

import pytest
from reportlab.lib.pagesizes import A4, LETTER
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
from app.services.ocr_service import process_document_ocr
from app.services.profile_service import (
    DEFAULT_MAX_ACTIVE_SESSIONS,
    SessionStore,
    parse_max_active_sessions,
    session_store,
)


@pytest.fixture(autouse=True)
def clean_sessions():
    """Ensure session store is clean before and after each test."""
    with session_store._lock:
        session_store._sessions.clear()
    yield
    with session_store._lock:
        session_store._sessions.clear()


def _make_rotated_pdf(rotations: list[int]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=LETTER)
    for idx, rot in enumerate(rotations):
        c.setPageSize(LETTER)
        c.setPageRotation(rot)
        c.setFont("Helvetica", 12)
        c.drawString(60, 700, f"Full Name*: Applicant Page {idx + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


# =============================================================================
# L-1: OCR Page Rotation Metadata
# =============================================================================

def test_l1_ocr_page_rotation_0_90_180_270():
    """L-1: process_document_ocr populates exact PDF page rotation (0, 90, 180, 270) separately from skew."""
    pdf_bytes = _make_rotated_pdf([0, 90, 180, 270])
    ocr_res = process_document_ocr(pdf_bytes, "rot_all.pdf")

    assert ocr_res.total_pages == 4
    assert [p.rotation for p in ocr_res.pages] == [0, 90, 180, 270]
    for p in ocr_res.pages:
        assert isinstance(p.skew_angle_deg, float)


def test_l1_e2e_rotated_pdf_analyze_and_draft_metadata():
    """L-1: /api/forms/analyze propagates rotation=90 into DetectedFormStructure and SessionData."""
    client = TestClient(app)
    pdf_bytes = _make_rotated_pdf([90])

    r_an = client.post("/api/forms/analyze", files={"file": ("rot90.pdf", pdf_bytes, "application/pdf")})
    assert r_an.status_code == 200
    data = r_an.json()
    sid = data["session_id"]

    assert data["form"]["page_ocr_meta"]["1"]["rotation"] == 90
    sess = session_store.get_session(sid)
    assert sess.get_page_ocr_meta()[1]["rotation"] == 90

    rev_hash = client.get("/api/forms/draft", headers={"X-Session-ID": sid}).json()["draft_revision_hash"]
    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": rev_hash},
        headers={"X-Session-ID": sid},
    )
    assert r_gen.status_code == 200
    meta = r_gen.json()["metadata"]
    assert meta["page_dimensions"][0]["rotation"] == 90
    assert meta["page_dimensions"][0]["width_pt"] == 792.0
    assert meta["page_dimensions"][0]["height_pt"] == 612.0


# =============================================================================
# L-2: Safe Environment Variable Validation
# =============================================================================

def test_l2_env_var_parsing_and_warnings(monkeypatch, caplog):
    """L-2: parse_max_active_sessions handles absent, valid, empty, non-int, zero, and negative safely."""
    monkeypatch.delenv("FORMSAATHI_MAX_ACTIVE_SESSIONS", raising=False)
    assert parse_max_active_sessions() == DEFAULT_MAX_ACTIVE_SESSIONS

    monkeypatch.setenv("FORMSAATHI_MAX_ACTIVE_SESSIONS", "200")
    assert parse_max_active_sessions() == 200

    with caplog.at_level(logging.WARNING):
        for bad_val in ("abc", "", "   ", "0", "-5"):
            monkeypatch.setenv("FORMSAATHI_MAX_ACTIVE_SESSIONS", bad_val)
            assert parse_max_active_sessions() == DEFAULT_MAX_ACTIVE_SESSIONS

    assert len(caplog.records) >= 5


def test_l2_module_import_with_invalid_env_does_not_crash():
    """L-2: Importing app.services.profile_service with FORMSAATHI_MAX_ACTIVE_SESSIONS=abc succeeds."""
    env = dict(os.environ)
    env["FORMSAATHI_MAX_ACTIVE_SESSIONS"] = "abc"
    env["PYTHONPATH"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    proc = subprocess.run(
        [sys.executable, "-c", "from app.services.profile_service import MAX_ACTIVE_SESSIONS; print(MAX_ACTIVE_SESSIONS)"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == "100"


# =============================================================================
# L-3: Atomic Session Snapshot & Concurrency Safety
# =============================================================================

def test_l3_atomic_snapshot_includes_detected_form_and_bbox_backfill():
    """L-3: snapshot_for_pdf_generation captures detected_form atomically for bbox backfill."""
    client = TestClient(app)
    orig_pdf = _make_rotated_pdf([0])

    sess = session_store.create_session()
    sess.set_original_form(orig_pdf, "atomic.pdf")

    bbox = OCRBoundingBox(polygon=[[80, 120], [200, 120], [200, 144], [80, 144]], x=80, y=120, width=120, height=24)
    det_fld = DetectedFormField(
        field_id="f1",
        label_raw="Full Name*:",
        label_clean="Full Name",
        field_type=FormFieldType.TEXT,
        section_type="personal",
        section_title="Personal",
        page_number=1,
        bbox=bbox,
    )
    det_form = DetectedFormStructure(
        form_id="frm_atomic",
        filename="atomic.pdf",
        total_pages=1,
        sections=[DetectedFormSection(section_id="s1", section_type="personal", title_en="Personal", title_hi="व्यक्तिगत", fields=[det_fld])],
        flat_fields=[det_fld],
    )
    sess.detected_form = det_form.model_dump()

    # Draft field intentionally has bbox=None -> relies on detected_form from atomic snapshot
    sess.set_form_draft(FormDraftState(
        draft_id="d_atomic",
        form_id="frm_atomic",
        filename="atomic.pdf",
        fields=[
            FormDraftField(
                field_id="f1",
                label="Full Name",
                final_value="Kavita Rao",
                is_locked=True,
                status=DraftFieldStatus.LOCKED,
                page_number=1,
                bbox=None,
            )
        ],
    ))

    draft_s, orig_b, orig_n, ocr_m, rev_h, det_dict, prof_s = sess.snapshot_for_pdf_generation()
    assert det_dict is not None
    assert det_dict["form_id"] == "frm_atomic"
    assert prof_s is not None

    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": rev_h},
        headers={"X-Session-ID": sess.session_id},
    )
    assert r_gen.status_code == 200
    meta = r_gen.json()["metadata"]
    assert meta["mode"] == "original_overlay"
    assert meta["placed_fields_count"] == 1


def test_l3_concurrent_snapshot_and_mutation_no_deadlock():
    """L-3: Concurrent mutations, resets, and snapshot_for_pdf_generation never deadlock or corrupt."""
    sess = session_store.create_session()
    orig_pdf = _make_rotated_pdf([0])
    sess.set_original_form(orig_pdf, "conc.pdf")
    sess.set_form_draft(FormDraftState(
        draft_id="d_c",
        form_id="f_c",
        filename="conc.pdf",
        fields=[
            FormDraftField(
                field_id="f1", label="Name", final_value="Init", is_locked=True, status=DraftFieldStatus.LOCKED
            )
        ],
    ))

    errors = []

    def mutator():
        try:
            for i in range(25):
                d = sess.get_form_draft()
                if d and d.fields:
                    d.fields[0].final_value = f"Val_{i}"
                    sess.set_form_draft(d)
                if i == 12:
                    sess.reset()
                    sess.set_original_form(orig_pdf, "conc2.pdf")
        except Exception as exc:
            errors.append(exc)

    def reader():
        try:
            for _ in range(25):
                sess.snapshot_for_pdf_generation()
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=mutator)
    t2 = threading.Thread(target=reader)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not t1.is_alive() and not t2.is_alive()
    assert not errors
