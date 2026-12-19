"""
Pydantic v2 data models for FormSaathi.

Every field is Optional (default None) so that missing information stays
None and is never hallucinated. Validators normalize raw input
(from the LLM or OCR) into strict canonical formats.
"""

import re
import time
from datetime import date, datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Normalization helpers (pure functions, easy to unit test)
# ---------------------------------------------------------------------------

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_EMPTY_STRINGS = {"", "null", "none", "n/a", "na", "nil", "unknown", "not provided"}


def _is_empty(value: Any) -> bool:
    """True for None and for placeholder strings such as '', 'null', 'N/A'."""
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in _EMPTY_STRINGS:
        return True
    return False


def _expand_two_digit_year(yy: int) -> int:
    """
    Convert a 2-digit year to 4 digits.
    Years up to (current year % 100) map to 2000s, everything above to 1900s.
    Example in 2026: 03 -> 2003, 26 -> 2026, 27 -> 1927, 99 -> 1999.
    """
    current_yy = date.today().year % 100
    return 2000 + yy if yy <= current_yy else 1900 + yy


def _build_iso_date(year: int, month: int, day: int) -> str:
    """Build a YYYY-MM-DD string or raise ValueError if the date is impossible."""
    parsed = date(year, month, day)  # raises ValueError for e.g. 31 Feb
    return parsed.isoformat()


def normalize_date(value: Any) -> Optional[str]:
    """
    Convert many date styles to strict ISO YYYY-MM-DD.

    Handles:
      '2003-08-15', '15/08/2003', '15-08-03', '15.08.2003',
      '15 August 2003', '15th Aug, 2003', 'Aug 15 2003', 'August 15, 2003'

    Numeric dates are read as DAY/MONTH/YEAR (the Indian convention).
    Returns None for empty input. Raises ValueError for unparseable input.
    """
    if _is_empty(value):
        return None

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()

    text = str(value).strip()

    # Already ISO: 2003-08-15
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        return _build_iso_date(int(match[1]), int(match[2]), int(match[3]))

    # Numeric day-first: 15/08/2003, 15-08-03, 15.08.2003
    match = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})", text)
    if match:
        day, month, year_text = int(match[1]), int(match[2]), match[3]
        year = int(year_text) if len(year_text) == 4 else _expand_two_digit_year(int(year_text))
        return _build_iso_date(year, month, day)

    # Remove ordinal suffixes and commas: '15th Aug, 2003' -> '15 Aug 2003'
    cleaned = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text, flags=re.IGNORECASE)
    cleaned = cleaned.replace(",", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # Day Month Year: '15 August 2003'
    match = re.fullmatch(r"(\d{1,2}) ([A-Za-z]+) (\d{2}|\d{4})", cleaned)
    if match and match[2].lower() in _MONTHS:
        year_text = match[3]
        year = int(year_text) if len(year_text) == 4 else _expand_two_digit_year(int(year_text))
        return _build_iso_date(year, _MONTHS[match[2].lower()], int(match[1]))

    # Month Day Year: 'Aug 15 2003'
    match = re.fullmatch(r"([A-Za-z]+) (\d{1,2}) (\d{2}|\d{4})", cleaned)
    if match and match[1].lower() in _MONTHS:
        year_text = match[3]
        year = int(year_text) if len(year_text) == 4 else _expand_two_digit_year(int(year_text))
        return _build_iso_date(year, _MONTHS[match[1].lower()], int(match[2]))

    raise ValueError(f"Could not parse date: {value!r}. Expected a real calendar date.")


def normalize_aadhaar(value: Any) -> Optional[str]:
    """Strip spaces/dashes and require exactly 12 digits."""
    if _is_empty(value):
        return None
    digits = re.sub(r"[\s\-]", "", str(value))
    if not re.fullmatch(r"\d{12}", digits):
        raise ValueError("Aadhaar must be exactly 12 digits after removing spaces or dashes.")
    return digits


def normalize_phone(value: Any) -> Optional[str]:
    """
    Normalize to a 10-digit Indian mobile number.
    Accepts '+91 98765 43210', '098765-43210', '919876543210', '9876543210'.
    Indian mobiles start with 6, 7, 8 or 9.
    """
    if _is_empty(value):
        return None
    digits = re.sub(r"\D", "", str(value))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise ValueError("Phone must be a 10-digit Indian mobile number starting with 6, 7, 8 or 9.")
    return digits


def normalize_pan(value: Any) -> Optional[str]:
    """Uppercase and validate the PAN pattern: 5 letters, 4 digits, 1 letter."""
    if _is_empty(value):
        return None
    pan = re.sub(r"\s", "", str(value)).upper()
    if not re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", pan):
        raise ValueError("PAN must match the format AAAAA9999A.")
    return pan


def normalize_pincode(value: Any) -> Optional[str]:
    """Indian PIN code: 6 digits, first digit 1-9."""
    if _is_empty(value):
        return None
    pin = re.sub(r"\s", "", str(value))
    if not re.fullmatch(r"[1-9]\d{5}", pin):
        raise ValueError("PIN code must be 6 digits and cannot start with 0.")
    return pin


def normalize_text(value: Any) -> Optional[str]:
    """Trim and collapse whitespace; treat placeholders as None."""
    if _is_empty(value):
        return None
    cleaned = re.sub(r"\s+", " ", str(value)).strip()
    return cleaned or None


def normalize_percentage(value: Any) -> Optional[float]:
    """Accept 85, '85.5', '85.5%' and require 0 to 100."""
    if _is_empty(value):
        return None
    text = str(value).replace("%", "").strip()
    try:
        number = float(text)
    except ValueError:
        raise ValueError("Percentage must be a number between 0 and 100.")
    if not 0 <= number <= 100:
        raise ValueError("Percentage must be between 0 and 100.")
    return round(number, 2)


# ---------------------------------------------------------------------------
# Base model
# ---------------------------------------------------------------------------

class FormBaseModel(BaseModel):
    """Shared config: ignore unknown keys the LLM might add, trim strings."""

    model_config = ConfigDict(
        extra="ignore",
        str_strip_whitespace=True,
        validate_assignment=True,
    )


# ---------------------------------------------------------------------------
# Section models
# ---------------------------------------------------------------------------

class PersonalDetails(FormBaseModel):
    full_name: Optional[str] = None
    father_name: Optional[str] = None
    mother_name: Optional[str] = None
    date_of_birth: Optional[str] = None  # ISO YYYY-MM-DD
    gender: Optional[str] = None         # Male / Female / Other
    category: Optional[str] = None       # General / OBC / SC / ST / EWS
    nationality: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None          # 10 digits

    @field_validator("full_name", "father_name", "mother_name", "nationality", mode="before")
    @classmethod
    def _clean_text(cls, v: Any) -> Optional[str]:
        return normalize_text(v)

    @field_validator("date_of_birth", mode="before")
    @classmethod
    def _clean_dob(cls, v: Any) -> Optional[str]:
        result = normalize_date(v)
        if result is not None and date.fromisoformat(result) > date.today():
            raise ValueError("Date of birth cannot be in the future.")
        return result

    @field_validator("gender", mode="before")
    @classmethod
    def _clean_gender(cls, v: Any) -> Optional[str]:
        text = normalize_text(v)
        if text is None:
            return None
        lookup = {
            "male": "Male", "m": "Male", "man": "Male", "boy": "Male", "purush": "Male", "ladka": "Male",
            "female": "Female", "f": "Female", "woman": "Female", "girl": "Female",
            "mahila": "Female", "ladki": "Female",
            "other": "Other", "o": "Other", "transgender": "Other", "third gender": "Other",
        }
        key = text.lower()
        if key not in lookup:
            raise ValueError("Gender must be Male, Female or Other.")
        return lookup[key]

    @field_validator("category", mode="before")
    @classmethod
    def _clean_category(cls, v: Any) -> Optional[str]:
        text = normalize_text(v)
        if text is None:
            return None
        lookup = {
            "general": "General", "gen": "General", "unreserved": "General", "ur": "General",
            "obc": "OBC", "sc": "SC", "st": "ST", "ews": "EWS",
        }
        key = text.lower().replace(".", "")
        if key not in lookup:
            raise ValueError("Category must be General, OBC, SC, ST or EWS.")
        return lookup[key]

    @field_validator("email", mode="before")
    @classmethod
    def _clean_email(cls, v: Any) -> Optional[str]:
        text = normalize_text(v)
        if text is None:
            return None
        text = text.lower().replace(" ", "")
        if not re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}", text):
            raise ValueError("Email address is not valid.")
        return text

    @field_validator("phone", mode="before")
    @classmethod
    def _clean_phone(cls, v: Any) -> Optional[str]:
        return normalize_phone(v)


class IdentityNumbers(FormBaseModel):
    aadhaar_number: Optional[str] = None  # 12 digits
    pan_number: Optional[str] = None      # AAAAA9999A

    @field_validator("aadhaar_number", mode="before")
    @classmethod
    def _clean_aadhaar(cls, v: Any) -> Optional[str]:
        return normalize_aadhaar(v)

    @field_validator("pan_number", mode="before")
    @classmethod
    def _clean_pan(cls, v: Any) -> Optional[str]:
        return normalize_pan(v)


class Address(FormBaseModel):
    house_street: Optional[str] = None
    village_city: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None  # 6 digits

    @field_validator("house_street", "village_city", "district", "state", mode="before")
    @classmethod
    def _clean_text(cls, v: Any) -> Optional[str]:
        return normalize_text(v)

    @field_validator("pincode", mode="before")
    @classmethod
    def _clean_pincode(cls, v: Any) -> Optional[str]:
        return normalize_pincode(v)


class AcademicDetails(FormBaseModel):
    qualification: Optional[str] = None   # e.g. "Class 10", "Class 12", "B.Sc."
    board_or_university: Optional[str] = None
    institution_name: Optional[str] = None
    roll_number: Optional[str] = None
    passing_year: Optional[int] = None
    percentage: Optional[float] = None

    @field_validator(
        "qualification", "board_or_university", "institution_name", "roll_number", mode="before"
    )
    @classmethod
    def _clean_text(cls, v: Any) -> Optional[str]:
        return normalize_text(v)

    @field_validator("passing_year", mode="before")
    @classmethod
    def _clean_year(cls, v: Any) -> Optional[int]:
        if _is_empty(v):
            return None
        try:
            year = int(str(v).strip())
        except ValueError:
            raise ValueError("Passing year must be a 4-digit number.")
        if not 1950 <= year <= date.today().year + 1:
            raise ValueError("Passing year is outside the valid range.")
        return year

    @field_validator("percentage", mode="before")
    @classmethod
    def _clean_percentage(cls, v: Any) -> Optional[float]:
        return normalize_percentage(v)


# ---------------------------------------------------------------------------
# Top-level profile
# ---------------------------------------------------------------------------

class ApplicantProfile(FormBaseModel):
    personal: PersonalDetails = PersonalDetails()
    identity: IdentityNumbers = IdentityNumbers()
    address: Address = Address()
    academic: AcademicDetails = AcademicDetails()

    def missing_fields(self) -> list[str]:
        """Dotted paths of every field that is still None. Drives the 'ask the user' UI."""
        missing: list[str] = []
        for section_name in ("personal", "identity", "address", "academic"):
            section: FormBaseModel = getattr(self, section_name)
            for field_name, value in section.model_dump().items():
                if value is None:
                    missing.append(f"{section_name}.{field_name}")
        return missing

    def completion_percentage(self) -> int:
        """Calculate the percentage of non-null fields across the profile."""
        total = 0
        filled = 0
        for section_name in ("personal", "identity", "address", "academic"):
            section: FormBaseModel = getattr(self, section_name)
            for _, val in section.model_dump().items():
                total += 1
                if val is not None:
                    filled += 1
        return round((filled / total) * 100) if total > 0 else 0


def merge_profiles(base: ApplicantProfile, update: ApplicantProfile) -> ApplicantProfile:
    """
    Merge `update` into `base`. Non-null values in `update` win;
    null values in `update` never erase existing data.
    """
    merged = base.model_dump()
    for section_name, section_values in update.model_dump().items():
        for field_name, value in section_values.items():
            if value is not None:
                merged[section_name][field_name] = value
    return ApplicantProfile.model_validate(merged)


def build_profile_leniently(raw: dict) -> tuple[ApplicantProfile, dict[str, str]]:
    """
    Build a profile from untrusted dict data (LLM / OCR output).

    Each field is validated on its own. A field that fails validation is set
    to None and its error is reported, so one bad value (say an OCR-misread
    Aadhaar) never destroys the other 20 good fields.

    Returns (profile, errors) where errors maps 'section.field' -> message.
    """
    section_models: dict[str, type[FormBaseModel]] = {
        "personal": PersonalDetails,
        "identity": IdentityNumbers,
        "address": Address,
        "academic": AcademicDetails,
    }
    clean_sections: dict[str, dict] = {}
    errors: dict[str, str] = {}

    for section_name, model_cls in section_models.items():
        section_raw = raw.get(section_name) if isinstance(raw, dict) else None
        if not isinstance(section_raw, dict):
            section_raw = {}
        clean_values: dict[str, Any] = {}
        for field_name in model_cls.model_fields:
            if field_name not in section_raw:
                continue
            try:
                validated = model_cls.model_validate({field_name: section_raw[field_name]})
                clean_values[field_name] = getattr(validated, field_name)
            except Exception as exc:  # pydantic ValidationError or unexpected data
                message = str(exc).splitlines()[-1] if str(exc) else "invalid value"
                errors[f"{section_name}.{field_name}"] = message
        clean_sections[section_name] = clean_values

    return ApplicantProfile.model_validate(clean_sections), errors


# ---------------------------------------------------------------------------
# Phase 2: Structured OCR Models (Bounding Boxes & Confidence)
# ---------------------------------------------------------------------------

class OCRBoundingBox(BaseModel):
    """Bounding box polygon and rectangle coordinates for an OCR recognized block."""
    polygon: list[list[int]]
    x: int
    y: int
    width: int
    height: int


class OCRItem(BaseModel):
    """Individual recognized text block with verified confidence score."""
    text: str
    confidence: float
    bbox: OCRBoundingBox
    page_number: int = 1
    is_low_confidence: bool = False


class OCRPageResult(BaseModel):
    """Page-level OCR extraction result preserving page index and metadata."""
    page_number: int
    items: list[OCRItem] = []
    raw_lines: list[str] = []
    average_confidence: float = 0.0
    dimensions: tuple[int, int] = (0, 0)
    original_dimensions: tuple[int, int] = (0, 0)
    skew_angle_deg: float = 0.0
    rotation: int = 0
    preprocessing_applied: list[str] = []


class DocumentOCRResult(BaseModel):
    """Comprehensive document-level OCR result across one or multiple pages."""
    success: bool = True
    filename: str
    total_pages: int
    pages: list[OCRPageResult] = []
    combined_lines: list[str] = []
    overall_confidence: float = 0.0
    low_confidence_count: int = 0
    requires_manual_review: bool = False
    parsed_fields: dict[str, Any] = {}
    assistant_message: str = ""


# ---------------------------------------------------------------------------
# Phase 4: Form Structure Detection & Field Models (Milestone 4.1)
# ---------------------------------------------------------------------------

class FormFieldType(str, Enum):
    """Categorization of detected form input widgets and fillable elements."""
    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    TABLE_CELL = "table_cell"
    SIGNATURE = "signature"
    ADDRESS = "address"
    UNKNOWN = "unknown"


class DetectedFormField(BaseModel):
    """
    Structured model for an individual fillable input field detected on a form.
    Separates OCR recognition confidence from field label detection confidence,
    and preserves exact page and bounding box provenance.
    """
    field_id: str = Field(..., description="Unique field identifier, e.g. 'fld_p1_001'")
    label_raw: str = Field(..., description="Raw text of the label as recognized by OCR")
    label_clean: str = Field(..., description="Cleaned, human-readable label without numbers or punctuation")
    label_en: Optional[str] = Field(default=None, description="English label translation or standard name")
    label_hi: Optional[str] = Field(default=None, description="Devanagari Hindi label translation or standard name")
    field_type: FormFieldType = Field(default=FormFieldType.TEXT, description="Detected widget/input type")
    section_type: str = Field(default="personal_information", description="Semantic section classification")
    section_title: str = Field(default="Personal Information", description="Human-readable section title")
    is_required: bool = Field(default=False, description="True if form explicitly marks this field mandatory (* or text)")
    is_optional: bool = Field(default=False, description="True if form explicitly marks this field optional")
    requirement_source: str = Field(default="default", description="'explicit_asterisk', 'explicit_text', 'inferred', or 'default'")
    existing_value: Optional[str] = Field(default=None, description="Pre-filled value if form is partially completed")
    suggested_profile_key: Optional[str] = Field(default=None, description="Canonical ApplicantProfile key e.g. 'personal.full_name'")
    page_number: int = Field(default=1, description="1-based page number where field appears")
    bbox: Optional[OCRBoundingBox] = Field(default=None, description="Bounding box of label or input area")
    ocr_confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="OCR text recognition confidence score")
    detection_confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="Field boundary/semantic detection confidence score")
    is_inferred: bool = Field(default=False, description="True if label or property was inferred rather than explicitly printed")
    requires_review: bool = Field(default=False, description="True if field has ambiguous label or low detection confidence")
    review_reason: Optional[str] = Field(default=None, description="Explanation for requiring manual review")
    choices: list[str] = Field(default_factory=list, description="Available option choices for radio/checkbox groups")
    table_metadata: Optional[dict[str, Any]] = Field(default=None, description="Row/col/header metadata if inside a table")


class DetectedFormSection(BaseModel):
    """Group of detected fields belonging to a single semantic section of a form."""
    section_id: str
    section_type: str
    title_en: str
    title_hi: str
    page_number: int = 1
    fields: list[DetectedFormField] = Field(default_factory=list)
    confidence: float = 1.0


class DetectedFormStructure(BaseModel):
    """Comprehensive representation of an analyzed blank or partially filled form template."""
    form_id: str
    filename: str
    total_pages: int = 1
    language_detected: str = "en"  # "en", "hi", "bilingual"
    is_blank_form: bool = True
    total_fields_detected: int = 0
    required_fields_count: int = 0
    optional_fields_count: int = 0
    uncertain_fields_count: int = 0
    sections: list[DetectedFormSection] = Field(default_factory=list)
    flat_fields: list[DetectedFormField] = Field(default_factory=list)
    tables_detected: int = 0
    checkboxes_detected: int = 0
    summary: str = ""
    page_ocr_meta: dict[int, dict[str, Any]] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Phase 4: Smart Profile-to-Form Mapping & Draft Models (Milestone 4.2)
# ---------------------------------------------------------------------------

class DraftFieldStatus(str, Enum):
    """Lifecycle state of an individual field in a form draft."""
    MAPPED = "mapped"          # Successfully mapped from profile with no conflict
    UNMAPPED = "unmapped"      # No profile value available; needs applicant input
    CONFLICT = "conflict"      # Form has pre-filled value that differs from profile
    NEEDS_REVIEW = "needs_review"  # Ambiguous label, low confidence, or partial match
    LOCKED = "locked"          # Verified/confirmed value; protected from silent overwrite


class FieldProvenance(BaseModel):
    """
    Audit trail tracing the origin and verification provenance of a proposed field value.
    Never invents data; preserves document name, source type, and confidence.
    """
    source_type: str = Field(..., description="'document', 'chat', 'manual', or 'unmapped'")
    source_document: Optional[str] = Field(default=None, description="Filename of source document e.g. 'aadhaar.pdf'")
    profile_key: Optional[str] = Field(default=None, description="Profile attribute path e.g. 'personal.full_name'")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="Mapping & extraction confidence")
    is_profile_verified: bool = Field(default=False, description="True if profile key is confirmed in verified_fields")
    timestamp: float = Field(default_factory=time.time, description="Unix timestamp of mapping resolution")


class FormDraftField(BaseModel):
    """
    Representation of a form field within an active fillable draft.
    Holds existing form value, suggested profile value, conflict explanation,
    and current accepted value.
    """
    field_id: str
    label: str
    label_hi: Optional[str] = None
    field_type: FormFieldType = FormFieldType.TEXT
    section_type: str = "personal_information"
    section_title: str = "Personal Information"
    is_required: bool = False
    is_optional: bool = False
    requirement_source: str = "default"
    existing_value: Optional[str] = None
    suggested_value: Optional[str] = None
    final_value: Optional[str] = None
    status: DraftFieldStatus = DraftFieldStatus.UNMAPPED
    provenance: Optional[FieldProvenance] = None
    is_locked: bool = False
    has_conflict: bool = False
    conflict_details: Optional[dict[str, Any]] = None
    requires_review: bool = False
    review_reason: Optional[str] = None
    choices: list[str] = Field(default_factory=list)
    page_number: int = 1
    bbox: Optional[OCRBoundingBox] = None


class FormDraftSection(BaseModel):
    """Sectional grouping of draft fields."""
    section_id: str
    section_type: str
    title_en: str
    title_hi: str
    fields: list[FormDraftField] = Field(default_factory=list)


class FormDraftState(BaseModel):
    """
    Active working draft representing mapped form values, conflicts, and verification state.
    """
    draft_id: str
    form_id: str
    filename: str
    total_fields: int = 0
    mapped_fields_count: int = 0
    unmapped_fields_count: int = 0
    conflict_fields_count: int = 0
    needs_review_count: int = 0
    locked_fields_count: int = 0
    sections: list[FormDraftSection] = Field(default_factory=list)
    fields: list[FormDraftField] = Field(default_factory=list)
    completion_percentage: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class UpdateDraftFieldRequest(BaseModel):
    """Request schema for applicant manual review, edit, or conflict resolution."""
    field_id: str
    value: Optional[str] = None
    action: str = Field(default="update", description="'update', 'accept_suggested', 'accept_existing', 'lock', 'unlock'")
    reason: Optional[str] = None


class UpdateDraftFieldResponse(BaseModel):
    """Response schema following a field update on the draft."""
    status: str = "success"
    message: str
    field: Optional[FormDraftField] = None
    draft_summary: Optional[dict[str, int]] = None


# ---------------------------------------------------------------------------
# Phase 4: Guided Form Completion Assistant Models (Milestone 4.3)
# ---------------------------------------------------------------------------

class FieldGuidanceInfo(BaseModel):
    """
    Multilingual pedagogical guidance and explanation for an individual form field,
    explaining field meaning, purpose, expected format, requirement status, and examples.
    """
    field_id: str
    field_index: int = 1
    total_fields: int = 1
    label: str
    label_hi: Optional[str] = None
    section_title: str
    language: str = "en"  # "en", "hi", "hinglish"
    meaning: str
    purpose: str
    expected_format: str
    requirement_status: str = "unknown"  # "mandatory", "optional", "unknown"
    requirement_explanation: str
    examples: list[str] = Field(default_factory=list)
    example_disclaimer: str = "EXAMPLE ONLY — NOT THE APPLICANT'S PERSONAL DATA"
    suggested_value: Optional[str] = None
    existing_value: Optional[str] = None
    final_value: Optional[str] = None
    status: DraftFieldStatus = DraftFieldStatus.UNMAPPED
    is_locked: bool = False
    has_conflict: bool = False
    conflict_details: Optional[dict[str, Any]] = None
    provenance: Optional[FieldProvenance] = None
    supporting_documents: list[str] = Field(default_factory=list)
    choices: list[str] = Field(default_factory=list)
    requires_review: bool = False
    review_reason: Optional[str] = None


class ConfirmFieldStepRequest(BaseModel):
    """Request schema for applicant field confirmation, edit, skip, or rejection."""
    field_id: str
    action: str = Field(default="accept", description="'accept', 'edit', 'reject', 'skip', 'previous', 'next'")
    value: Optional[str] = None
    language: str = Field(default="en", description="'en', 'hi', or 'hinglish'")


class ConfirmFieldStepResponse(BaseModel):
    """Response returned after processing an applicant's guidance action."""
    success: bool = True
    message: str
    action_taken: str
    updated_field: Optional[FormDraftField] = None
    current_step: Optional[FieldGuidanceInfo] = None
    next_field_id: Optional[str] = None
    previous_field_id: Optional[str] = None
    is_completed: bool = False
    progress_percentage: int = 0
    draft_summary: Optional[dict[str, int]] = None


# ---------------------------------------------------------------------------
# Phase 4: Missing Information & Document Checklist Models (Milestone 4.4)
# ---------------------------------------------------------------------------

class MissingFieldItem(BaseModel):
    """Itemized detail of an individual field requiring applicant action or input."""
    field_id: str
    label: str
    section_title: str
    requirement_classification: str = "unknown"  # "explicitly_mandatory", "explicitly_optional", "unknown"
    explanation: str
    current_status: str  # "unmapped", "unconfirmed", "conflict", "needs_review"
    recommended_action: str
    suggested_value: Optional[str] = None
    existing_value: Optional[str] = None


class MissingInformationAnalysis(BaseModel):
    """Comprehensive readiness and missing information audit for the active application."""
    total_detected_fields: int = 0
    completed_fields_count: int = 0
    missing_fields_count: int = 0
    unconfirmed_fields_count: int = 0
    conflicting_fields_count: int = 0
    needs_review_count: int = 0
    mandatory_incomplete_count: int = 0
    optional_incomplete_count: int = 0
    unknown_status_incomplete_count: int = 0
    readiness_status: str = "assessable"  # "assessable" or "not_assessable"
    readiness_percentage: int = 0
    readiness_explanation: str = ""
    missing_items: list[MissingFieldItem] = Field(default_factory=list)
    created_at: float = Field(default_factory=time.time)


class ChecklistEvidenceLevel(str, Enum):
    """Hierarchy of evidence substantiating a document requirement."""
    LEVEL_1_FORM_EVIDENCE = "Level 1: Uploaded Form Evidence"
    LEVEL_2_OFFICIAL_SOURCE = "Level 2: Verified Official Source"
    LEVEL_3_GENERAL_GUIDANCE = "Level 3: General Guidance"
    LEVEL_4_INSUFFICIENT_EVIDENCE = "Level 4: Insufficient Evidence"


class ChecklistRequirementClassification(str, Enum):
    """Institutional requirement classification for supporting documents."""
    EXPLICITLY_REQUIRED = "explicitly_required"
    OFFICIALLY_SUPPORTED = "officially_supported"
    SUGGESTED_FOR_VERIFICATION = "suggested_for_verification"
    UNKNOWN = "unknown"
    NOT_REQUIRED = "not_required"


class DocumentVerificationStatus(str, Enum):
    """Lifecycle status of a citizen supporting document."""
    NOT_PROVIDED = "not_provided"
    UPLOADED = "uploaded"
    UNDER_REVIEW = "under_review"
    VERIFIED = "verified"
    REJECTED = "rejected"
    EXPIRED = "expired"
    NEEDS_REPLACEMENT = "needs_replacement"


class ChecklistEvidenceDetails(BaseModel):
    """Specific provenance details grounding a document recommendation."""
    page_number: Optional[int] = None
    detected_instruction: Optional[str] = None
    issuing_authority: Optional[str] = None
    official_source_title: Optional[str] = None
    source_url: Optional[str] = None
    section_or_rule: Optional[str] = None
    publication_date: Optional[str] = None
    last_verified_date: Optional[str] = None
    is_verified_source: bool = False
    source_verification_status: str = "unverified"  # "unverified" or "verified"


class DocumentChecklistItem(BaseModel):
    """Detailed checklist entry for an individual required or recommended supporting document."""
    checklist_id: str
    document_name: str
    document_category: str  # "academic", "identity", "reservation", "income", "domicile", "photograph", "signature", "other"
    related_field_ids: list[str] = Field(default_factory=list)
    reason: str
    requirement_classification: ChecklistRequirementClassification = ChecklistRequirementClassification.UNKNOWN
    evidence_level: ChecklistEvidenceLevel = ChecklistEvidenceLevel.LEVEL_4_INSUFFICIENT_EVIDENCE
    evidence_details: Optional[ChecklistEvidenceDetails] = None
    verification_status: DocumentVerificationStatus = DocumentVerificationStatus.NOT_PROVIDED
    uploaded_filename: Optional[str] = None
    applicant_action: str = ""
    confidence: float = 1.0
    last_updated_at: float = Field(default_factory=time.time)


class DocumentChecklistResponse(BaseModel):
    """Structured response containing applicant-specific supporting document requirements."""
    form_id: str
    filename: str
    total_documents_identified: int = 0
    explicitly_required_count: int = 0
    officially_supported_count: int = 0
    suggested_count: int = 0
    uploaded_count: int = 0
    verified_count: int = 0
    pending_action_count: int = 0
    items: list[DocumentChecklistItem] = Field(default_factory=list)


class ApplicantActionTask(BaseModel):
    """Actionable task requiring applicant attention prior to application finalization."""
    task_id: str
    task_type: str  # "provide_missing_info", "review_unconfirmed", "resolve_conflict", "upload_document", "verify_requirement"
    title: str
    explanation: str
    related_field_id: Optional[str] = None
    related_checklist_id: Optional[str] = None
    priority: str = "medium"  # "high", "medium", "low"
    status: str = "pending"   # "pending", "in_progress", "completed", "skipped"
    suggested_action: str
    reason: str
    deadline: Optional[str] = None


class ActionTasksResponse(BaseModel):
    """Response containing ordered actionable tasks for the applicant."""
    total_tasks: int = 0
    pending_tasks_count: int = 0
    completed_tasks_count: int = 0
    high_priority_count: int = 0
    tasks: list[ApplicantActionTask] = Field(default_factory=list)


class UpdateChecklistStatusRequest(BaseModel):
    """Request to update an individual document verification status."""
    checklist_id: str
    status: DocumentVerificationStatus
    uploaded_filename: Optional[str] = None
    notes: Optional[str] = None


class UpdateActionTaskStatusRequest(BaseModel):
    """Request to update applicant task status."""
    task_id: str
    status: str  # "completed", "skipped", "pending", "in_progress"
    notes: Optional[str] = None





# ---------------------------------------------------------------------------
# Phase 4: Original Form-Preserving Draft PDF Generation Models (Milestone 4.5)
# ---------------------------------------------------------------------------

class DraftPDFMode(str, Enum):
    """Rendering mode chosen by DraftPDFGeneratorService."""
    ORIGINAL_OVERLAY = "original_overlay"
    STRUCTURED_FALLBACK = "structured_fallback"


class GenerateDraftPDFRequest(BaseModel):
    """Request payload to generate a watermarked, applicant-reviewed draft PDF."""
    applicant_confirmed: bool = Field(
        default=False,
        description="Must be explicitly True confirming the applicant reviewed all included values."
    )
    confirmed_field_ids: list[str] = Field(
        default_factory=list,
        description="Field IDs explicitly confirmed by the applicant during final review."
    )
    expected_draft_hash: str = Field(
        ...,
        min_length=32,
        max_length=64,
        description="Mandatory draft revision hash captured at review time to invalidate stale confirmations."
    )
    language: str = Field(default="en", description="Language code ('en', 'hi', 'hinglish').")


class DraftPDFFieldPlacement(BaseModel):
    """Coordinate and inclusion audit record for a single field in the generated draft PDF."""
    field_id: str
    label: str
    value_masked: Optional[str] = None
    status: str  # "included", "excluded_conflict", "excluded_unconfirmed", "excluded_missing", "fallback_list"
    page_number: int = 1
    x_pt: Optional[float] = None
    y_pt: Optional[float] = None
    aligned: bool = False


class GeneratedDraftPDFMetadata(BaseModel):
    """Client-safe metadata returned after generating a session-isolated Draft PDF."""
    draft_id: str
    reference_code: str
    filename: str
    mode: DraftPDFMode
    is_aligned_with_original: bool
    alignment_note: str
    total_pages: int = 1
    page_dimensions: list[dict[str, Any]] = Field(default_factory=list)
    placed_fields_count: int = 0
    excluded_conflicts_count: int = 0
    excluded_unconfirmed_count: int = 0
    missing_mandatory_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    placements: list[DraftPDFFieldPlacement] = Field(default_factory=list)
    watermark_text: str
    generated_at: str
    download_url: str
