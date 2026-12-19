"""
FormSaathi AI — Milestone 4.5 Test Suite
========================================
Comprehensive synthetic tests for Original Form-Preserving Draft PDF Generation:
1. Digitally generated PDF overlay preservation
2. Scanned PDF (image-only) overlay preservation
3. Multi-page PDF & page numbering
4. Rotated / non-standard page dimensions preservation
5. Partially completed form
6. Missing mandatory fields (never fabricated)
7. Conflicting applicant values (never silently resolved)
8. Unconfirmed AI suggestions (excluded until confirmed)
9. Verified-field protection
10. UIDAI Aadhaar masking in PDF & metadata
11. Session isolation across concurrent clients
12. Unauthorized cross-session draft download blocked (404)
13. Invalid or corrupted original PDF -> structured fallback
14. Incorrect / out-of-bounds field coordinates -> structured fallback
15. PDF generation failure handling & zero PII/path leakage
16. Mandatory watermark visibility in generated PDF
17. Original page size and orientation preservation
18. Structured-draft fallback notice when alignment is unreliable
19. Explicit applicant_confirmed=True gate & private no-store cache headers
"""

import io
from unittest.mock import patch

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4, LETTER, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from starlette.testclient import TestClient

from app.main import app
from app.models import (
    ApplicantProfile,
    DetectedFormField,
    DetectedFormSection,
    DetectedFormStructure,
    DraftFieldStatus,
    DraftPDFMode,
    FieldProvenance,
    FormDraftField,
    FormDraftState,
    FormFieldType,
    OCRBoundingBox,
)
from app.services.draft_pdf_generator import (
    MANDATORY_WATERMARK_TEXT,
    DraftPDFGeneratorService,
)
from app.services.profile_service import session_store


@pytest.fixture(autouse=True)
def clean_sessions():
    """Ensure session store is clean before and after each test."""
    with session_store._lock:
        session_store._sessions.clear()
    yield
    with session_store._lock:
        session_store._sessions.clear()


def _make_digital_pdf(pages_spec: list[tuple[tuple[float, float], int, list[str]]]) -> bytes:
    """Create a synthetic digital PDF with given (pagesize, rotation, lines) per page."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=pages_spec[0][0])
    for (w, h), rot, lines in pages_spec:
        c.setPageSize((w, h))
        if rot:
            c.setPageRotation(rot)
        c.setFont("Helvetica", 11)
        y = h - 72
        for line in lines:
            c.drawString(50, y, line)
            y -= 36
        c.showPage()
    c.save()
    return buf.getvalue()


def _make_scanned_pdf(width_pt: float = 595.0, height_pt: float = 842.0) -> bytes:
    """Create a synthetic scanned PDF (raster image embedded inside PDF, zero text objects)."""
    img = Image.new("RGB", (int(width_pt * 2), int(height_pt * 2)), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, int(width_pt * 2) - 40, int(height_pt * 2) - 40], outline=(0, 0, 0), width=3)
    draw.text((80, 100), "SCANNED APPLICATION FORM", fill=(0, 0, 0))
    draw.text((80, 180), "Full Name: ______________________", fill=(0, 0, 0))

    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    img_buf.seek(0)

    pdf_buf = io.BytesIO()
    c = canvas.Canvas(pdf_buf, pagesize=(width_pt, height_pt))
    c.drawImage(ImageReader(img_buf), 0, 0, width=width_pt, height=height_pt)
    c.showPage()
    c.save()
    return pdf_buf.getvalue()


def _extract_pdf_text_and_dims(pdf_bytes: bytes) -> tuple[list[str], list[tuple[float, float]]]:
    """Extract per-page text and (width_pt, height_pt) using pypdfium2."""
    doc = pdfium.PdfDocument(pdf_bytes)
    texts: list[str] = []
    dims: list[tuple[float, float]] = []
    try:
        for i in range(len(doc)):
            page = doc[i]
            w, h = page.get_size()
            dims.append((round(float(w), 1), round(float(h), 1)))
            tp = page.get_textpage()
            texts.append(tp.get_text_bounded())
            tp.close()
    finally:
        doc.close()
    return texts, dims


def _build_draft_with_bboxes(
    fields: list[FormDraftField],
    filename: str = "synthetic_form.pdf",
) -> FormDraftState:
    return FormDraftState(
        draft_id="draft_m45_01",
        form_id="form_m45_01",
        filename=filename,
        total_fields=len(fields),
        fields=fields,
    )


def _sample_bbox(x: int = 100, y: int = 140, w: int = 160, h: int = 28) -> OCRBoundingBox:
    return OCRBoundingBox(
        polygon=[[x, y], [x + w, y], [x + w, y + h], [x, y + h]],
        x=x,
        y=y,
        width=w,
        height=h,
    )


# =============================================================================
# 1-4. PDF Types: Digital, Scanned, Multi-page, Rotated & Page Size Preservation
# =============================================================================

def test_digital_pdf_overlay_and_watermark():
    """1 & 16: Digitally generated PDF preserves layout and embeds visible watermark."""
    orig_pdf = _make_digital_pdf([(A4, 0, ["Full Name*:", "Date of Birth*:"])])
    fld1 = FormDraftField(
        field_id="f1",
        label="Full Name",
        is_required=True,
        requirement_source="explicit_asterisk",
        final_value="Priya Verma",
        status=DraftFieldStatus.LOCKED,
        is_locked=True,
        page_number=1,
        bbox=_sample_bbox(100, 140, 140, 24),
    )
    draft = _build_draft_with_bboxes([fld1])

    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="digital.pdf",
        applicant_confirmed=True,
    )

    assert meta.mode == DraftPDFMode.ORIGINAL_OVERLAY
    assert meta.is_aligned_with_original is True
    assert meta.placed_fields_count == 1

    texts, dims = _extract_pdf_text_and_dims(pdf_bytes)
    assert len(dims) == 1
    assert dims[0] == (round(A4[0], 1), round(A4[1], 1))
    assert "Priya Verma" in texts[0]
    assert MANDATORY_WATERMARK_TEXT in texts[0]


def test_scanned_pdf_overlay_preservation():
    """2: Scanned image-only PDF preserves background and places confirmed value."""
    orig_pdf = _make_scanned_pdf(595.0, 842.0)
    fld1 = FormDraftField(
        field_id="f1",
        label="Full Name",
        final_value="Rohan Das",
        status=DraftFieldStatus.LOCKED,
        is_locked=True,
        page_number=1,
        bbox=_sample_bbox(80, 180, 150, 26),
    )
    draft = _build_draft_with_bboxes([fld1], filename="scanned_form.pdf")

    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="scanned_form.pdf",
        applicant_confirmed=True,
    )

    assert meta.mode == DraftPDFMode.ORIGINAL_OVERLAY
    assert meta.page_dimensions[0]["source_kind"] == "scanned_pdf"
    texts, _ = _extract_pdf_text_and_dims(pdf_bytes)
    assert "Rohan Das" in texts[0]
    assert MANDATORY_WATERMARK_TEXT in texts[0]


def test_multipage_pdf_and_page_numbering():
    """3: Multi-page PDF preserves all pages, places values per page, and adds Page X of Y."""
    orig_pdf = _make_digital_pdf([
        (A4, 0, ["Page 1 - Full Name:"]),
        (A4, 0, ["Page 2 - Board Name:"]),
    ])
    f1 = FormDraftField(
        field_id="f1",
        label="Full Name",
        final_value="Neha Gupta",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=1,
        bbox=_sample_bbox(100, 140, 160, 24),
    )
    f2 = FormDraftField(
        field_id="f2",
        label="Board Name",
        final_value="CBSE",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=2,
        bbox=_sample_bbox(100, 140, 160, 24),
    )
    draft = _build_draft_with_bboxes([f1, f2], filename="multipage.pdf")

    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="multipage.pdf",
        applicant_confirmed=True,
    )

    assert meta.total_pages == 2
    assert meta.placed_fields_count == 2
    texts, _ = _extract_pdf_text_and_dims(pdf_bytes)
    assert len(texts) == 2
    assert "Neha Gupta" in texts[0]
    assert "Page 1 of 2" in texts[0]
    assert "CBSE" in texts[1]
    assert "Page 2 of 2" in texts[1]


def test_rotated_and_custom_page_size_preservation():
    """4 & 17: Rotated / landscape & US Letter page dimensions are preserved accurately."""
    orig_pdf = _make_digital_pdf([
        (landscape(A4), 0, ["Landscape Page Field:"]),
        (LETTER, 90, ["Rotated Letter Page Field:"]),
    ])
    f1 = FormDraftField(
        field_id="f1",
        label="Landscape Field",
        final_value="Landscape OK",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=1,
        bbox=_sample_bbox(100, 140, 140, 24),
    )
    f2 = FormDraftField(
        field_id="f2",
        label="Rotated Field",
        final_value="Rotated OK",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=2,
        bbox=_sample_bbox(100, 140, 140, 24),
    )
    draft = _build_draft_with_bboxes([f1, f2], filename="rotated_multi.pdf")

    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="rotated_multi.pdf",
        applicant_confirmed=True,
    )

    assert meta.mode == DraftPDFMode.ORIGINAL_OVERLAY
    texts, dims = _extract_pdf_text_and_dims(pdf_bytes)
    # Page 1: Landscape A4 (841.9 x 595.3)
    assert dims[0][0] > dims[0][1]
    assert "Landscape OK" in texts[0]
    # Page 2: Rotated 90° Letter -> visually landscape (792.0 x 612.0) without double rotation
    assert meta.page_dimensions[1]["rotation"] == 90
    assert dims[1][0] > dims[1][1]
    assert dims[1] == (round(LETTER[1], 1), round(LETTER[0], 1))
    assert "Rotated OK" in texts[1]


# =============================================================================
# 5-10. Field Protection, Conflicts, Missing, Unconfirmed & Aadhaar Masking
# =============================================================================

def test_partially_completed_missing_conflicts_unconfirmed_and_aadhaar_masking():
    """5, 6, 7, 8, 9, 10: Strict field inclusion rules and Aadhaar masking."""
    orig_pdf = _make_digital_pdf([(A4, 0, ["Form Fields"])])

    f_verified = FormDraftField(
        field_id="f_ver",
        label="Full Name",
        final_value="Aarav Mehta",
        status=DraftFieldStatus.LOCKED,
        is_locked=True,
        page_number=1,
        bbox=_sample_bbox(100, 120, 120, 22),
    )
    f_aadhaar = FormDraftField(
        field_id="f_aad",
        label="Aadhaar Number",
        final_value="987654321098",
        status=DraftFieldStatus.LOCKED,
        is_locked=True,
        provenance=FieldProvenance(source_type="document", profile_key="identity.aadhaar_number", is_profile_verified=True),
        page_number=1,
        bbox=_sample_bbox(100, 160, 120, 22),
    )
    f_conflict = FormDraftField(
        field_id="f_conf",
        label="Father Name",
        existing_value="S. Mehta",
        suggested_value="Suresh Mehta",
        final_value="S. Mehta",
        has_conflict=True,
        status=DraftFieldStatus.CONFLICT,
        page_number=1,
        bbox=_sample_bbox(100, 200, 120, 22),
    )
    f_unconfirmed = FormDraftField(
        field_id="f_unc",
        label="Category",
        suggested_value="OBC",
        final_value="OBC",
        is_locked=False,
        provenance=FieldProvenance(source_type="chat", profile_key="personal.category", is_profile_verified=False),
        page_number=1,
        bbox=_sample_bbox(100, 240, 120, 22),
    )
    f_missing_mand = FormDraftField(
        field_id="f_miss",
        label="Email Address*",
        is_required=True,
        requirement_source="explicit_asterisk",
        final_value=None,
        status=DraftFieldStatus.UNMAPPED,
        page_number=1,
        bbox=_sample_bbox(100, 280, 120, 22),
    )

    draft = _build_draft_with_bboxes([f_verified, f_aadhaar, f_conflict, f_unconfirmed, f_missing_mand])
    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="partial.pdf",
        applicant_confirmed=True,
    )

    assert meta.placed_fields_count == 2
    assert meta.excluded_conflicts_count == 1
    assert meta.excluded_unconfirmed_count == 1
    assert meta.missing_mandatory_count == 1

    texts, _ = _extract_pdf_text_and_dims(pdf_bytes)
    full_text = "\n".join(texts)
    assert "Aarav Mehta" in full_text
    # Raw Aadhaar NEVER appears; masked Aadhaar DOES appear
    assert "987654321098" not in full_text
    assert "XXXX-XXXX-1098" in full_text
    # Conflict and unconfirmed values NEVER appear
    assert "S. Mehta" not in full_text
    assert "Suresh Mehta" not in full_text
    assert "OBC" not in full_text


# =============================================================================
# 13, 14, 18. Corrupted PDF, Invalid Coordinates & Structured Fallback
# =============================================================================

def test_corrupted_original_pdf_triggers_structured_fallback():
    """13 & 18: Corrupted original PDF safely falls back to Structured Draft PDF with notice."""
    f1 = FormDraftField(
        field_id="f1",
        label="Full Name",
        final_value="Kiran Rao",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=1,
        bbox=_sample_bbox(100, 120, 120, 22),
    )
    draft = _build_draft_with_bboxes([f1], filename="corrupted.pdf")

    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=b"%PDF-1.4 CORRUPTED_GARBAGE_BYTES_XYZ",
        original_filename="corrupted.pdf",
        applicant_confirmed=True,
    )

    assert meta.mode == DraftPDFMode.STRUCTURED_FALLBACK
    assert meta.is_aligned_with_original is False
    assert "NOT aligned with the original form layout" in meta.alignment_note
    texts, _ = _extract_pdf_text_and_dims(pdf_bytes)
    assert "NOT aligned with the original form layout" in texts[0]
    assert "Kiran Rao" in texts[0]
    assert MANDATORY_WATERMARK_TEXT in texts[0]


def test_incorrect_coordinates_triggers_structured_fallback():
    """14 & 18: Out-of-bounds / zero-size coordinates fail reliability gate and trigger fallback."""
    orig_pdf = _make_digital_pdf([(A4, 0, ["Test"])])
    f1 = FormDraftField(
        field_id="f1",
        label="Full Name",
        final_value="Ananya Roy",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=1,
        bbox=OCRBoundingBox(polygon=[[0, 0]], x=99999, y=99999, width=100, height=20),
    )
    draft = _build_draft_with_bboxes([f1])

    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="bad_coords.pdf",
        applicant_confirmed=True,
    )

    assert meta.mode == DraftPDFMode.STRUCTURED_FALLBACK
    assert meta.is_aligned_with_original is False
    texts, _ = _extract_pdf_text_and_dims(pdf_bytes)
    assert "Ananya Roy" in texts[0]
    assert "NOT aligned with the original form layout" in texts[0]


# =============================================================================
# 11, 12, 15, 19. REST Endpoints, Session Isolation, Security & Failure Handling
# =============================================================================

def test_api_generate_requires_applicant_confirmation_and_streams_isolated_pdf():
    """11, 12, 19: Confirm gate, session isolation, cross-session download blocked, cache headers."""
    client = TestClient(app)
    orig_pdf = _make_digital_pdf([(A4, 0, ["Full Name*:"])])

    sess_a = session_store.create_session()
    sess_a.set_original_form(orig_pdf, "form_a.pdf")
    sess_a.set_form_draft(_build_draft_with_bboxes([
        FormDraftField(
            field_id="f1",
            label="Full Name",
            final_value="Alice Sen",
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
            page_number=1,
            bbox=_sample_bbox(100, 140, 120, 22),
        )
    ]))

    sess_b = session_store.create_session()

    rev_hash = sess_a.compute_draft_revision_hash()

    # 1. Missing applicant_confirmed=True -> HTTP 400
    r_unconf = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": False, "expected_draft_hash": rev_hash},
        headers={"X-Session-ID": sess_a.session_id},
    )
    assert r_unconf.status_code == 400

    # 2. Valid generation by Session A -> HTTP 200
    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": rev_hash},
        headers={"X-Session-ID": sess_a.session_id},
    )
    assert r_gen.status_code == 200
    meta = r_gen.json()["metadata"]
    draft_id = meta["draft_id"]
    # Session token must never leak into reference_code or download_url
    assert sess_a.session_id not in meta["reference_code"]
    assert sess_a.session_id not in meta["download_url"]

    # 3. Session A downloads own PDF -> HTTP 200 + private no-store headers
    r_dl_a = client.get(f"/api/forms/draft/download/{draft_id}", headers={"X-Session-ID": sess_a.session_id})
    assert r_dl_a.status_code == 200
    assert r_dl_a.headers["content-type"] == "application/pdf"
    assert "no-store" in r_dl_a.headers["cache-control"]
    assert "private" in r_dl_a.headers["cache-control"]
    assert r_dl_a.headers["x-content-type-options"] == "nosniff"
    assert r_dl_a.content.startswith(b"%PDF")

    # 4. Session B attempts unauthorized cross-session download -> HTTP 404
    r_dl_b = client.get(f"/api/forms/draft/download/{draft_id}", headers={"X-Session-ID": sess_b.session_id})
    assert r_dl_b.status_code == 404


def test_pdf_generation_failure_handles_errors_cleanly_without_pii_or_paths():
    """15: Internal PDF failure returns clean HTTP 500 without leaking PII or filesystem paths."""
    client = TestClient(app)
    sess = session_store.create_session()
    sess.set_form_draft(_build_draft_with_bboxes([
        FormDraftField(
            field_id="f_aad",
            label="Aadhaar",
            final_value="987654321098",
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
        )
    ]))

    rev_hash = sess.compute_draft_revision_hash()
    with patch.object(DraftPDFGeneratorService, "generate_draft_pdf", side_effect=RuntimeError("C:\\secret\\path\\987654321098")):
        res = client.post(
            "/api/forms/draft/generate",
            json={"applicant_confirmed": True, "expected_draft_hash": rev_hash},
            headers={"X-Session-ID": sess.session_id},
        )
    assert res.status_code == 500
    detail = res.json()["detail"]
    assert "987654321098" not in detail
    assert "C:\\secret\\path" not in detail
    assert "Draft PDF generation failed cleanly" in detail


# =============================================================================
# 20+. Advanced PDF Remediation Regression Tests (H-1, H-2, H-3, M-1, M-2, M-3)
# =============================================================================

def test_h1_devanagari_and_mixed_unicode_in_both_modes():
    """H-1: Devanagari and mixed English/Hindi strings survive PDF rendering & extraction in both modes."""
    samples = [
        "प्रिया वर्मा",
        "आवेदन पत्र",
        "जन्म तिथि",
        "मिश्रित English और हिंदी",
        "यह एक बहुत लंबा हिंदी आवेदन विवरण है जो दोनों मोड में सही दिखना चाहिए",
    ]
    fields = [
        FormDraftField(
            field_id=f"f_hi_{idx}",
            label=f"फ़ील्ड {idx}",
            final_value=val,
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
            page_number=1,
            bbox=_sample_bbox(60, 100 + idx * 60, 120, 24),
        )
        for idx, val in enumerate(samples)
    ]
    draft = _build_draft_with_bboxes(fields, filename="hindi_form.pdf")

    # 1. Mode A: Original Overlay
    orig_pdf = _make_digital_pdf([(A4, 0, ["Hindi Form"])])
    pdf_a, meta_a = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft, original_bytes=orig_pdf, original_filename="hindi_form.pdf", applicant_confirmed=True
    )
    assert meta_a.mode == DraftPDFMode.ORIGINAL_OVERLAY
    texts_a, _ = _extract_pdf_text_and_dims(pdf_a)
    for expected in ("प्रिया वर्मा", "आवेदन पत्र", "जन्म तिथि", "English", "हिंदी"):
        assert expected in texts_a[0]

    # 2. Mode B: Structured Fallback
    pdf_b, meta_b = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft, original_bytes=None, original_filename="hindi_form.pdf", applicant_confirmed=True
    )
    assert meta_b.mode == DraftPDFMode.STRUCTURED_FALLBACK
    texts_b, _ = _extract_pdf_text_and_dims(pdf_b)
    full_b = "\n".join(texts_b)
    for expected in ("प्रिया वर्मा", "आवेदन पत्र", "जन्म तिथि", "English", "हिंदी"):
        assert expected in full_b


def test_h2_xml_special_characters_and_long_text_in_fallback():
    """H-2: Ampersands, angle brackets, quotes, mixed Hindi+XML, and long text never crash Paragraph()."""
    fields = [
        FormDraftField(
            field_id="f_amp",
            label="Org <Name> & Co.",
            final_value="A & B < C > D \"Quoted\" 'Single'",
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
        ),
        FormDraftField(
            field_id="f_mix",
            label="मिश्रित <Tag> & नाम",
            final_value="प्रिया & वर्मा <2026> " + ("लंबा विवरण " * 15),
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
        ),
    ]
    draft = _build_draft_with_bboxes(fields, filename="app <v1> & final.pdf")
    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft, original_bytes=None, applicant_confirmed=True
    )
    assert meta.mode == DraftPDFMode.STRUCTURED_FALLBACK
    texts, _ = _extract_pdf_text_and_dims(pdf_bytes)
    full_text = "\n".join(texts)
    assert "A & B < C > D" in full_text
    assert "प्रिया & वर्मा" in full_text


def test_h3_all_rotations_0_90_180_270_visual_dimensions():
    """H-3: Multi-page PDF with 0°, 90°, 180°, 270° rotations preserves visual orientation without double-rotation."""
    orig_pdf = _make_digital_pdf([
        (LETTER, 0, ["Page 0 deg"]),
        (LETTER, 90, ["Page 90 deg"]),
        (LETTER, 180, ["Page 180 deg"]),
        (LETTER, 270, ["Page 270 deg"]),
    ])
    fields = [
        FormDraftField(
            field_id=f"f_r{rot_idx}",
            label=f"Field {rot_idx}",
            final_value=f"Val_{rot_idx}",
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
            page_number=rot_idx + 1,
            bbox=_sample_bbox(100, 120, 120, 24),
        )
        for rot_idx in range(4)
    ]
    draft = _build_draft_with_bboxes(fields, filename="all_rotations.pdf")
    pdf_bytes, meta = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft, original_bytes=orig_pdf, original_filename="all_rotations.pdf", applicant_confirmed=True
    )
    assert meta.mode == DraftPDFMode.ORIGINAL_OVERLAY
    assert meta.total_pages == 4
    texts, dims = _extract_pdf_text_and_dims(pdf_bytes)

    # 0° and 180° -> Portrait (612, 792); 90° and 270° -> Visual Landscape (792, 612)
    assert dims[0] == (612.0, 792.0)
    assert dims[1] == (792.0, 612.0)
    assert dims[2] == (612.0, 792.0)
    assert dims[3] == (792.0, 612.0)
    for idx in range(4):
        assert f"Val_{idx}" in texts[idx]


def test_m1_draft_storage_cap_and_expired_session_cleanup():
    """M-1: SessionData caps stored drafts at MAX_DRAFTS_PER_SESSION and expired sessions are purged."""
    import time
    from app.services.profile_service import MAX_DRAFTS_PER_SESSION

    sess = session_store.create_session()
    for i in range(MAX_DRAFTS_PER_SESSION + 3):
        sess.store_generated_draft(f"draft_{i}", b"%PDF-1.4 fake", {"filename": f"d{i}.pdf"})
        time.sleep(0.002)

    assert len(sess.generated_drafts) == MAX_DRAFTS_PER_SESSION
    # Oldest drafts (0, 1, 2) evicted; latest retained
    assert sess.get_generated_draft("draft_0") is None
    assert sess.get_generated_draft(f"draft_{MAX_DRAFTS_PER_SESSION + 2}") is not None

    # Expired session cleanup
    sess_exp = session_store.create_session()
    sess_exp.store_generated_draft("draft_exp", b"%PDF-1.4 exp", {"filename": "exp.pdf"})
    sess_exp.last_accessed_at = time.time() - 99999
    purged = session_store.cleanup_expired_sessions()
    assert purged >= 1
    assert session_store.get_session(sess_exp.session_id) is None


def test_m2_deskew_compensation_and_multicolumn_overlap():
    """M-2: Moderate deskew compensates cleanly; extreme skew triggers fallback; multi-column avoids overlap."""
    orig_pdf = _make_digital_pdf([(A4, 0, ["Col1:     Col2:"])])

    # Multi-column: f_left at x=60..160, f_right at x=240..340 on same horizontal band (y=140)
    f_left = FormDraftField(
        field_id="f_left",
        label="Col1",
        final_value="LeftValue",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=1,
        bbox=_sample_bbox(60, 140, 100, 24),
    )
    f_right = FormDraftField(
        field_id="f_right",
        label="Col2",
        final_value="RightValue",
        is_locked=True,
        status=DraftFieldStatus.LOCKED,
        page_number=1,
        bbox=_sample_bbox(240, 140, 100, 24),
    )
    draft = _build_draft_with_bboxes([f_left, f_right])

    # Moderate skew (2.5 deg) -> succeeds with overlay
    pdf_ok, meta_ok = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="multicol.pdf",
        applicant_confirmed=True,
        page_ocr_meta={1: {"skew_angle_deg": 2.5}},
    )
    assert meta_ok.mode == DraftPDFMode.ORIGINAL_OVERLAY
    # Left placement must not cross into Col2's label x-coordinate (240 / 2.0 = 120 pt)
    left_p = next(p for p in meta_ok.placements if p.field_id == "f_left")
    assert left_p.x_pt is not None and left_p.x_pt < 120.0

    # Extreme skew (18.0 deg) -> structured fallback
    _, meta_skew = DraftPDFGeneratorService.generate_draft_pdf(
        draft=draft,
        original_bytes=orig_pdf,
        original_filename="skewed.pdf",
        applicant_confirmed=True,
        page_ocr_meta={1: {"skew_angle_deg": 18.0}},
    )
    assert meta_skew.mode == DraftPDFMode.STRUCTURED_FALLBACK


def test_m3_stale_confirmation_invalidated_on_field_or_form_change():
    """M-3: Modifying a field or replacing the original form invalidates expected_draft_hash (HTTP 409)."""
    client = TestClient(app)
    orig_pdf = _make_digital_pdf([(A4, 0, ["Full Name:"])])

    sess = session_store.create_session()
    sess.set_original_form(orig_pdf, "v1.pdf")
    draft = _build_draft_with_bboxes([
        FormDraftField(
            field_id="f1",
            label="Full Name",
            final_value="Initial Name",
            is_locked=True,
            status=DraftFieldStatus.LOCKED,
            page_number=1,
            bbox=_sample_bbox(100, 140, 120, 22),
        )
    ])
    sess.set_form_draft(draft)
    headers = {"X-Session-ID": sess.session_id}

    # 1. Capture hash at review time
    r_draft = client.get("/api/forms/draft", headers=headers)
    assert r_draft.status_code == 200
    reviewed_hash = r_draft.json()["draft_revision_hash"]
    assert reviewed_hash is not None

    # 2. Modify a field value -> old hash must be rejected with 409 Conflict
    updated_draft = sess.get_form_draft()
    updated_draft.fields[0].final_value = "Modified Name"
    sess.set_form_draft(updated_draft)

    r_stale = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": reviewed_hash},
        headers=headers,
    )
    assert r_stale.status_code == 409
    assert "changed after review" in r_stale.json()["detail"]

    # 3. Re-review captures new hash -> succeeds; then replace original form -> rejected (409)
    new_hash = client.get("/api/forms/draft", headers=headers).json()["draft_revision_hash"]
    assert new_hash != reviewed_hash
    sess.set_original_form(_make_digital_pdf([(A4, 0, ["Replaced Form"])]), "v2.pdf")

    r_stale_form = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": new_hash},
        headers=headers,
    )
    assert r_stale_form.status_code == 409

    # 4. Fresh hash after all changes -> succeeds (200)
    fresh_hash = client.get("/api/forms/draft", headers=headers).json()["draft_revision_hash"]
    r_ok = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": fresh_hash},
        headers=headers,
    )
    assert r_ok.status_code == 200
