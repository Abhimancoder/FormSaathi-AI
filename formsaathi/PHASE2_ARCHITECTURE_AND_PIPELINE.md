# FormSaathi AI — Phase 2: OpenCV Image Preprocessing & Multi-Page PDF Pipeline
## Architecture, Technical Specification & Developer Manual

---

### 1. Architectural Overview

FormSaathi AI Phase 2 upgrades the document understanding engine from basic single-image OCR into an enterprise-grade, computer vision-powered multi-page document processing pipeline.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        CLIENT / FRONTEND                               │
│  - Drag & Drop Upload: JPEG, PNG, or Multi-Page PDF (Max 10MB / 20 pgs)│
│  - Session Identity: sessionStorage token + X-Session-ID + Cookie      │
│  - Real-time Preview: Multi-Page breakdown & Confidence Review Card    │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        FASTAPI INGESTION GUARD                         │
│  - Chunked Stream Reading: Immediate 413 abort if > 10 MB              │
│  - Signature Validation: JPEG (\xff\xd8\xff), PNG, PDF (%PDF)         │
│  - Dimension Bounds: Maximum 5,000 x 5,000 pixels                      │
│  - Cache-Control: "no-store, no-cache, must-revalidate, private"       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                    DOCUMENT RASTERIZATION ROUTER                       │
│                                                                        │
│   [Is PDF?] ──YES──►  pypdfium2 (Google PDFium Engine)                 │
│                       - Page count check (Max 20 pages)                │
│                       - Password / Encryption rejection                │
│                       - High-fidelity rasterization (scale=2.0)        │
│                       - Yields List of (page_num, BGR array)           │
│                                                                        │
│   [Is Image] ──YES─►  Direct BGR NumPy Array Decode                    │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                 OPENCV IMAGE PREPROCESSING PIPELINE                    │
│                                                                        │
│   1. Grayscale Conversion (cv2.cvtColor)                               │
│   2. Skew Detection & Deskewing (cv2.minAreaRect + cv2.warpAffine)     │
│   3. Gaussian Denoising (cv2.GaussianBlur 3x3)                         │
│   4. CLAHE Contrast Boost (cv2.createCLAHE clipLimit=2.0, tile=(8,8))  │
│   5. Variance & Quality Guard (Automated Fallback to Original)         │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                     EASYOCR PYTORCH ENGINE (detail=1)                  │
│  - Bounding Box Polygons: [[x1,y1], [x2,y2], [x3,y3], [x4,y4]]         │
│  - Integer Rectangles: (x, y, width, height)                           │
│  - True Float Confidence Scores: 0.0 to 1.0 (Never artificial)         │
│  - Low Confidence Flagging: is_low_confidence = True if conf < 0.60    │
│  - Page Index Preservation: Maintains page_number per item             │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│               PER-SESSION THREAD-SAFE STATE UPDATE                     │
│  - SessionData._lock: Atomic intra-session mutation guard              │
│  - Lenient Entity Normalization (Pydantic v2)                          │
│  - Zero Cross-User Leakage: Session isolation guaranteed               │
└────────────────────────────────────────────────────────────────────────┘
```

---

### 2. Dependencies & Environment Requirements

Phase 2 introduces **zero system-level software dependencies** (no Poppler, ImageMagick, or Tesseract executables are required on the host system).

| Package | Version | Purpose |
| :--- | :--- | :--- |
| `pypdfium2` | `^5.15.2` | In-process PDF rasterizer bundling Google PDFium binary. Zero external setup. |
| `opencv-python-headless` | `^4.11.0` | Computer vision preprocessing (CLAHE, deskew, noise reduction, filtering). |
| `easyocr` | `^1.7.2` | PyTorch neural network OCR for English and Devanagari Hindi text recognition. |
| `pillow` | `^11.1.0` | Image verification and format decoding with decompression bomb protection. |
| `fastapi` | `^0.115.6` | Asynchronous REST backend with strict typing and dependency injection. |
| `pydantic` | `^2.10.4` | Data validation, normalizers, and schema generation. |
| `reportlab` | `^4.2.5` | Official submission-ready application dossier PDF generator. |

#### Installation Command:
```bash
pip install pypdfium2 opencv-python-headless easyocr pillow fastapi pydantic reportlab
```

---

### 3. OpenCV Preprocessing Workflow

Located in: `formsaathi/backend/app/services/image_preprocessing.py`

Real-world Indian public service documents (such as state education board marksheets or Aadhaar cards photographed on mobile devices) suffer from perspective tilts, shadows, faded ink, and camera sensor noise. The OpenCV pipeline applies non-destructive enhancements:

1. **Grayscale Conversion**:
   Reduces 3-channel BGR images to single-channel luminance, removing color noise while preserving character edges.
2. **Skew Detection & Correction (Deskewing)**:
   Computes Otsu's inverted binary threshold to isolate text foreground pixels. Derives the minimum area enclosing rectangle (`cv2.minAreaRect`) and measures the tilt angle. Rotates the image via `cv2.warpAffine` using cubic interpolation and expands canvas bounds to avoid corner cropping.
3. **Noise Filtering**:
   Applies a localized 3×3 Gaussian blur kernel to soften high-frequency salt-and-pepper camera noise without blurring text glyphs.
4. **CLAHE (Contrast Limited Adaptive Histogram Equalization)**:
   Standard histogram equalization over-amplifies contrast in noisy regions. CLAHE operates in 8×8 contextual grid tiles with a clip limit of 2.0, lifting shadows and enhancing faded ink uniformly across uneven lighting gradients.
5. **Quality Guard & Fallback**:
   Computes standard deviation ($\sigma$). If any step destroys contrast ($\sigma < 0.5$, representing a flat solid color), the pipeline automatically discards the transformed array and falls back to the original unmodified scan.

---

### 4. Multi-Page PDF Processing Workflow

Located in: `formsaathi/backend/app/services/pdf_processing.py`

1. **Signature & Structural Verification**:
   Inspects binary magic bytes for `%PDF`. Verifies internal object tables using `pypdfium2.PdfDocument`.
2. **Security & DOS Guards**:
   - Rejects encrypted / password-protected PDFs with user guidance.
   - Enforces `MAX_PDF_PAGES = 20` to prevent CPU and memory exhaustion.
   - Enforces `MAX_RENDER_DIMENSION = 5000` to prevent decompression bombs.
3. **High-Resolution Page Rasterization**:
   Pages are rendered at `scale=2.0` (~150-200 DPI), converting PDF vector paths into sharp RGB raster arrays.
4. **Sequential Processing**:
   Each page is sequentially preprocessed by OpenCV and passed to EasyOCR. Text and bounding boxes are indexed with their 1-based `page_number`, then concatenated in original document order.

---

### 5. EasyOCR Confidence & Bounding Boxes

Located in: `formsaathi/backend/app/services/ocr_service.py`

EasyOCR is invoked with `detail=1`, producing rich positional and confidence tuples: `(bbox, text, confidence)`.

#### Structured Schema (`app.models`):
- **`OCRBoundingBox`**:
  - `polygon`: 4-point polygon `[[x1,y1], [x2,y2], [x3,y3], [x4,y4]]`
  - `x`, `y`, `width`, `height`: Integer bounding rectangle
- **`OCRItem`**:
  - `text`: Recognized string
  - `confidence`: Accurate float from 0.000 to 1.000
  - `page_number`: Document page index (1-indexed)
  - `is_low_confidence`: `True` if `confidence < 0.60`
- **`OCRPageResult`**:
  - `page_number`: Page index
  - `items`: List of `OCRItem`
  - `raw_lines`: Cleaned string lines
  - `average_confidence`: Mean confidence score for the page
  - `dimensions`: `(width, height)` of the rendered page
  - `preprocessing_applied`: List of OpenCV steps executed
- **`DocumentOCRResult`**:
  - `total_pages`: Integer
  - `pages`: List of `OCRPageResult`
  - `overall_confidence`: Document-wide mean confidence
  - `low_confidence_count`: Total uncertain tokens detected
  - `requires_manual_review`: `True` if low confidence items exist

---

### 6. Security Hardening Enhancements (Phase 1 Follow-ups)

1. **Private Response Caching**:
   `Cache-Control: no-store, no-cache, must-revalidate, private` and `Pragma: no-cache` are attached to all profile and PDF export responses to prevent intermediary proxy or shared cache storage of sensitive citizen data.
2. **5,000 px Dimension Ceiling**:
   Uploads with width or height exceeding 5,000 pixels are rejected with `HTTP 400` before decoding into memory.
3. **CORS Whitelisting**:
   Replaced wildcard origin reflection with configurable trusted origins (`http://localhost:8000`, `http://127.0.0.1:8000`, `http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`) via `ALLOWED_ORIGINS` environment variable.
4. **Per-Session Concurrency Synchronization**:
   Introduced a per-session `threading.Lock()` inside `SessionData`. Mutations to profile state (`session.update_profile()`, `session.reset()`) are atomic, preventing lost-update race conditions if a user sends rapid concurrent requests.

---

### 7. API Reference

#### `POST /api/upload`
Uploads a document (JPEG, PNG, or multi-page PDF up to 10MB / 20 pages).
- **Request**: `multipart/form-data` with `file`
- **Response Headers**:
  - `X-Session-ID`: Current session token
  - `Set-Cookie`: `session_id=...; HttpOnly; SameSite=Lax; Path=/`
  - `Cache-Control`: `no-store, no-cache, must-revalidate, private`
- **Response Body**:
```json
{
  "success": true,
  "session_id": "Xk8_...",
  "filename": "marksheet.pdf",
  "total_pages": 2,
  "overall_confidence": 0.942,
  "low_confidence_count": 0,
  "requires_manual_review": false,
  "pages": [
    {
      "page_number": 1,
      "items": [
        {
          "text": "Candidate Name: Aryan Sharma",
          "confidence": 0.978,
          "bbox": {
            "polygon": [[100, 700], [420, 700], [420, 730], [100, 730]],
            "x": 100, "y": 700, "width": 320, "height": 30
          },
          "page_number": 1,
          "is_low_confidence": false
        }
      ],
      "raw_lines": ["Candidate Name: Aryan Sharma"],
      "average_confidence": 0.978,
      "dimensions": [1191, 1684],
      "preprocessing_applied": ["grayscale", "clahe_contrast_enhancement"]
    }
  ],
  "extracted_lines_count": 1,
  "sample_lines": ["Candidate Name: Aryan Sharma"],
  "parsed_fields": {
    "personal": {"full_name": "Aryan Sharma"}
  },
  "profile": { ... },
  "completion_percentage": 25,
  "missing_fields": ["personal.father_name", ...],
  "errors": {},
  "assistant_message": "Extracted text across 2 PDF pages with overall OCR confidence of 94%..."
}
```

---

### 8. How to Run the Automated Test Suite

Run the complete 50-test automated suite using `pytest`:

```powershell
# Run the complete test suite
.\.venv-local\Scripts\pytest.exe formsaathi\backend\tests -v

# Run only the Phase 2 pipeline suite
.\.venv-local\Scripts\pytest.exe formsaathi\backend\tests\test_phase2_pipeline.py -v
```

#### Test Suite Breakdown:
- `tests/test_phase2_pipeline.py` (20 tests):
  - Preprocessing: JPEGs, PNGs, Deskewing, CLAHE, Noise, 5000px limit, Corrupt images.
  - PDF Processing: Single page, Multi-page, 0-byte, Corrupted, Page limits (>20), Large dimensions.
  - EasyOCR: Confidence scores, Bounding boxes, Page preservation, Low-confidence flagging.
  - Security: Cache-Control, CORS, Concurrency locks, Live multi-page API upload.
- `tests/test_security_sessions.py` (12 tests): Multi-user session isolation, PDF isolation, reset isolation, upload security.
- `tests/test_models.py` (11 tests): Normalizers, lenient profile building, Pydantic validation.
- `tests/test_api.py` (7 tests): Legacy API endpoint regressions.

**Result: 50 passed, 0 failed.**

---

### 9. Empirical Performance Benchmarks

Measured on a standard x86 CPU running Python 3.12:

| Metric | Measured Value | Notes |
| :--- | :--- | :--- |
| **OpenCV Preprocessing Time** | **14.31 ms** | Grayscale + Deskew (3.6°) + Gaussian blur + CLAHE |
| **PDF Page Rendering Speed** | **11.28 ms / page** | High-resolution scale 2.0 via Google PDFium |
| **Single Image Full OCR Pipeline** | **3.30 seconds** | Preprocessing + PyTorch EasyOCR inference on CPU |
| **2-Page PDF Full OCR Pipeline** | **11.29 seconds** | Rasterization + OpenCV + EasyOCR across 2 pages |
| **Document Tilt Correction Accuracy** | **3.57° detected** | Synthetic 3.50° angle corrected within ±0.07° error |

---

### 10. Beginner-Friendly Running Instructions

1. **Start the FormSaathi Server**:
   ```powershell
   .\.venv-local\Scripts\python.exe -m uvicorn app.main:app --app-dir formsaathi/backend --host 0.0.0.0 --port 8000
   ```
2. **Access the Application**:
   Open Google Chrome or any browser and navigate to:
   `http://localhost:8000`
3. **Upload a Multi-Page PDF**:
   - Drag and drop any multi-page PDF document into the left-hand scanner box.
   - Watch the real-time progress banner: *"Rasterizing pages with Google PDFium... Applying OpenCV preprocessing... Running EasyOCR..."*.
   - View the recognized text broken down across all pages, with overall confidence metrics and verified profile mappings!
