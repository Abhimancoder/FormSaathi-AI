"""
FormSaathi AI — Phase 4 Master End-to-End Verification Suite (Milestone 4.6)
============================================================================
Exercises the complete Phase 4 applicant workflow end-to-end via FastAPI TestClient
using synthetic fixtures only:
  1. Supporting document upload & OCR (/api/upload)
  2. Form template upload, OCR & structure detection (/api/forms/analyze)
  3. Profile-to-form mapping & draft inspection (/api/forms/draft)
  4. Multilingual guidance (en, hi, hinglish) & step confirmation (/api/forms/guidance/*)
  5. Inline field editing & conflict resolution (/api/forms/draft/update-field)
  6. Missing information audit & document checklist (/api/forms/missing-information, /document-checklist)
  7. Atomic Draft PDF generation & download (/api/forms/draft/generate, /download/{draft_id})
  8. Security invariants: Aadhaar masking, session isolation, locked-field protection,
     stale-hash rejection (409), XML escaping, corrupted-document fallback, and UI hooks.
"""

import io
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from starlette.testclient import TestClient

from app.main import app
from app.models import DraftFieldStatus, FormDraftField, FormDraftState
from app.services.draft_pdf_generator import MANDATORY_WATERMARK_TEXT
from app.services.profile_service import session_store


@pytest.fixture(autouse=True)
def clean_sessions():
    """Ensure session store is clean before and after each test."""
    with session_store._lock:
        session_store._sessions.clear()
    yield
    with session_store._lock:
        session_store._sessions.clear()


def _make_synthetic_form_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica", 12)
    y = 760
    for line in lines:
        c.drawString(50, y, line)
        y -= 36
    c.showPage()
    c.save()
    return buf.getvalue()


def _make_synthetic_supporting_doc_png() -> bytes:
    img = Image.new("RGB", (900, 360), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((30, 40), "Name: Rahul Sharma", fill=(0, 0, 0))
    draw.text((30, 100), "DOB: 15/08/2002", fill=(0, 0, 0))
    draw.text((30, 160), "Aadhaar: 9876 5432 1098", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    doc = pdfium.PdfDocument(pdf_bytes)
    parts = []
    try:
        for i in range(len(doc)):
            tp = doc[i].get_textpage()
            parts.append(tp.get_text_bounded())
            tp.close()
    finally:
        doc.close()
    return "\n".join(parts)


# =============================================================================
# 1. Master End-to-End Phase 4 Applicant Workflow
# =============================================================================

def test_e2e_complete_phase4_applicant_workflow():
    """Full chained lifecycle: Upload Doc -> Analyze Form -> Guidance -> Conflict -> Checklist -> Draft PDF."""
    client = TestClient(app)

    # Step 1: Upload supporting identity/profile document (/api/upload)
    doc_png = _make_synthetic_supporting_doc_png()
    r_up = client.post("/api/upload", files={"file": ("aadhaar_sample.png", doc_png, "image/png")})
    assert r_up.status_code == 200
    sid = r_up.json()["session_id"]
    headers = {"X-Session-ID": sid}

    # Ensure synthetic profile has verified/unverified mix + Aadhaar
    sess = session_store.get_session(sid)
    sess.profile.personal.full_name = "Rahul Sharma"
    sess.profile.identity.aadhaar_number = "987654321098"
    sess.verified_fields.add("personal.full_name")

    # Step 2: Upload blank/partial application form template (/api/forms/analyze)
    form_pdf = _make_synthetic_form_pdf([
        "Full Name*: ______________________",
        "Aadhaar Number*: _________________",
        "Board Name*: _____________________",
    ])
    r_an = client.post(
        "/api/forms/analyze",
        files={"file": ("scholarship_form.pdf", form_pdf, "application/pdf")},
        headers=headers,
    )
    assert r_an.status_code == 200
    an_data = r_an.json()
    assert an_data["success"] is True
    assert "987654321098" not in str(an_data["draft"])

    # Step 3: Multilingual guidance (en, hi, hinglish)
    for lang in ("en", "hi", "hinglish"):
        r_g = client.get(f"/api/forms/guidance/step/current?lang={lang}", headers=headers)
        assert r_g.status_code == 200
        g_data = r_g.json()
        assert g_data["step"]["language"] == lang
        assert "987654321098" not in str(g_data)

    # Step 4: Inspect draft & confirm/edit an unlocked field via /api/forms/guidance/confirm-step
    r_draft = client.get("/api/forms/draft", headers=headers)
    assert r_draft.status_code == 200
    draft_fields = r_draft.json()["draft"]["fields"]
    assert len(draft_fields) >= 1

    unlocked_fields = [f for f in draft_fields if not f.get("is_locked")]
    target_edit_fid = unlocked_fields[0]["field_id"] if unlocked_fields else draft_fields[0]["field_id"]
    r_conf = client.post(
        "/api/forms/guidance/confirm-step",
        json={"field_id": target_edit_fid, "action": "edit", "value": "CBSE", "language": "en"},
        headers=headers,
    )
    assert r_conf.status_code == 200

    # Step 5: Inline update via /api/forms/draft/update-field (inject conflict & resolve)
    if len(unlocked_fields) >= 2:
        conflict_fid = unlocked_fields[1]["field_id"]
    elif len(draft_fields) >= 2:
        conflict_fid = draft_fields[-1]["field_id"]
    else:
        conflict_fid = None

    if conflict_fid:
        d_obj = sess.get_form_draft()
        for f in d_obj.fields:
            if f.field_id == conflict_fid:
                f.has_conflict = True
                f.is_locked = False
                f.status = DraftFieldStatus.CONFLICT
                f.existing_value = "CBSE"
                f.suggested_value = "ICSE"
                break
        sess.set_form_draft(d_obj)

        r_res = client.post(
            "/api/forms/draft/update-field",
            json={"field_id": conflict_fid, "action": "accept_existing"},
            headers=headers,
        )
        assert r_res.status_code == 200
        assert r_res.json()["field"]["final_value"] == "CBSE"

    # Step 6: Missing information & Document checklist
    r_miss = client.get("/api/forms/missing-information?lang=en", headers=headers)
    assert r_miss.status_code == 200
    assert "987654321098" not in str(r_miss.json())

    r_chk = client.get("/api/forms/document-checklist?lang=en", headers=headers)
    assert r_chk.status_code == 200
    assert len(r_chk.json()["checklist"]["items"]) >= 1

    # Step 7: Capture fresh draft_revision_hash -> Generate & Download watermarked Draft PDF
    fresh_hash = client.get("/api/forms/draft", headers=headers).json()["draft_revision_hash"]
    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": fresh_hash, "language": "en"},
        headers=headers,
    )
    assert r_gen.status_code == 200
    meta = r_gen.json()["metadata"]
    draft_id = meta["draft_id"]

    r_dl = client.get(f"/api/forms/draft/download/{draft_id}", headers=headers)
    assert r_dl.status_code == 200
    assert r_dl.headers["content-type"] == "application/pdf"
    assert "no-store" in r_dl.headers["cache-control"]
    assert r_dl.headers["x-content-type-options"] == "nosniff"

    pdf_text = _extract_pdf_text(r_dl.content)
    assert MANDATORY_WATERMARK_TEXT in pdf_text
    assert "987654321098" not in pdf_text


# =============================================================================
# 2. Cross-Milestone Security, Isolation, Locking, Stale Hash & Fallbacks
# =============================================================================

def test_e2e_locked_field_and_stale_hash_rejection():
    """Locked fields resist silent overwrite; editing a field invalidates prior draft_revision_hash (409)."""
    client = TestClient(app)
    form_pdf = _make_synthetic_form_pdf(["Full Name*: _____", "City: _____"])

    r_an = client.post("/api/forms/analyze", files={"file": ("lock.pdf", form_pdf, "application/pdf")})
    sid = r_an.json()["session_id"]
    headers = {"X-Session-ID": sid}

    sess = session_store.get_session(sid)
    d = sess.get_form_draft()
    d.fields[0].final_value = "Verified Name"
    d.fields[0].is_locked = True
    d.fields[0].status = DraftFieldStatus.LOCKED
    sess.set_form_draft(d)

    old_hash = client.get("/api/forms/draft", headers=headers).json()["draft_revision_hash"]

    # Attempt silent overwrite on locked field -> rejected (400)
    r_lock_block = client.post(
        "/api/forms/draft/update-field",
        json={"field_id": d.fields[0].field_id, "action": "update", "value": "Tampered"},
        headers=headers,
    )
    assert r_lock_block.status_code == 400

    # Modify unlocked second field -> old_hash becomes stale -> generate returns 409
    if len(d.fields) > 1:
        r_upd = client.post(
            "/api/forms/draft/update-field",
            json={"field_id": d.fields[1].field_id, "action": "update", "value": "Pune"},
            headers=headers,
        )
        assert r_upd.status_code == 200

        r_stale = client.post(
            "/api/forms/draft/generate",
            json={"applicant_confirmed": True, "expected_draft_hash": old_hash},
            headers=headers,
        )
        assert r_stale.status_code == 409


def test_e2e_session_isolation_across_all_phase4_endpoints():
    """Session B cannot view Session A's draft, checklist, original preview, or generated PDF."""
    client = TestClient(app)
    form_pdf = _make_synthetic_form_pdf(["Full Name*: _____"])

    r_a = client.post("/api/forms/analyze", files={"file": ("a.pdf", form_pdf, "application/pdf")})
    sid_a = r_a.json()["session_id"]
    h_a = {"X-Session-ID": sid_a}

    sess_b = session_store.create_session()
    h_b = {"X-Session-ID": sess_b.session_id}

    rev_a = client.get("/api/forms/draft", headers=h_a).json()["draft_revision_hash"]
    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": rev_a},
        headers=h_a,
    )
    draft_id_a = r_gen.json()["metadata"]["draft_id"]

    assert client.get(f"/api/forms/draft/download/{draft_id_a}", headers=h_b).status_code == 404
    assert client.get("/api/forms/draft/original-preview", headers=h_b).status_code == 404
    assert client.get("/api/forms/missing-information", headers=h_b).status_code == 400
    assert client.get("/api/forms/document-checklist", headers=h_b).status_code == 400


def test_e2e_corrupted_document_fallback_and_xml_escaping():
    """Corrupted original PDF + XML special characters safely produce STRUCTURED_FALLBACK PDF."""
    client = TestClient(app)
    sess = session_store.create_session()
    sess.set_original_form(b"%PDF-1.4 CORRUPTED_DATA", "bad & <form>.pdf")
    sess.set_form_draft(FormDraftState(
        draft_id="d_fb",
        form_id="f_fb",
        filename="bad & <form>.pdf",
        fields=[
            FormDraftField(
                field_id="f1",
                label="Org <Name> & Co",
                final_value="R&D <Dept> & Testing",
                is_locked=True,
                status=DraftFieldStatus.LOCKED,
            )
        ],
    ))
    headers = {"X-Session-ID": sess.session_id}
    rev_hash = client.get("/api/forms/draft", headers=headers).json()["draft_revision_hash"]

    r_gen = client.post(
        "/api/forms/draft/generate",
        json={"applicant_confirmed": True, "expected_draft_hash": rev_hash},
        headers=headers,
    )
    assert r_gen.status_code == 200
    meta = r_gen.json()["metadata"]
    assert meta["mode"] == "structured_fallback"
    assert meta["is_aligned_with_original"] is False

    r_dl = client.get(f"/api/forms/draft/download/{meta['draft_id']}", headers=headers)
    assert r_dl.status_code == 200
    txt = _extract_pdf_text(r_dl.content)
    assert "R&D <Dept> & Testing" in txt
    assert MANDATORY_WATERMARK_TEXT in txt


def test_e2e_frontend_serves_complete_phase4_assistant_ui():
    """Verify GET / and /app/app.js serve all Phase 4 UI sections and API integration hooks."""
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    for marker in ("form-assistant-panel", "readiness-hub", "draft-pdf-review", "/app/styles.css", "/app/app.js"):
        assert marker in r.text

    r_js = client.get("/app/app.js")
    assert r_js.status_code == 200
    for hook in (
        "/api/forms/analyze",
        "/api/forms/guidance/step/current",
        "/api/forms/guidance/confirm-step",
        "/api/forms/draft/update-field",
        "/api/forms/draft/generate",
    ):
        assert hook in r_js.text
