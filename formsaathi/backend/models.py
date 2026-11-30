"""
FormSaathi Pydantic v2 Models.
Re-exported from app.models for backward-compatibility.
"""

from app.models import (
    Address,
    AcademicDetails,
    ApplicantProfile,
    FormBaseModel,
    IdentityNumbers,
    PersonalDetails,
    build_profile_leniently,
    merge_profiles,
    normalize_aadhaar,
    normalize_date,
    normalize_pan,
    normalize_percentage,
    normalize_phone,
    normalize_pincode,
    normalize_text,
    OCRBoundingBox,
    OCRItem,
    OCRPageResult,
    DocumentOCRResult,
)

__all__ = [
    "Address",
    "AcademicDetails",
    "ApplicantProfile",
    "FormBaseModel",
    "IdentityNumbers",
    "PersonalDetails",
    "OCRBoundingBox",
    "OCRItem",
    "OCRPageResult",
    "DocumentOCRResult",
    "build_profile_leniently",
    "merge_profiles",
    "normalize_aadhaar",
    "normalize_date",
    "normalize_pan",
    "normalize_percentage",
    "normalize_phone",
    "normalize_pincode",
    "normalize_text",
]
