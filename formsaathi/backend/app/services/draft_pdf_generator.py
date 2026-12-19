"""
FormSaathi AI — Original Form-Preserving Draft PDF Generator (Milestone 4.5)
=============================================================================
Generates watermarked, applicant-reviewed Draft PDFs using pypdfium2 + ReportLab.
Supports:
  - Mode A (ORIGINAL_OVERLAY): Preserves original page dimensions, orientation,
    borders, tables, and text for digital PDFs, scanned PDFs, and image forms,
    transforming OCR top-left pixel coordinates into PDF bottom-left points.
  - Mode B (STRUCTURED_FALLBACK): Generates a structured draft PDF with an explicit
    unaligned-draft notice whenever the original form is unavailable, corrupted,
    or field coordinate alignment cannot be reliably established.
"""

from __future__ import annotations

import hashlib
import io
import os
import secrets
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape as xml_escape

import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import (
    ApplicantProfile,
    DetectedFormStructure,
    DraftFieldStatus,
    DraftPDFFieldPlacement,
    DraftPDFMode,
    FormDraftField,
    FormDraftState,
    FormFieldType,
    GeneratedDraftPDFMetadata,
)
from app.services.form_filler_service import mask_aadhaar_value
from app.services.pdf_processing import (
    DEFAULT_RENDER_SCALE,
    MAX_RENDER_DIMENSION,
    validate_pdf_structure,
)

MANDATORY_WATERMARK_TEXT = "DRAFT APPLICATION — REVIEWED BY APPLICANT — NOT AN OFFICIAL SUBMISSION"
DISCLAIMER_TEXT = (
    "Applicant must independently review this draft before any official submission. "
    "Not an official submission, signature, stamp, or legal eligibility approval."
)

_FONT_LOCK = threading.Lock()
_UNICODE_FONT_REGULAR: Optional[str] = None
_UNICODE_FONT_BOLD: Optional[str] = None
_FONT_INIT_DONE = False


def _ensure_unicode_fonts() -> Tuple[str, str]:
    """
    Lazily register a system-installed Unicode TTF/TTC font with Devanagari coverage
    (e.g., Windows Nirmala.ttc or Linux NotoSansDevanagari / DejaVuSans).
    Falls back cleanly to Helvetica / Helvetica-Bold if no Unicode TTF is present.
    """
    global _UNICODE_FONT_REGULAR, _UNICODE_FONT_BOLD, _FONT_INIT_DONE
    if _FONT_INIT_DONE:
        return _UNICODE_FONT_REGULAR or "Helvetica", _UNICODE_FONT_BOLD or "Helvetica-Bold"

    with _FONT_LOCK:
        if _FONT_INIT_DONE:
            return _UNICODE_FONT_REGULAR or "Helvetica", _UNICODE_FONT_BOLD or "Helvetica-Bold"

        candidates = [
            (r"C:\Windows\Fonts\Nirmala.ttc", 0, 1),
            ("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf", None, None),
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", None, None),
        ]
        for path, sub_reg, sub_bold in candidates:
            if os.path.exists(path):
                try:
                    reg_name = "FormSaathiUnicode"
                    bold_name = "FormSaathiUnicode-Bold"
                    if sub_reg is not None:
                        pdfmetrics.registerFont(TTFont(reg_name, path, subfontIndex=sub_reg))
                        try:
                            pdfmetrics.registerFont(TTFont(bold_name, path, subfontIndex=sub_bold))
                        except Exception:
                            bold_name = reg_name
                    else:
                        pdfmetrics.registerFont(TTFont(reg_name, path))
                        bold_name = reg_name
                    _UNICODE_FONT_REGULAR = reg_name
                    _UNICODE_FONT_BOLD = bold_name
                    break
                except Exception:
                    continue

        _FONT_INIT_DONE = True
        return _UNICODE_FONT_REGULAR or "Helvetica", _UNICODE_FONT_BOLD or "Helvetica-Bold"


def _has_non_latin1(text: str) -> bool:
    """Return True if text contains characters outside Latin-1 (e.g., Devanagari)."""
    return any(ord(ch) > 255 for ch in text)


class DraftPDFGeneratorService:
    """
    Produces session-isolated, watermarked Draft PDFs from applicant-reviewed form drafts.
    """

    @classmethod
    def generate_draft_pdf(
        cls,
        draft: FormDraftState,
        profile: Optional[ApplicantProfile] = None,
        detected_form: Optional[DetectedFormStructure] = None,
        original_bytes: Optional[bytes] = None,
        original_filename: Optional[str] = None,
        confirmed_field_ids: Optional[Set[str]] = None,
        applicant_confirmed: bool = False,
        language: str = "en",
        page_ocr_meta: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> Tuple[bytes, GeneratedDraftPDFMetadata]:
        """
        Validate applicant confirmation, audit field states, choose overlay vs. structured
        fallback, render PDF bytes, validate PDF integrity, and return (pdf_bytes, metadata).
        """
        if not applicant_confirmed:
            raise ValueError(
                "Explicit applicant confirmation (applicant_confirmed=True) is required before generating a Draft PDF."
            )

        confirmed_ids = confirmed_field_ids or set()
        reference_code = f"DRF-{secrets.token_hex(4).upper()}"
        draft_id = f"draft_pdf_{secrets.token_urlsafe(18)}"
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        # 1. Audit fields: exclude conflicts, missing values, and unconfirmed AI suggestions
        (
            included_fields,
            placements,
            excluded_conflicts,
            excluded_unconfirmed,
            missing_mandatory,
            warnings,
        ) = cls._audit_fields_for_pdf(draft=draft, confirmed_ids=confirmed_ids)

        # Backfill missing bboxes from detected_form if available
        bbox_lookup: Dict[str, Any] = {}
        if detected_form:
            for sec in detected_form.sections:
                for df in sec.fields:
                    if df.bbox is not None:
                        bbox_lookup[df.field_id] = df.bbox

        # 2. Inspect original uploaded form (PDF or image)
        rendered_bg_pages, page_dims, inspect_warnings = cls._inspect_original_document(
            original_bytes=original_bytes,
            original_filename=original_filename,
        )
        warnings.extend(inspect_warnings)

        # 3. Evaluate coordinate alignment reliability (per-page, rotation & deskew aware, overlap-checked)
        aligned_placements: List[Tuple[FormDraftField, str, DraftPDFFieldPlacement, float]] = []
        unaligned_count = 0
        ocr_meta_map = page_ocr_meta or {}

        if rendered_bg_pages:
            total_pages = len(rendered_bg_pages)

            # Build per-page label rects in PDF points for multi-column overlap detection
            all_fields_for_labels: List[FormDraftField] = list(draft.fields)
            page_label_rects: Dict[int, List[Tuple[str, float, float, float, float]]] = {}
            for lf in all_fields_for_labels:
                lp = lf.page_number
                if 1 <= lp <= total_pages:
                    lb = lf.bbox or bbox_lookup.get(lf.field_id)
                    if lb is not None and lb.width > 0 and lb.height > 0:
                        pi = page_dims[lp - 1]
                        lsx = pi["width_pt"] / float(pi["ocr_width_px"])
                        lsy = pi["height_pt"] / float(pi["ocr_height_px"])
                        lx1 = lb.x * lsx
                        lx2 = (lb.x + lb.width) * lsx
                        ly_top = pi["height_pt"] - (lb.y * lsy)
                        ly_bot = pi["height_pt"] - ((lb.y + lb.height) * lsy)
                        page_label_rects.setdefault(lp, []).append((lf.field_id, lx1, ly_bot, lx2, ly_top))

            for fld, masked_val, p_rec in included_fields:
                p_num = fld.page_number
                if p_num < 1 or p_num > total_pages:
                    unaligned_count += 1
                    continue

                bbox = fld.bbox or bbox_lookup.get(fld.field_id)
                page_info = page_dims[p_num - 1]
                page_w_pt = page_info["width_pt"]
                page_h_pt = page_info["height_pt"]
                ocr_w_px = page_info["ocr_width_px"]
                ocr_h_px = page_info["ocr_height_px"]
                p_ocr_meta = ocr_meta_map.get(p_num, {})
                skew_deg = float(p_ocr_meta.get("skew_angle_deg", 0.0) or 0.0)
                meta_ocr_w = int(p_ocr_meta.get("ocr_width", 0) or 0)
                meta_ocr_h = int(p_ocr_meta.get("ocr_height", 0) or 0)

                coords = cls._transform_bbox_to_pdf_point(
                    bbox=bbox,
                    page_w_pt=page_w_pt,
                    page_h_pt=page_h_pt,
                    ocr_w_px=ocr_w_px,
                    ocr_h_px=ocr_h_px,
                    skew_angle_deg=skew_deg,
                    deskewed_w_px=meta_ocr_w,
                    deskewed_h_px=meta_ocr_h,
                    other_label_rects=[r for r in page_label_rects.get(p_num, []) if r[0] != fld.field_id],
                )
                if coords is None:
                    unaligned_count += 1
                    continue

                x_pt, y_pt, max_w_pt = coords
                p_rec.x_pt = round(x_pt, 2)
                p_rec.y_pt = round(y_pt, 2)
                p_rec.aligned = True
                aligned_placements.append((fld, masked_val, p_rec, max_w_pt))

        # Determine whether reliable overlay alignment was achieved
        can_overlay = False
        if rendered_bg_pages:
            if len(included_fields) == 0:
                can_overlay = True
            elif len(aligned_placements) > 0 and (len(aligned_placements) / len(included_fields)) >= 0.5:
                can_overlay = True
            else:
                warnings.append(
                    "Reliable coordinate alignment could not be established for the approved fields; "
                    "generated a structured draft PDF instead."
                )

        if can_overlay:
            mode = DraftPDFMode.ORIGINAL_OVERLAY
            is_aligned = True
            alignment_note = (
                "Preserved original form layout, page dimensions, and orientation with coordinate-mapped overlay."
            )
            pdf_bytes = cls._render_overlay_pdf(
                rendered_bg_pages=rendered_bg_pages,
                page_dims=page_dims,
                aligned_placements=aligned_placements,
                reference_code=reference_code,
                generated_at=generated_at,
            )
            placed_count = len(aligned_placements)
            final_total_pages = len(rendered_bg_pages)
        else:
            mode = DraftPDFMode.STRUCTURED_FALLBACK
            is_aligned = False
            alignment_note = (
                "NOTICE: This structured draft PDF is NOT aligned with the original form layout "
                "(original form missing, invalid, or field coordinates unreliable)."
            )
            for _, _, p_rec in [(f, v, p) for f, v, p in included_fields]:
                p_rec.status = "fallback_list"
                p_rec.aligned = False

            pdf_bytes, final_total_pages = cls._render_structured_fallback_pdf(
                draft=draft,
                included_fields=included_fields,
                warnings=warnings,
                alignment_note=alignment_note,
                reference_code=reference_code,
                generated_at=generated_at,
                excluded_conflicts=excluded_conflicts,
                excluded_unconfirmed=excluded_unconfirmed,
                missing_mandatory=missing_mandatory,
            )
            page_dims = [
                {"page_number": i + 1, "width_pt": round(A4[0], 2), "height_pt": round(A4[1], 2), "rotation": 0}
                for i in range(final_total_pages)
            ]
            placed_count = len(included_fields)

        # Validate generated PDF bytes before returning
        validate_pdf_structure(pdf_bytes)

        safe_base = (draft.filename or "application_form").rsplit(".", 1)[0]
        safe_base = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in safe_base)[:40]
        out_filename = f"FormSaathi_Draft_{safe_base}_{reference_code}.pdf"

        metadata = GeneratedDraftPDFMetadata(
            draft_id=draft_id,
            reference_code=reference_code,
            filename=out_filename,
            mode=mode,
            is_aligned_with_original=is_aligned,
            alignment_note=alignment_note,
            total_pages=final_total_pages,
            page_dimensions=page_dims,
            placed_fields_count=placed_count,
            excluded_conflicts_count=excluded_conflicts,
            excluded_unconfirmed_count=excluded_unconfirmed,
            missing_mandatory_count=missing_mandatory,
            warnings=warnings,
            placements=placements,
            watermark_text=MANDATORY_WATERMARK_TEXT,
            generated_at=generated_at,
            download_url=f"/api/forms/draft/download/{draft_id}",
        )

        return pdf_bytes, metadata

    # -------------------------------------------------------------------------
    # Field Audit & Confirmation Gate
    # -------------------------------------------------------------------------

    @classmethod
    def _audit_fields_for_pdf(
        cls,
        draft: FormDraftState,
        confirmed_ids: Set[str],
    ) -> Tuple[
        List[Tuple[FormDraftField, str, DraftPDFFieldPlacement]],
        List[DraftPDFFieldPlacement],
        int,
        int,
        int,
        List[str],
    ]:
        """Strictly separate confirmed/verified values from conflicts, unconfirmed suggestions, and missing fields."""
        included: List[Tuple[FormDraftField, str, DraftPDFFieldPlacement]] = []
        placements: List[DraftPDFFieldPlacement] = []
        excluded_conflicts = 0
        excluded_unconfirmed = 0
        missing_mandatory = 0
        warnings: List[str] = []

        for fld in draft.fields:
            is_aadhaar = (
                (fld.provenance is not None and fld.provenance.profile_key == "identity.aadhaar_number")
                or "aadhaar" in fld.label.lower()
                or "आधार" in fld.label
            )

            # 1. Active conflicts are NEVER silently resolved
            if fld.has_conflict or fld.status == DraftFieldStatus.CONFLICT:
                excluded_conflicts += 1
                placements.append(
                    DraftPDFFieldPlacement(
                        field_id=fld.field_id,
                        label=fld.label,
                        value_masked=None,
                        status="excluded_conflict",
                        page_number=fld.page_number,
                    )
                )
                warnings.append(f"Excluded conflicting field '{fld.label}' pending applicant resolution.")
                continue

            raw_val = fld.final_value
            has_final = bool(raw_val is not None and str(raw_val).strip())

            # Determine if field is applicant-confirmed / verified / manually edited
            is_confirmed = bool(
                fld.is_locked
                or fld.field_id in confirmed_ids
                or (
                    fld.provenance is not None
                    and (fld.provenance.is_profile_verified or fld.provenance.source_type == "manual")
                )
            )

            # If applicant explicitly confirmed a field that still had suggested_value only
            if not has_final and fld.field_id in confirmed_ids and fld.suggested_value and str(fld.suggested_value).strip():
                raw_val = fld.suggested_value
                has_final = True

            # 2. Missing value: never fabricate
            if not has_final:
                if not fld.suggested_value:
                    if fld.requirement_source in ("explicit_asterisk", "explicit_text") and fld.is_required:
                        missing_mandatory += 1
                    placements.append(
                        DraftPDFFieldPlacement(
                            field_id=fld.field_id,
                            label=fld.label,
                            value_masked=None,
                            status="excluded_missing",
                            page_number=fld.page_number,
                        )
                    )
                else:
                    # Unconfirmed AI/profile suggestion not adopted into final_value
                    excluded_unconfirmed += 1
                    placements.append(
                        DraftPDFFieldPlacement(
                            field_id=fld.field_id,
                            label=fld.label,
                            value_masked=None,
                            status="excluded_unconfirmed",
                            page_number=fld.page_number,
                        )
                    )
                    warnings.append(f"Excluded unconfirmed suggestion for '{fld.label}'.")
                continue

            # 3. Has value, but check if unconfirmed
            if not is_confirmed:
                excluded_unconfirmed += 1
                placements.append(
                    DraftPDFFieldPlacement(
                        field_id=fld.field_id,
                        label=fld.label,
                        value_masked=None,
                        status="excluded_unconfirmed",
                        page_number=fld.page_number,
                    )
                )
                warnings.append(f"Excluded unconfirmed value for '{fld.label}' until applicant confirms.")
                continue

            # 4. Safe, confirmed value -> mask Aadhaar if applicable
            val_str = str(raw_val).strip()
            if is_aadhaar:
                val_str = mask_aadhaar_value(val_str) or ""

            p_rec = DraftPDFFieldPlacement(
                field_id=fld.field_id,
                label=fld.label,
                value_masked=val_str,
                status="included",
                page_number=fld.page_number,
            )
            placements.append(p_rec)
            included.append((fld, val_str, p_rec))

        return included, placements, excluded_conflicts, excluded_unconfirmed, missing_mandatory, warnings

    # -------------------------------------------------------------------------
    # Original Form Inspection & Coordinate Transformation
    # -------------------------------------------------------------------------

    @classmethod
    def _inspect_original_document(
        cls,
        original_bytes: Optional[bytes],
        original_filename: Optional[str],
    ) -> Tuple[List[Image.Image], List[Dict[str, Any]], List[str]]:
        """
        Render original PDF or image pages safely via pypdfium2/Pillow, capturing exact
        PDF point dimensions, rotation, and pixel dimensions for coordinate mapping.
        """
        if not original_bytes:
            return [], [], ["No original form file found in session; using structured draft fallback."]

        warnings: List[str] = []
        bg_images: List[Image.Image] = []
        page_dims: List[Dict[str, Any]] = []

        is_pdf = original_bytes.startswith(b"%PDF") or (
            original_filename and original_filename.lower().endswith(".pdf")
        )

        if is_pdf:
            doc = None
            try:
                validate_pdf_structure(original_bytes)
                doc = pdfium.PdfDocument(original_bytes)
                for idx in range(len(doc)):
                    page = doc[idx]
                    raw_w_pt, raw_h_pt = page.get_size()
                    rotation = (int(page.get_rotation()) if hasattr(page, "get_rotation") else 0) % 360
                    if rotation not in (0, 90, 180, 270):
                        for img in bg_images:
                            img.close()
                        return [], [], [f"Unsupported PDF page rotation ({rotation}°); using structured draft fallback."]

                    if rotation in (90, 270):
                        vis_w_pt, vis_h_pt = float(raw_h_pt), float(raw_w_pt)
                    else:
                        vis_w_pt, vis_h_pt = float(raw_w_pt), float(raw_h_pt)

                    effective_scale = DEFAULT_RENDER_SCALE
                    if (vis_w_pt * effective_scale) > MAX_RENDER_DIMENSION or (vis_h_pt * effective_scale) > MAX_RENDER_DIMENSION:
                        effective_scale = min(MAX_RENDER_DIMENSION / vis_w_pt, MAX_RENDER_DIMENSION / vis_h_pt)

                    pil_img = page.render(scale=effective_scale, rotation=rotation).to_pil()
                    if pil_img.mode != "RGB":
                        pil_img = pil_img.convert("RGB")

                    # Check whether page contains embedded digital text vs scanned image
                    is_digital = False
                    try:
                        textpage = page.get_textpage()
                        if textpage.get_text_bounded().strip():
                            is_digital = True
                        textpage.close()
                    except Exception:
                        pass

                    ocr_w_px, ocr_h_px = pil_img.size
                    bg_images.append(pil_img)
                    page_dims.append(
                        {
                            "page_number": idx + 1,
                            "width_pt": round(vis_w_pt, 2),
                            "height_pt": round(vis_h_pt, 2),
                            "raw_width_pt": round(float(raw_w_pt), 2),
                            "raw_height_pt": round(float(raw_h_pt), 2),
                            "rotation": rotation,
                            "effective_scale": round(float(effective_scale), 4),
                            "ocr_width_px": ocr_w_px,
                            "ocr_height_px": ocr_h_px,
                            "source_kind": "digital_pdf" if is_digital else "scanned_pdf",
                        }
                    )
            except Exception as exc:
                for img in bg_images:
                    img.close()
                return [], [], [f"Original PDF could not be processed ({str(exc)}); using structured draft fallback."]
            finally:
                if doc is not None:
                    try:
                        doc.close()
                    except Exception:
                        pass
            return bg_images, page_dims, warnings

        # Image upload fallback (PNG / JPEG)
        try:
            with Image.open(io.BytesIO(original_bytes)) as opened:
                pil_img = opened.convert("RGB")
            img_w_px, img_h_px = pil_img.size
            if img_w_px <= 0 or img_h_px <= 0:
                pil_img.close()
                return [], [], ["Original form image has invalid dimensions; using structured draft fallback."]
            # Map image pixels to points at 150 DPI reference
            w_pt = img_w_px * 72.0 / 150.0
            h_pt = img_h_px * 72.0 / 150.0
            bg_images.append(pil_img)
            page_dims.append(
                {
                    "page_number": 1,
                    "width_pt": round(w_pt, 2),
                    "height_pt": round(h_pt, 2),
                    "rotation": 0,
                    "effective_scale": 150.0 / 72.0,
                    "ocr_width_px": img_w_px,
                    "ocr_height_px": img_h_px,
                    "source_kind": "image_form",
                }
            )
            return bg_images, page_dims, warnings
        except Exception as exc:
            return [], [], [f"Original form image could not be opened ({str(exc)}); using structured draft fallback."]

    @staticmethod
    def _transform_bbox_to_pdf_point(
        bbox: Any,
        page_w_pt: float,
        page_h_pt: float,
        ocr_w_px: int,
        ocr_h_px: int,
        skew_angle_deg: float = 0.0,
        deskewed_w_px: int = 0,
        deskewed_h_px: int = 0,
        other_label_rects: Optional[List[Tuple[str, float, float, float, float]]] = None,
    ) -> Optional[Tuple[float, float, float]]:
        """
        Convert top-left OCR pixel bounding box into bottom-left PDF point coordinates
        (x_pt, y_pt, max_width_pt), compensating for minor deskew (including expanded canvas
        center shift) and avoiding adjacent multi-column label collisions.
        Returns None if coordinates are unreliable.
        """
        import math

        if bbox is None or ocr_w_px <= 0 or ocr_h_px <= 0 or page_w_pt <= 0 or page_h_pt <= 0:
            return None

        if abs(skew_angle_deg) > 10.0:
            # Extreme skew makes overlay alignment unreliable
            return None

        src_w_px = float(deskewed_w_px) if deskewed_w_px > 0 else float(ocr_w_px)
        src_h_px = float(deskewed_h_px) if deskewed_h_px > 0 else float(ocr_h_px)

        if bbox.width <= 0 or bbox.height <= 0:
            return None
        if bbox.x < 0 or bbox.y < 0 or bbox.x >= src_w_px or bbox.y >= src_h_px:
            return None
        if (bbox.x + bbox.width) > (src_w_px * 1.05) or (bbox.y + bbox.height) > (src_h_px * 1.05):
            return None

        bx, by, bw, bh = float(bbox.x), float(bbox.y), float(bbox.width), float(bbox.height)

        # Compensate for deskew rotation applied during OCR preprocessing
        if abs(skew_angle_deg) >= 0.5:
            cx_src = src_w_px / 2.0
            cy_src = src_h_px / 2.0
            cx_orig = ocr_w_px / 2.0
            cy_orig = ocr_h_px / 2.0
            rad = math.radians(-skew_angle_deg)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            fcx = bx + bw / 2.0 - cx_src
            fcy = by + bh / 2.0 - cy_src
            new_fcx = fcx * cos_a - fcy * sin_a + cx_orig
            new_fcy = fcx * sin_a + fcy * cos_a + cy_orig
            bx = max(0.0, min(float(ocr_w_px - 1), new_fcx - bw / 2.0))
            by = max(0.0, min(float(ocr_h_px - 1), new_fcy - bh / 2.0))

        sx = page_w_pt / float(ocr_w_px)
        sy = page_h_pt / float(ocr_h_px)

        label_x_pt = bx * sx
        x_pt = (bx + bw + 8.0) * sx
        y_pt = page_h_pt - ((by + 0.78 * bh) * sy)
        max_w_pt = max(36.0, page_w_pt - x_pt - 18.0)

        # Check multi-column / neighboring label collision to the right
        if other_label_rects:
            for _, lx1, ly_bot, lx2, ly_top in other_label_rects:
                if (ly_bot - 4.0) <= y_pt <= (ly_top + 4.0) and lx1 > x_pt:
                    avail = lx1 - x_pt - 8.0
                    if avail < max_w_pt:
                        max_w_pt = avail

        if x_pt > (page_w_pt * 0.78) or max_w_pt < 36.0:
            # Wrap cleanly below the label
            x_pt = max(18.0, label_x_pt)
            y_pt = page_h_pt - ((by + bh + 12.0) * sy)
            max_w_pt = max(36.0, page_w_pt - x_pt - 18.0)
            if other_label_rects:
                for _, lx1, ly_bot, lx2, ly_top in other_label_rects:
                    if (ly_bot - 4.0) <= y_pt <= (ly_top + 4.0) and lx1 > x_pt:
                        max_w_pt = min(max_w_pt, lx1 - x_pt - 8.0)
            if max_w_pt < 28.0:
                return None

        # Clamp within printable safety bounds
        x_pt = max(18.0, min(page_w_pt - 40.0, x_pt))
        y_pt = max(24.0, min(page_h_pt - 24.0, y_pt))
        return x_pt, y_pt, max_w_pt

    # -------------------------------------------------------------------------
    # PDF Rendering Engines (Mode A: Overlay, Mode B: Structured Fallback)
    # -------------------------------------------------------------------------

    @classmethod
    def _render_overlay_pdf(
        cls,
        rendered_bg_pages: List[Image.Image],
        page_dims: List[Dict[str, Any]],
        aligned_placements: List[Tuple[FormDraftField, str, DraftPDFFieldPlacement, float]],
        reference_code: str,
        generated_at: str,
    ) -> bytes:
        """Render original form pages at exact visual dimensions with Unicode vector value overlays & watermark."""
        _, unicode_bold = _ensure_unicode_fonts()
        buf = io.BytesIO()
        total_pages = len(rendered_bg_pages)
        first_w = page_dims[0]["width_pt"]
        first_h = page_dims[0]["height_pt"]

        c = canvas.Canvas(buf, pagesize=(first_w, first_h))
        c.setTitle(f"FormSaathi Draft {reference_code}")
        c.setAuthor("FormSaathi AI (Applicant-Reviewed Draft)")

        try:
            for idx, pil_img in enumerate(rendered_bg_pages):
                page_num = idx + 1
                w_pt = page_dims[idx]["width_pt"]
                h_pt = page_dims[idx]["height_pt"]
                c.setPageSize((w_pt, h_pt))

                # 1. Draw original form page image preserving exact visual dimensions & orientation
                img_buf = io.BytesIO()
                try:
                    pil_img.save(img_buf, format="PNG")
                    img_buf.seek(0)
                    c.drawImage(ImageReader(img_buf), 0, 0, width=w_pt, height=h_pt, preserveAspectRatio=False)
                finally:
                    img_buf.close()

                # 2. Draw applicant-reviewed values for this page (with Unicode Devanagari support)
                c.saveState()
                c.setFillColor(colors.HexColor("#0F172A"))
                for fld, val_str, p_rec, max_w_pt in aligned_placements:
                    if p_rec.page_number != page_num or p_rec.x_pt is None or p_rec.y_pt is None:
                        continue
                    use_font = unicode_bold if _has_non_latin1(val_str) else "Helvetica-Bold"
                    if fld.field_type in (FormFieldType.CHECKBOX, FormFieldType.RADIO):
                        mark = "[X]" if val_str.lower() in ("yes", "true", "1", "checked", "x") else f"[X] {val_str}"
                        c.setFont(use_font, 9)
                        max_chars = max(8, int(max_w_pt / 5.0))
                        c.drawString(p_rec.x_pt, p_rec.y_pt, mark[:max_chars])
                    else:
                        c.setFont(use_font, 9.5)
                        max_chars = max(8, int(max_w_pt / 5.2))
                        c.drawString(p_rec.x_pt, p_rec.y_pt, val_str[:max_chars])
                c.restoreState()

                # 3. Apply mandatory visible draft watermark & footer
                cls._draw_watermark_and_footer(
                    c=c,
                    w_pt=w_pt,
                    h_pt=h_pt,
                    page_num=page_num,
                    total_pages=total_pages,
                    reference_code=reference_code,
                    generated_at=generated_at,
                )
                c.showPage()

            c.save()
            return buf.getvalue()
        finally:
            buf.close()
            for img in rendered_bg_pages:
                try:
                    img.close()
                except Exception:
                    pass

    @classmethod
    def _render_structured_fallback_pdf(
        cls,
        draft: FormDraftState,
        included_fields: List[Tuple[FormDraftField, str, DraftPDFFieldPlacement]],
        warnings: List[str],
        alignment_note: str,
        reference_code: str,
        generated_at: str,
        excluded_conflicts: int,
        excluded_unconfirmed: int,
        missing_mandatory: int,
    ) -> Tuple[bytes, int]:
        """Render a clean structured fallback draft PDF with XML escaping, Unicode font, notice & watermark."""
        unicode_reg, unicode_bold = _ensure_unicode_fonts()
        buf = io.BytesIO()
        page_count_holder = {"pages": 1}

        def on_page(canv: canvas.Canvas, doc_obj: SimpleDocTemplate) -> None:
            page_count_holder["pages"] = max(page_count_holder["pages"], canv.getPageNumber())
            cls._draw_watermark_and_footer(
                c=canv,
                w_pt=A4[0],
                h_pt=A4[1],
                page_num=canv.getPageNumber(),
                total_pages=None,
                reference_code=reference_code,
                generated_at=generated_at,
            )

        try:
            doc = SimpleDocTemplate(
                buf,
                pagesize=A4,
                rightMargin=36,
                leftMargin=36,
                topMargin=48,
                bottomMargin=52,
            )
            styles = getSampleStyleSheet()
            title_st = ParagraphStyle("DraftTitle", parent=styles["Heading1"], fontName=unicode_bold, fontSize=15, textColor=colors.HexColor("#991B1B"))
            sub_st = ParagraphStyle("DraftSub", parent=styles["Normal"], fontName=unicode_reg, fontSize=9.5, textColor=colors.HexColor("#334155"))
            warn_st = ParagraphStyle(
                "DraftWarn",
                parent=styles["Normal"],
                fontName=unicode_reg,
                fontSize=9.5,
                textColor=colors.HexColor("#7F1D1D"),
                backColor=colors.HexColor("#FEE2E2"),
                borderPadding=6,
            )

            elements: List[Any] = [
                Paragraph("FORMSAATHI AI — STRUCTURED DRAFT APPLICATION", title_st),
                Spacer(1, 6),
                Paragraph(f"<b>{xml_escape(MANDATORY_WATERMARK_TEXT)}</b>", sub_st),
                Spacer(1, 6),
                Paragraph(xml_escape(alignment_note), warn_st),
                Spacer(1, 10),
                Paragraph(
                    f"<b>Source Form:</b> {xml_escape(draft.filename or '')} &nbsp;|&nbsp; "
                    f"<b>Ref:</b> {xml_escape(reference_code)} &nbsp;|&nbsp; <b>Generated:</b> {xml_escape(generated_at)}",
                    sub_st,
                ),
                Paragraph(
                    f"<b>Audit Summary:</b> Confirmed Fields: {len(included_fields)} | "
                    f"Excluded Conflicts: {excluded_conflicts} | "
                    f"Excluded Unconfirmed: {excluded_unconfirmed} | "
                    f"Missing Mandatory: {missing_mandatory}",
                    sub_st,
                ),
                Spacer(1, 12),
            ]

            rows: List[List[Any]] = [
                [
                    Paragraph("<b>Page</b>", sub_st),
                    Paragraph("<b>Field Label</b>", sub_st),
                    Paragraph("<b>Applicant-Reviewed Value</b>", sub_st),
                ]
            ]
            if included_fields:
                for fld, val_str, _ in included_fields:
                    rows.append(
                        [
                            Paragraph(xml_escape(str(fld.page_number)), sub_st),
                            Paragraph(xml_escape(fld.label), sub_st),
                            Paragraph(xml_escape(val_str), sub_st),
                        ]
                    )
            else:
                rows.append([Paragraph("-", sub_st), Paragraph("No confirmed values included", sub_st), Paragraph("-", sub_st)])

            tbl = Table(rows, colWidths=[45, 220, 250])
            tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("PADDING", (0, 0), (-1, -1), 6),
                    ]
                )
            )
            elements.append(tbl)

            if warnings:
                elements.append(Spacer(1, 12))
                elements.append(Paragraph("<b>Review Warnings:</b>", sub_st))
                for w in warnings[:10]:
                    elements.append(Paragraph(f"• {xml_escape(w)}", sub_st))

            doc.build(elements, onFirstPage=on_page, onLaterPages=on_page)
            return buf.getvalue(), page_count_holder["pages"]
        finally:
            buf.close()

    @staticmethod
    def _draw_watermark_and_footer(
        c: canvas.Canvas,
        w_pt: float,
        h_pt: float,
        page_num: int,
        total_pages: Optional[int],
        reference_code: str,
        generated_at: str,
    ) -> None:
        """Draw non-obscuring diagonal watermark, top draft header, and bottom disclaimer + page numbering."""
        c.saveState()

        # 1. Diagonal translucent watermark across center
        c.translate(w_pt / 2.0, h_pt / 2.0)
        c.rotate(35)
        try:
            c.setFillAlpha(0.16)
        except Exception:
            pass
        c.setFillColor(colors.HexColor("#B91C1C"))
        font_size = max(12, min(20, int(w_pt / 32)))
        c.setFont("Helvetica-Bold", font_size)
        c.drawCentredString(0, 0, MANDATORY_WATERMARK_TEXT)
        c.restoreState()

        # 2. Top subtle banner
        c.saveState()
        c.setFillColor(colors.HexColor("#991B1B"))
        c.setFont("Helvetica-Bold", 7.5)
        c.drawCentredString(w_pt / 2.0, h_pt - 14.0, MANDATORY_WATERMARK_TEXT)

        # 3. Bottom disclaimer & page number
        page_label = f"Page {page_num} of {total_pages}" if total_pages else f"Page {page_num}"
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 7)
        c.drawString(18.0, 18.0, f"Ref: {reference_code} | Generated: {generated_at}")
        c.drawRightString(w_pt - 18.0, 18.0, page_label)
        c.setFont("Helvetica-Oblique", 6.5)
        c.drawCentredString(w_pt / 2.0, 8.0, DISCLAIMER_TEXT)
        c.restoreState()
