"""
OCR Service for FormSaathi.
Uses EasyOCR and OpenCV image preprocessing to extract structured text blocks,
bounding box polygons, and verified confidence scores across single images
and multi-page PDF documents.
"""

import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

from app.models import OCRBoundingBox, OCRItem, OCRPageResult, DocumentOCRResult
from app.services.image_preprocessing import preprocess_image, PreprocessingConfig
from app.services.pdf_processing import get_pdf_page_rotations, render_pdf_to_page_images

LOW_CONFIDENCE_THRESHOLD = 0.60

# Lazy initialization of EasyOCR reader to avoid slow server startup
_reader = None
_reader_lock = threading.Lock()


class OCRDisabledError(RuntimeError):
    """Raised when OCR is explicitly disabled in the current deployment profile (OCR_ENABLED=false)."""


def is_ocr_enabled() -> bool:
    """Return True unless OCR_ENABLED is explicitly disabled (e.g. free-tier 512MB cloud staging)."""
    raw = os.getenv("OCR_ENABLED")
    if raw is None:
        return True
    val = raw.strip().lower()
    if val in ("0", "false", "no", "off"):
        return False
    return True

def _get_ocr_dirs() -> tuple[str, str]:
    """Resolve local EasyOCR model storage paths."""
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    models_dir = os.path.join(base_dir, "easyocr_models", "model")
    network_dir = os.path.join(base_dir, "easyocr_models", "user_network")
    os.makedirs(models_dir, exist_ok=True)
    os.makedirs(network_dir, exist_ok=True)
    return models_dir, network_dir


def get_ocr_reader():
    """Get or lazily instantiate EasyOCR Reader instance thread-safely."""
    if not is_ocr_enabled():
        raise OCRDisabledError(
            "OCR processing is disabled in this deployment profile (OCR_ENABLED=false)."
        )
    global _reader
    if _reader is None:
        with _reader_lock:
            if _reader is None:
                import easyocr
                models_dir, network_dir = _get_ocr_dirs()
                # Fallback to standard reader if local models aren't available
                try:
                    _reader = easyocr.Reader(
                        ["hi", "en"],
                        model_storage_directory=models_dir,
                        user_network_directory=network_dir,
                        download_enabled=False,
                        gpu=False
                    )
                except Exception:
                    _reader = easyocr.Reader(["en"], gpu=False)
    return _reader


def process_single_page_ocr(
    image_input: Union[bytes, np.ndarray],
    page_number: int = 1,
    config: Optional[PreprocessingConfig] = None,
    page_rotation: int = 0,
) -> OCRPageResult:
    """
    Apply OpenCV preprocessing and detailed EasyOCR extraction on a single image/page.
    Preserves exact bounding box coordinates, float confidence scores, and low-confidence flags.
    """
    if not is_ocr_enabled():
        raise OCRDisabledError(
            "OCR processing is disabled in this deployment profile (OCR_ENABLED=false)."
        )
    reader = get_ocr_reader()

    # 1. OpenCV Preprocessing
    prep_res = preprocess_image(image_input, config)
    target_img = prep_res.processed_array

    # 2. EasyOCR with detail=1: returns [(bbox, text, confidence), ...]
    raw_results = reader.readtext(target_img, detail=1)

    # Fallback check: if preprocessed image yielded 0 items and fallback was not already used
    if len(raw_results) == 0 and not prep_res.is_fallback:
        if isinstance(image_input, bytes):
            raw_results = reader.readtext(image_input, detail=1)
        elif isinstance(image_input, np.ndarray):
            raw_results = reader.readtext(image_input, detail=1)

    items: List[OCRItem] = []
    for bbox, text, conf in raw_results:
        clean_text = str(text).strip()
        if not clean_text:
            continue

        # Convert polygon points to integer coordinates
        polygon: List[List[int]] = [[int(round(float(pt[0]))), int(round(float(pt[1])))] for pt in bbox]
        xs = [pt[0] for pt in polygon]
        ys = [pt[1] for pt in polygon]
        x_min = min(xs) if xs else 0
        y_min = min(ys) if ys else 0
        w = (max(xs) - x_min) if xs else 0
        h = (max(ys) - y_min) if ys else 0

        bbox_model = OCRBoundingBox(polygon=polygon, x=x_min, y=y_min, width=w, height=h)
        conf_float = round(float(conf), 3)
        is_low = conf_float < LOW_CONFIDENCE_THRESHOLD

        items.append(
            OCRItem(
                text=clean_text,
                confidence=conf_float,
                bbox=bbox_model,
                page_number=page_number,
                is_low_confidence=is_low
            )
        )

    raw_lines = [item.text for item in items]
    avg_conf = round(sum(it.confidence for it in items) / len(items), 3) if items else 0.0

    norm_rot = int(page_rotation) % 360
    if norm_rot not in (0, 90, 180, 270):
        norm_rot = 0

    return OCRPageResult(
        page_number=page_number,
        items=items,
        raw_lines=raw_lines,
        average_confidence=avg_conf,
        dimensions=prep_res.final_shape,
        original_dimensions=prep_res.original_shape,
        skew_angle_deg=round(float(prep_res.skew_angle_deg), 3),
        rotation=norm_rot,
        preprocessing_applied=prep_res.steps_applied
    )


def process_document_ocr(
    file_bytes: bytes,
    filename: str,
    config: Optional[PreprocessingConfig] = None
) -> DocumentOCRResult:
    """
    Process an uploaded document (JPEG, PNG, or multi-page PDF) through the complete
    OpenCV preprocessing and EasyOCR extraction pipeline.
    """
    if not is_ocr_enabled():
        raise OCRDisabledError(
            "OCR processing is disabled in this deployment profile (OCR_ENABLED=false)."
        )
    filename_lower = filename.lower()
    is_pdf = filename_lower.endswith(".pdf") or file_bytes.startswith(b"%PDF")

    pages: List[OCRPageResult] = []

    if is_pdf:
        # Multi-page PDF rasterization & per-page OCR preserving original PDF rotation metadata
        page_rotations = get_pdf_page_rotations(file_bytes)
        rendered_pages = render_pdf_to_page_images(file_bytes)
        for page_num, page_img in rendered_pages:
            page_res = process_single_page_ocr(
                page_img,
                page_number=page_num,
                config=config,
                page_rotation=page_rotations.get(page_num, 0),
            )
            pages.append(page_res)
    else:
        # Single image OCR
        page_res = process_single_page_ocr(file_bytes, page_number=1, config=config)
        pages.append(page_res)

    # Combine text and items across all pages in original order
    combined_lines: List[str] = []
    all_items: List[OCRItem] = []
    for p in pages:
        combined_lines.extend(p.raw_lines)
        all_items.extend(p.items)

    overall_conf = round(sum(it.confidence for it in all_items) / len(all_items), 3) if all_items else 0.0
    low_conf_count = sum(1 for it in all_items if it.is_low_confidence)
    requires_review = (overall_conf < 0.70) or (low_conf_count > 0)

    # Heuristic parsing of extracted lines into profile entities
    parsed_fields = parse_document_text(combined_lines)

    # Compose informative assistant feedback
    total_pages = len(pages)
    if is_pdf:
        msg_prefix = f"Extracted text across {total_pages} PDF pages with overall OCR confidence of {int(overall_conf * 100)}%."
    else:
        msg_prefix = f"Extracted document text with overall OCR confidence of {int(overall_conf * 100)}%."

    if requires_review:
        msg_status = f" Note: {low_conf_count} recognized text segment(s) have low confidence (< 60%). Please review the extracted fields."
    else:
        msg_status = " Document clarity is high. Extracted information is ready for verification."

    assistant_msg = msg_prefix + msg_status

    return DocumentOCRResult(
        success=True,
        filename=filename,
        total_pages=total_pages,
        pages=pages,
        combined_lines=combined_lines,
        overall_confidence=overall_conf,
        low_confidence_count=low_conf_count,
        requires_manual_review=requires_review,
        parsed_fields=parsed_fields,
        assistant_message=assistant_msg
    )


def extract_text_from_image(image_input: Union[bytes, str]) -> List[str]:
    """
    Extract lines of text from an image path or bytes.
    Maintained for backward compatibility with existing tests and modules.
    """
    if isinstance(image_input, bytes):
        page_res = process_single_page_ocr(image_input, page_number=1)
        return page_res.raw_lines

    # File path input
    reader = get_ocr_reader()
    raw_lines = reader.readtext(image_input, detail=0)
    return [line.strip() for line in raw_lines if line and line.strip()]


def parse_document_text(lines: List[str]) -> Dict[str, Any]:
    """
    Heuristically parse extracted OCR lines into candidate profile fields.
    Returns dictionary with personal, academic, identity, and address dicts.
    """
    full_text = " \n ".join(lines)
    
    personal: Dict[str, Any] = {}
    academic: Dict[str, Any] = {}
    identity: Dict[str, Any] = {}
    address: Dict[str, Any] = {}

    # 1. Identity Numbers
    # Aadhaar (12 digits, often formatted as 4-4-4)
    aadhaar_match = re.search(r"\b(\d{4}\s?\d{4}\s?\d{4})\b", full_text)
    if aadhaar_match:
        identity["aadhaar_number"] = re.sub(r"\s", "", aadhaar_match.group(1))

    # PAN Number (5 uppercase letters, 4 digits, 1 letter)
    pan_match = re.search(r"\b([A-Z]{5}\d{4}[A-Z])\b", full_text, re.IGNORECASE)
    if pan_match:
        identity["pan_number"] = pan_match.group(1).upper()

    # 2. Date of Birth
    # Patterns like DOB: 15/08/2003 or Date of Birth: 15 Aug 2003
    dob_match = re.search(
        r"(?:DOB|D\.O\.B|Birth|Date\s*of\s*Birth|जन्म)[^\d]*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})",
        full_text,
        re.IGNORECASE
    )
    if dob_match:
        personal["date_of_birth"] = dob_match.group(1)
    else:
        # Fallback date pattern
        date_candidates = re.findall(r"\b(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})\b", full_text)
        if date_candidates:
            # Pick first likely date of birth (usually year <= 2012)
            for d in date_candidates:
                m_yr = re.search(r"\d{4}", d)
                if m_yr and int(m_yr.group(0)) <= 2012:
                    personal["date_of_birth"] = d
                    break

    # 3. Academic Details (Class 10 / 12 marksheet)
    # Check for Board / University
    if re.search(r"CBSE|CENTRAL BOARD|SECONDARY EDUCATION", full_text, re.IGNORECASE):
        academic["board_or_university"] = "Central Board of Secondary Education (CBSE)"
        academic["qualification"] = "Class 10"
    elif re.search(r"ICSE|COUNCIL FOR THE INDIAN SCHOOL", full_text, re.IGNORECASE):
        academic["board_or_university"] = "ICSE Board"
        academic["qualification"] = "Class 10"
    elif re.search(r"STATE BOARD|MADHYAMIK", full_text, re.IGNORECASE):
        academic["board_or_university"] = "State Secondary Board"
        academic["qualification"] = "Class 10"

    # Roll Number
    roll_match = re.search(r"(?:Roll\s*(?:No|Number)|अनुक्रमांक)[^\d]*(\d{6,10})", full_text, re.IGNORECASE)
    if roll_match:
        academic["roll_number"] = roll_match.group(1)
    else:
        # Standalone numeric string of length 7-8
        for line in lines:
            if re.fullmatch(r"\d{7,8}", line.strip()):
                academic["roll_number"] = line.strip()
                break

    # Passing Year
    year_match = re.search(r"(?:YEAR|EXAMINATION|परीक्षा)[^\d]*(201\d|202\d)", full_text, re.IGNORECASE)
    if year_match:
        academic["passing_year"] = int(year_match.group(1))
    else:
        years = re.findall(r"\b(201\d|202\d)\b", full_text)
        if years:
            academic["passing_year"] = int(years[0])

    # Percentage / Marks
    pct_match = re.search(r"(\d{2}(?:\.\d{1,2})?)\s*%", full_text)
    if pct_match:
        academic["percentage"] = float(pct_match.group(1))

    # 4. Personal Names (Candidate, Father, Mother)
    for i, line in enumerate(lines):
        # Look for explicit name labels
        name_m = re.search(r"(?:Candidate(?:'s)?\s*Name|Name|विद्यार्थी\s*का\s*नाम)[:\s]+([A-Za-z\s]+)", line, re.IGNORECASE)
        if name_m and len(name_m.group(1).strip().split()) >= 2:
            personal["full_name"] = name_m.group(1).strip()
            continue

        father_m = re.search(r"(?:Father(?:'s)?\s*Name|पिता\s*का\s*नाम)[:\s]+([A-Za-z\s]+)", line, re.IGNORECASE)
        if father_m:
            personal["father_name"] = father_m.group(1).strip()
            continue

        mother_m = re.search(r"(?:Mother(?:'s)?\s*Name|माता\s*का\s*नाम)[:\s]+([A-Za-z\s]+)", line, re.IGNORECASE)
        if mother_m:
            personal["mother_name"] = mother_m.group(1).strip()
            continue

    # If full name is not found via label, search for 2-3 capitalized words
    if not personal.get("full_name"):
        for line in lines:
            clean_l = re.sub(r"[^A-Za-z\s]", "", line).strip()
            tokens = clean_l.split()
            if 2 <= len(tokens) <= 3 and clean_l.isupper():
                # Avoid known board title tokens
                if not any(k in clean_l for k in ["BOARD", "EDUCATION", "EXAMINATION", "SECONDARY", "DELHI", "INDIA", "CERTIFICATE"]):
                    personal["full_name"] = clean_l.title()
                    break

    # 5. Gender
    if re.search(r"\b(MALE|PURUSH|LADKA)\b", full_text, re.IGNORECASE):
        personal["gender"] = "Male"
    elif re.search(r"\b(FEMALE|MAHILA|LADKI)\b", full_text, re.IGNORECASE):
        personal["gender"] = "Female"

    # 6. Phone number
    phone_m = re.search(r"\b([6-9]\d{9})\b", full_text)
    if phone_m:
        personal["phone"] = phone_m.group(1)

    # 7. PIN Code
    pin_m = re.search(r"\b([1-9]\d{5})\b", full_text)
    if pin_m and pin_m.group(1) != academic.get("roll_number"):
        address["pincode"] = pin_m.group(1)

    # 8. Category / Caste
    if re.search(r"\b(obc|other backward class)\b", full_text, re.IGNORECASE):
        personal["category"] = "OBC"
    elif re.search(r"\b(ews|economically weaker section)\b", full_text, re.IGNORECASE):
        personal["category"] = "EWS"
    elif re.search(r"\b(sc|scheduled caste)\b", full_text, re.IGNORECASE):
        personal["category"] = "SC"
    elif re.search(r"\b(st|scheduled tribe)\b", full_text, re.IGNORECASE):
        personal["category"] = "ST"
    elif re.search(r"\b(gen|general|unreserved|ur)\b", full_text, re.IGNORECASE):
        personal["category"] = "General"

    return {
        "personal": personal,
        "academic": academic,
        "identity": identity,
        "address": address
    }
