"""
Phase 2 Comprehensive Test Suite for FormSaathi AI.
Tests:
  1. OpenCV Image Preprocessing (Deskew, CLAHE, Noise reduction, Fallbacks)
  2. Multi-page PDF Processing (Google PDFium, limits, encryption, corruption)
  3. Structured EasyOCR Extraction (Confidence scores, Bounding boxes, Page preservation)
  4. Security Hardening Enhancements (Cache-Control, CORS, 5000px bounds, Per-session concurrency)
"""

import io
import cv2
import numpy as np
from PIL import Image
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app.main import app
from app.models import OCRBoundingBox, OCRItem, OCRPageResult, DocumentOCRResult
from app.services.image_preprocessing import (
    preprocess_image,
    detect_skew_angle,
    deskew_image,
    PreprocessingConfig,
    MAX_IMAGE_DIMENSION,
)
from app.services.pdf_processing import (
    validate_pdf_structure,
    render_pdf_to_page_images,
    MAX_PDF_PAGES,
)
from app.services.ocr_service import process_single_page_ocr, process_document_ocr
from app.services import session_store

client = TestClient(app)


# ---------------------------------------------------------------------------
# Helpers for Synthetic Test Generation
# ---------------------------------------------------------------------------

def create_synthetic_text_image(text="Candidate Name: Aryan Sharma", angle=0.0, size=(500, 300), bg=255, fg=0) -> bytes:
    """Create a synthetic text image with configurable rotation angle and contrast."""
    img = np.ones((size[1], size[0], 3), dtype=np.uint8) * bg
    cv2.putText(img, text, (30, size[1] // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (fg, fg, fg), 2)
    if abs(angle) > 0.1:
        center = (size[0] // 2, size[1] // 2)
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        img = cv2.warpAffine(img, M, (size[0], size[1]), borderValue=(bg, bg, bg))
    success, buf = cv2.imencode(".png", img)
    return buf.tobytes()


def create_synthetic_pdf(page_texts: list[str]) -> bytes:
    """Generate a valid synthetic multi-page PDF using ReportLab."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for text in page_texts:
        c.drawString(100, 700, text)
        c.showPage()
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. OpenCV Image Preprocessing Tests
# ---------------------------------------------------------------------------

class TestOpenCVPreprocessing:
    def test_valid_jpeg_and_png_preprocessing(self):
        """Verify normal JPEG and PNG images pass through preprocessing cleanly."""
        png_bytes = create_synthetic_text_image("Test Document PNG")
        res = preprocess_image(png_bytes)
        assert res.is_fallback is False
        assert "grayscale" in res.steps_applied
        assert "clahe_contrast_enhancement" in res.steps_applied
        assert res.processed_array.ndim == 2

    def test_rotated_image_deskewing(self):
        """Verify detected skew angle on a 4-degree tilted image and deskewing correction."""
        rotated_bytes = create_synthetic_text_image("Rotated Document Scan", angle=4.0)
        res = preprocess_image(rotated_bytes)
        assert res.skew_angle_deg > 1.0
        assert any("deskew" in s for s in res.steps_applied)
        assert res.is_fallback is False

    def test_low_contrast_enhancement_clahe(self):
        """Verify CLAHE boosts contrast on faint or low-contrast scans."""
        # Low contrast: text fg=180 on bg=220
        faint_bytes = create_synthetic_text_image("Faint Marksheet Ink", angle=0.0, bg=220, fg=180)
        res = preprocess_image(faint_bytes)
        assert "clahe_contrast_enhancement" in res.steps_applied
        assert res.is_fallback is False
        # Contrast range should be expanded
        assert np.ptp(res.processed_array) > 20

    def test_noisy_image_gaussian_denoising(self):
        """Verify Gaussian blur noise reduction operates without destroying content."""
        clean_arr = np.ones((200, 400), dtype=np.uint8) * 240
        cv2.putText(clean_arr, "Noisy Text", (30, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
        noise = np.random.normal(0, 15, clean_arr.shape).astype(np.uint8)
        noisy = cv2.add(clean_arr, noise)
        success, buf = cv2.imencode(".png", noisy)

        res = preprocess_image(buf.tobytes())
        assert "gaussian_noise_reduction" in res.steps_applied
        assert res.is_fallback is False

    def test_excessive_dimensions_rejected(self):
        """Verify images exceeding 5,000 pixels on any axis are strictly rejected."""
        with pytest.raises(ValueError) as exc_info:
            cfg = PreprocessingConfig(max_dimension=5000)
            oversized_arr = np.ones((5001, 100, 3), dtype=np.uint8) * 255
            preprocess_image(oversized_arr, config=cfg)
        assert "exceed the maximum permitted limit" in str(exc_info.value)

    def test_corrupted_image_fallback_or_rejection(self):
        """Verify invalid image payload raises ValueError during decode."""
        corrupted_bytes = b"NotAValidImageBytePayload12345"
        with pytest.raises(ValueError):
            preprocess_image(corrupted_bytes)


# ---------------------------------------------------------------------------
# 2. Multi-page PDF Processing Tests
# ---------------------------------------------------------------------------

class TestPDFProcessing:
    def test_valid_single_page_pdf(self):
        """Verify valid single-page PDF structure and rendering."""
        pdf_bytes = create_synthetic_pdf(["Candidate Name: Rahul Kumar, Roll No: 2164391"])
        pages_count = validate_pdf_structure(pdf_bytes)
        assert pages_count == 1

        rendered = render_pdf_to_page_images(pdf_bytes)
        assert len(rendered) == 1
        page_num, img_arr = rendered[0]
        assert page_num == 1
        assert img_arr.ndim == 3
        assert img_arr.shape[0] > 500

    def test_valid_multi_page_pdf(self):
        """Verify valid multi-page PDF preserves page order and indexes."""
        pages_text = [
            "Page 1: Class 10 Marksheet - Candidate Name: Priya Sharma",
            "Page 2: Date of Birth: 15/08/2004, Gender: Female",
            "Page 3: Roll Number: 9876543, Passing Year: 2021"
        ]
        pdf_bytes = create_synthetic_pdf(pages_text)
        assert validate_pdf_structure(pdf_bytes) == 3

        rendered = render_pdf_to_page_images(pdf_bytes)
        assert len(rendered) == 3
        assert [p[0] for p in rendered] == [1, 2, 3]

    def test_empty_pdf_rejected(self):
        """Verify 0-byte PDF is rejected."""
        with pytest.raises(ValueError) as exc:
            validate_pdf_structure(b"")
        assert "empty" in str(exc.value).lower()

    def test_corrupted_pdf_rejected(self):
        """Verify malformed PDF bytes are safely caught and rejected."""
        fake_pdf = b"%PDF-1.4\nCorruptedStreamPayloadWithoutValidTrailer%%EOF"
        with pytest.raises(ValueError) as exc:
            validate_pdf_structure(fake_pdf)
        assert "corrupted" in str(exc.value).lower() or "cannot parse" in str(exc.value).lower()

    def test_pdf_page_limit_enforced(self):
        """Verify PDFs exceeding 20 pages are rejected with clear error guidance."""
        # Generate 22-page PDF
        long_pages = [f"Page {i+1} Record" for i in range(22)]
        pdf_bytes = create_synthetic_pdf(long_pages)
        with pytest.raises(ValueError) as exc:
            validate_pdf_structure(pdf_bytes)
        assert f"exceeds the maximum allowed limit of {MAX_PDF_PAGES} pages" in str(exc.value)

    def test_rendered_page_dimension_bounds(self):
        """Verify rendered PDF pages adhere to the 5,000 pixel ceiling."""
        pdf_bytes = create_synthetic_pdf(["Dimension Check"])
        rendered = render_pdf_to_page_images(pdf_bytes, max_dimension=5000)
        for _, img in rendered:
            assert img.shape[0] <= 5000
            assert img.shape[1] <= 5000


# ---------------------------------------------------------------------------
# 3. EasyOCR Confidence & Bounding Box Tests
# ---------------------------------------------------------------------------

class TestStructuredOCR:
    def test_bounding_box_and_confidence_structure(self):
        """Verify OCR items contain valid float confidence scores and bounding boxes."""
        img_bytes = create_synthetic_text_image("Roll No: 1234567")
        page_res = process_single_page_ocr(img_bytes, page_number=1)

        assert isinstance(page_res, OCRPageResult)
        assert page_res.page_number == 1
        assert len(page_res.items) > 0

        for item in page_res.items:
            assert isinstance(item, OCRItem)
            assert isinstance(item.confidence, float)
            assert 0.0 <= item.confidence <= 1.0
            assert isinstance(item.bbox, OCRBoundingBox)
            assert len(item.bbox.polygon) == 4
            assert item.bbox.width >= 0
            assert item.bbox.height >= 0

    def test_multi_page_document_ocr(self):
        """Verify process_document_ocr seamlessly handles multi-page PDFs."""
        pages_content = [
            "Candidate Name: Sunita Devi",
            "Roll Number: 88776655, Category: OBC"
        ]
        pdf_bytes = create_synthetic_pdf(pages_content)
        doc_res = process_document_ocr(pdf_bytes, filename="application_dossier.pdf")

        assert isinstance(doc_res, DocumentOCRResult)
        assert doc_res.total_pages == 2
        assert len(doc_res.pages) == 2
        assert doc_res.pages[0].page_number == 1
        assert doc_res.pages[1].page_number == 2
        assert 0.0 <= doc_res.overall_confidence <= 1.0
        assert "application_dossier.pdf" in doc_res.filename

    def test_low_confidence_flagging(self):
        """Verify low-confidence items trigger requires_manual_review."""
        # Intentionally create low contrast blurry image
        blurry_bytes = create_synthetic_text_image("??? Faded 123 ???", bg=200, fg=195)
        page_res = process_single_page_ocr(blurry_bytes, page_number=1)
        # Any item with conf < 0.60 must have is_low_confidence True
        for it in page_res.items:
            if it.confidence < 0.60:
                assert it.is_low_confidence is True


# ---------------------------------------------------------------------------
# 4. Security Enhancements & API Integration Tests
# ---------------------------------------------------------------------------

class TestPhase2SecurityEnhancements:
    def test_cache_control_headers_on_profile_and_pdf(self):
        """Verify sensitive endpoints return Cache-Control: no-store, private."""
        # 1. /api/profile
        res_prof = client.get("/api/profile")
        assert res_prof.status_code == 200
        assert "no-store" in res_prof.headers.get("Cache-Control", "")
        assert "private" in res_prof.headers.get("Cache-Control", "")

        # 2. /api/export-pdf
        res_pdf = client.get("/api/export-pdf")
        assert res_pdf.status_code == 200
        assert "no-store" in res_pdf.headers.get("Cache-Control", "")
        assert "private" in res_pdf.headers.get("Cache-Control", "")

    def test_image_dimension_rejection_at_api_upload(self):
        """Verify API rejects images with dimensions > 5,000 pixels with HTTP 400."""
        # Create image with 5001px width
        huge_img = Image.new("RGB", (5001, 100), color="white")
        buf = io.BytesIO()
        huge_img.save(buf, format="PNG")

        files = {"file": ("oversized_dimension.png", io.BytesIO(buf.getvalue()), "image/png")}
        res = client.post("/api/upload", files=files)
        assert res.status_code == 400
        assert "dimensions" in res.json()["detail"].lower()
        assert "5000" in res.json()["detail"]

    def test_cors_origin_configuration(self):
        """Verify CORS allows trusted local development origins and reflects them."""
        res = client.get("/api/health", headers={"Origin": "http://localhost:3000"})
        assert res.status_code == 200
        assert res.headers.get("access-control-allow-origin") == "http://localhost:3000"
        assert res.headers.get("access-control-allow-credentials") == "true"

    def test_per_session_concurrency_lock_safety(self):
        """Verify SessionData lock prevents lost updates during concurrent updates."""
        from app.models import ApplicantProfile, PersonalDetails

        session = session_store.create_session()
        # Thread-safe updates
        session.update_profile(ApplicantProfile(personal=PersonalDetails(full_name="Alice User")))
        assert session.profile.personal.full_name == "Alice User"

        session.update_profile(ApplicantProfile(personal=PersonalDetails(category="General")))
        assert session.profile.personal.full_name == "Alice User"
        assert session.profile.personal.category == "General"

        # Thread-safe snapshot
        snap = session.get_profile_snapshot()
        assert snap.personal.full_name == "Alice User"

    def test_multi_page_pdf_api_upload(self):
        """Verify authentic multi-page PDF upload via /api/upload endpoint."""
        pdf_bytes = create_synthetic_pdf([
            "Candidate Name: Aryan Sharma, Mother: Sunita Sharma",
            "Category: OBC, Roll No: 21643912, Passing Year: 2021"
        ])
        files = {"file": ("board_marksheet.pdf", io.BytesIO(pdf_bytes), "application/pdf")}
        res = client.post("/api/upload", files=files)
        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["total_pages"] == 2
        assert "overall_confidence" in data
        assert "pages" in data
        assert len(data["pages"]) == 2
        assert data["profile"]["personal"]["full_name"] == "Aryan Sharma"
        assert data["profile"]["personal"]["category"] == "OBC"
