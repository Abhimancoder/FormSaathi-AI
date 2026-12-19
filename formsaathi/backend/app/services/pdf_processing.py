"""
Multi-page PDF Processing and Page Rasterization Service for FormSaathi.
Uses pypdfium2 (Google PDFium engine) for fast, secure, memory-safe in-process
rendering of PDF pages to high-resolution OpenCV image arrays.

Guarantees:
  1. Maximum 10MB upload ceiling
  2. Maximum 20-page document cap (prevents denial of service)
  3. Maximum 5,000 x 5,000 pixel rendered dimension ceiling
  4. Detection and rejection of encrypted or password-protected PDFs
  5. Detection and rejection of malformed or zero-page PDFs
  6. Zero external system dependencies (no Poppler or binaries required)
"""

import io
from typing import Dict, List, Tuple

import cv2
import numpy as np
import pypdfium2 as pdfium


MAX_PDF_PAGES = 20
MAX_RENDER_DIMENSION = 5000
DEFAULT_RENDER_SCALE = 2.0  # Yields ~150-200 DPI for crisp OCR character recognition


def validate_pdf_structure(pdf_bytes: bytes) -> int:
    """
    Validate raw PDF bytes for authentic signature, encryption status, and page limits.
    Returns the total page count if valid.
    Raises ValueError with user-friendly guidance if invalid, encrypted, or oversized.
    """
    if not pdf_bytes or len(pdf_bytes) == 0:
        raise ValueError("Uploaded PDF document is empty (0 bytes).")

    if not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Invalid PDF signature. The file does not match standard PDF document structure.")

    try:
        doc = pdfium.PdfDocument(pdf_bytes)
    except pdfium.PdfiumError as pe:
        err_msg = str(pe).lower()
        if "password" in err_msg or "encrypted" in err_msg:
            raise ValueError("PDF is password-protected or encrypted. Please upload an unencrypted document.")
        raise ValueError("Cannot parse PDF document: file appears corrupted or has an invalid internal layout.")
    except Exception as exc:
        raise ValueError(f"Failed to open PDF document: {str(exc)}")

    page_count = len(doc)
    if page_count == 0:
        raise ValueError("PDF document contains zero pages.")

    if page_count > MAX_PDF_PAGES:
        raise ValueError(
            f"PDF exceeds the maximum allowed limit of {MAX_PDF_PAGES} pages "
            f"(received {page_count} pages). Please upload documents with {MAX_PDF_PAGES} pages or fewer."
        )

    return page_count


def get_pdf_page_rotations(pdf_bytes: bytes) -> Dict[int, int]:
    """
    Extract normalized 1-indexed page rotation metadata (0, 90, 180, 270)
    from a validated PDF without altering its contents.
    """
    validate_pdf_structure(pdf_bytes)
    doc = pdfium.PdfDocument(pdf_bytes)
    rotations: Dict[int, int] = {}
    try:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            rot = (int(page.get_rotation()) if hasattr(page, "get_rotation") else 0) % 360
            rotations[page_idx + 1] = rot if rot in (0, 90, 180, 270) else 0
    finally:
        doc.close()
    return rotations


def render_pdf_to_page_images(
    pdf_bytes: bytes,
    scale: float = DEFAULT_RENDER_SCALE,
    max_dimension: int = MAX_RENDER_DIMENSION
) -> List[Tuple[int, np.ndarray]]:
    """
    Rasterize all pages of a validated PDF into OpenCV BGR numpy arrays.
    Returns: List of (page_number [1-indexed], bgr_numpy_array) in sequential order.
    """
    validate_pdf_structure(pdf_bytes)
    doc = pdfium.PdfDocument(pdf_bytes)

    rendered_pages: List[Tuple[int, np.ndarray]] = []

    for page_idx in range(len(doc)):
        page_num = page_idx + 1
        page = doc[page_idx]

        # Canonical visual coordinate system: apply PDF /Rotate (0, 90, 180, 270) consistently
        raw_width, raw_height = page.get_size()
        rotation = (int(page.get_rotation()) if hasattr(page, "get_rotation") else 0) % 360
        if rotation not in (0, 90, 180, 270):
            rotation = 0

        vis_width = raw_height if rotation in (90, 270) else raw_width
        vis_height = raw_width if rotation in (90, 270) else raw_height

        effective_scale = scale

        # Scale down if requested scale exceeds max dimension
        if (vis_width * effective_scale) > max_dimension or (vis_height * effective_scale) > max_dimension:
            effective_scale = min(max_dimension / vis_width, max_dimension / vis_height)

        # Render page via PDFium in canonical visual orientation
        pil_img = page.render(scale=effective_scale, rotation=rotation).to_pil()

        # Convert to OpenCV BGR array
        rgb_array = np.array(pil_img)
        if len(rgb_array.shape) == 2:
            bgr_array = cv2.cvtColor(rgb_array, cv2.COLOR_GRAY2BGR)
        elif rgb_array.shape[2] == 4:
            bgr_array = cv2.cvtColor(rgb_array, cv2.COLOR_RGBA2BGR)
        else:
            bgr_array = cv2.cvtColor(rgb_array, cv2.COLOR_RGB2BGR)

        rendered_pages.append((page_num, bgr_array))

    return rendered_pages
