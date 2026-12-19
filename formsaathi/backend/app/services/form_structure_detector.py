"""
Form Structure Detection Service for FormSaathi AI (Phase 4 — Milestone 4.1).

Intelligently analyzes blank, template, and partially completed application forms
(in PDF or image format), detecting:
  1. English and Hindi form labels and input fields.
  2. Explicitly marked mandatory (*) and optional fields.
  3. Form sections and layout structures.
  4. Checkboxes, radio option groups, and educational table rows.
  5. Pre-filled values in partially completed forms.
  6. Provenance (page numbers, bounding boxes, OCR confidence).
"""

import re
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models import (
    DetectedFormField,
    DetectedFormSection,
    DetectedFormStructure,
    DocumentOCRResult,
    FormFieldType,
    OCRBoundingBox,
    OCRItem,
)
from app.services.section_understanding import FormSectionType, SECTION_METADATA

# ---------------------------------------------------------------------------
# Label Dictionaries (English & Hindi)
# ---------------------------------------------------------------------------

KNOWN_FIELD_DEFINITIONS: List[Dict[str, Any]] = [
    # Personal Information
    {
        "canonical_key": "personal.full_name",
        "label_en": "Full Name",
        "label_hi": "पूरा नाम",
        "field_type": FormFieldType.TEXT,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"candidate('s)?\s*(full\s*)?name",
            r"applicant('s)?\s*(full\s*)?name",
            r"full\s*name\s*(of\s*candidate)?",
            r"first\s*name",
            r"(?<!father's )(?<!father )(?<!mother's )(?<!mother )(?<!guardian's )\bname\s*(in\s*block\s*letters)?",
        ],
        "hi_patterns": [
            r"अभ्यर्थी\s*का\s*(पूरा\s*)?नाम",
            r"विद्यार्थी\s*का\s*(पूरा\s*)?नाम",
            r"आवेदक\s*का\s*(पूरा\s*)?नाम",
            r"उम्मीदवार\s*का\s*(पूरा\s*)?नाम",
            r"छात्र\s*का\s*नाम",
            r"(?<!पिता का )(?<!माता का )पूरा\s*नाम",
        ],
    },
    {
        "canonical_key": "personal.father_name",
        "label_en": "Father's Name",
        "label_hi": "पिता का नाम",
        "field_type": FormFieldType.TEXT,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"father('s)?\s*name",
            r"guardian('s)?\s*name",
            r"father\s*/\s*guardian('s)?\s*name",
        ],
        "hi_patterns": [
            r"पिता\s*का\s*नाम",
            r"अभिभावक\s*का\s*नाम",
            r"पिता\s*/\s*अभिभावक\s*का\s*नाम",
        ],
    },
    {
        "canonical_key": "personal.mother_name",
        "label_en": "Mother's Name",
        "label_hi": "माता का नाम",
        "field_type": FormFieldType.TEXT,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"mother('s)?\s*name",
        ],
        "hi_patterns": [
            r"माता\s*का\s*नाम",
        ],
    },
    {
        "canonical_key": "personal.date_of_birth",
        "label_en": "Date of Birth",
        "label_hi": "जन्म तिथि",
        "field_type": FormFieldType.DATE,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"date\s*of\s*birth",
            r"\bdob\b",
            r"birth\s*date",
            r"age\s*as\s*on",
        ],
        "hi_patterns": [
            r"जन्म\s*तिथि",
            r"जन्म\s*तारीख",
            r"जन्मतिथि",
        ],
    },
    {
        "canonical_key": "personal.gender",
        "label_en": "Gender",
        "label_hi": "लिंग",
        "field_type": FormFieldType.RADIO,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "choices": ["Male", "Female", "Other"],
        "en_patterns": [
            r"\bgender\b",
            r"\bsex\b",
        ],
        "hi_patterns": [
            r"\bलिंग\b",
        ],
    },
    {
        "canonical_key": "personal.category",
        "label_en": "Category / Caste",
        "label_hi": "आरक्षण श्रेणी / वर्ग",
        "field_type": FormFieldType.RADIO,
        "section_type": "reservation_category",
        "section_title": "Category and Reservation Details",
        "choices": ["General", "OBC", "SC", "ST", "EWS"],
        "en_patterns": [
            r"social\s*category",
            r"reservation\s*category",
            r"\bcategory\b",
            r"\bcaste\b",
            r"\bcommunity\b",
        ],
        "hi_patterns": [
            r"आरक्षण\s*श्रेणी",
            r"सामाजिक\s*वर्ग",
            r"\bवर्ग\b",
            r"\bजाति\b",
        ],
    },
    {
        "canonical_key": "personal.nationality",
        "label_en": "Nationality",
        "label_hi": "राष्ट्रीयता",
        "field_type": FormFieldType.TEXT,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"\bnationality\b",
            r"\bcitizenship\b",
        ],
        "hi_patterns": [
            r"\bराष्ट्रीयता\b",
            r"\bनागरिकता\b",
        ],
    },
    # Contact Information
    {
        "canonical_key": "personal.phone",
        "label_en": "Mobile Number",
        "label_hi": "मोबाइल नंबर",
        "field_type": FormFieldType.NUMBER,
        "section_type": "contact_information",
        "section_title": "Contact Information",
        "en_patterns": [
            r"mobile\s*(number|no\.?)?",
            r"phone\s*(number|no\.?)?",
            r"contact\s*(number|no\.?)?",
            r"telephone\s*(no\.?)?",
        ],
        "hi_patterns": [
            r"मोबाइल\s*(नंबर|क्रमांक)?",
            r"दूरभाष\s*(नंबर)?",
            r"संपर्क\s*नंबर",
        ],
    },
    {
        "canonical_key": "personal.email",
        "label_en": "Email Address",
        "label_hi": "ईमेल आईडी",
        "field_type": FormFieldType.TEXT,
        "section_type": "contact_information",
        "section_title": "Contact Information",
        "en_patterns": [
            r"e-?mail\s*(address|id)?",
        ],
        "hi_patterns": [
            r"ई-?मेल\s*(पता|आईडी)?",
        ],
    },
    {
        "canonical_key": "address.house_street",
        "label_en": "Permanent Address",
        "label_hi": "स्थायी पता",
        "field_type": FormFieldType.ADDRESS,
        "section_type": "contact_information",
        "section_title": "Contact Information",
        "en_patterns": [
            r"permanent\s*address",
            r"correspondence\s*address",
            r"postal\s*address",
            r"residential\s*address",
            r"house\s*no\.?\s*/?\s*street",
        ],
        "hi_patterns": [
            r"स्थायी\s*पता",
            r"पत्राचार\s*का\s*पता",
            r"वर्तमान\s*पता",
            r"निवास\s*पता",
        ],
    },
    {
        "canonical_key": "address.district",
        "label_en": "District",
        "label_hi": "जिला",
        "field_type": FormFieldType.TEXT,
        "section_type": "contact_information",
        "section_title": "Contact Information",
        "en_patterns": [
            r"\bdistrict\b",
        ],
        "hi_patterns": [
            r"\bजिला\b",
        ],
    },
    {
        "canonical_key": "address.state",
        "label_en": "State",
        "label_hi": "राज्य",
        "field_type": FormFieldType.TEXT,
        "section_type": "contact_information",
        "section_title": "Contact Information",
        "en_patterns": [
            r"\bstate\b",
            r"state\s*of\s*residence",
        ],
        "hi_patterns": [
            r"\bराज्य\b",
            r"मूल\s*राज्य",
        ],
    },
    {
        "canonical_key": "address.pincode",
        "label_en": "PIN Code",
        "label_hi": "पिन कोड",
        "field_type": FormFieldType.NUMBER,
        "section_type": "contact_information",
        "section_title": "Contact Information",
        "en_patterns": [
            r"pin\s*code",
            r"\bpincode\b",
            r"postal\s*code",
            r"\bpin\b",
        ],
        "hi_patterns": [
            r"पिन\s*कोड",
            r"डाक\s*पिन",
        ],
    },
    # Identity Numbers
    {
        "canonical_key": "identity.aadhaar_number",
        "label_en": "Aadhaar Number",
        "label_hi": "आधार संख्या",
        "field_type": FormFieldType.NUMBER,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"aadhaar\s*(number|no\.?|card)?",
            r"uidai\s*(no\.?)?",
            r"aadhar\s*(number|no\.?)?",
        ],
        "hi_patterns": [
            r"आधार\s*(नंबर|संख्या|क्रमांक)?",
            r"आधार\s*कार्ड\s*संख्या",
        ],
    },
    {
        "canonical_key": "identity.pan_number",
        "label_en": "PAN Number",
        "label_hi": "पैन कार्ड संख्या",
        "field_type": FormFieldType.TEXT,
        "section_type": "personal_information",
        "section_title": "Personal Information",
        "en_patterns": [
            r"pan\s*(number|no\.?|card)?",
        ],
        "hi_patterns": [
            r"पैन\s*(नंबर|कार्ड|संख्या)?",
        ],
    },
    # Academic Qualifications
    {
        "canonical_key": "academic.roll_number",
        "label_en": "Board Roll Number",
        "label_hi": "अनुक्रमांक / रोल नंबर",
        "field_type": FormFieldType.TEXT,
        "section_type": "educational_qualifications",
        "section_title": "Educational Qualifications",
        "en_patterns": [
            r"roll\s*(number|no\.?)",
            r"examination\s*roll\s*no",
            r"matriculation\s*roll\s*no",
        ],
        "hi_patterns": [
            r"\bअनुक्रमांक\b",
            r"रोल\s*(नंबर)?",
            r"परीक्षा\s*अनुक्रमांक",
        ],
    },
    {
        "canonical_key": "academic.board_or_university",
        "label_en": "Board / University",
        "label_hi": "बोर्ड / विश्वविद्यालय",
        "field_type": FormFieldType.TEXT,
        "section_type": "educational_qualifications",
        "section_title": "Educational Qualifications",
        "en_patterns": [
            r"board\s*(name)?",
            r"university\s*(name)?",
            r"board\s*/\s*university",
            r"name\s*of\s*board",
        ],
        "hi_patterns": [
            r"बोर्ड\s*का\s*नाम",
            r"विश्वविद्यालय\s*का\s*नाम",
            r"बोर्ड\s*/\s*विश्वविद्यालय",
        ],
    },
    {
        "canonical_key": "academic.passing_year",
        "label_en": "Year of Passing",
        "label_hi": "उत्तीर्ण वर्ष",
        "field_type": FormFieldType.NUMBER,
        "section_type": "educational_qualifications",
        "section_title": "Educational Qualifications",
        "en_patterns": [
            r"year\s*of\s*passing",
            r"passing\s*year",
            r"year\s*of\s*exam",
        ],
        "hi_patterns": [
            r"उत्तीर्ण\s*वर्ष",
            r"पास\s*होने\s*का\s*वर्ष",
        ],
    },
    {
        "canonical_key": "academic.percentage",
        "label_en": "Percentage / CGPA",
        "label_hi": "प्राप्तांक प्रतिशत / सीजीपीए",
        "field_type": FormFieldType.NUMBER,
        "section_type": "educational_qualifications",
        "section_title": "Educational Qualifications",
        "en_patterns": [
            r"\bpercentage\b",
            r"\bcgpa\b",
            r"marks\s*obtained\s*(%)?",
            r"%(\s*of)?\s*marks",
            r"\bgrade\b",
        ],
        "hi_patterns": [
            r"प्राप्तांक\s*प्रतिशत",
            r"\bप्रतिशत\b",
            r"\bपूर्णांक\b",
            r"\bप्राप्तांक\b",
        ],
    },
    # Income Information
    {
        "canonical_key": "income.annual_income",
        "label_en": "Annual Family Income",
        "label_hi": "पारिवारिक वार्षिक आय",
        "field_type": FormFieldType.NUMBER,
        "section_type": "income_information",
        "section_title": "Income Information",
        "en_patterns": [
            r"annual\s*(family\s*)?income",
            r"gross\s*annual\s*income",
            r"household\s*income",
            r"family\s*income",
        ],
        "hi_patterns": [
            r"पारिवारिक\s*(वार्षिक\s*)?आय",
            r"वार्षिक\s*आय",
            r"सकल\s*वार्षिक\s*आय",
            r"कुल\s*आय",
        ],
    },
    # Domicile & Residence
    {
        "canonical_key": "domicile.state",
        "label_en": "Domicile State",
        "label_hi": "मूल निवास राज्य",
        "field_type": FormFieldType.TEXT,
        "section_type": "domicile_residence",
        "section_title": "Domicile and Residence Details",
        "en_patterns": [
            r"domicile\s*state",
            r"state\s*of\s*eligibility",
            r"bonafide\s*state",
            r"domicile\s*certificate\s*no",
        ],
        "hi_patterns": [
            r"मूल\s*निवास\s*राज्य",
            r"अधिवास\s*राज्य",
            r"स्थायी\s*निवास\s*प्रमाण\s*पत्र",
        ],
    },
    # Declaration & Signatures
    {
        "canonical_key": "declaration.signature",
        "label_en": "Signature of Applicant",
        "label_hi": "अभ्यर्थी के हस्ताक्षर",
        "field_type": FormFieldType.SIGNATURE,
        "section_type": "declaration_consent",
        "section_title": "Declaration and Consent",
        "en_patterns": [
            r"signature\s*of\s*(the\s*)?(applicant|candidate)",
            r"candidate('s)?\s*signature",
            r"thumb\s*impression",
        ],
        "hi_patterns": [
            r"अभ्यर्थी\s*के\s*हस्ताक्षर",
            r"आवेदक\s*के\s*हस्ताक्षर",
            r"\bहस्ताक्षर\b",
        ],
    },
    {
        "canonical_key": "declaration.place",
        "label_en": "Place",
        "label_hi": "स्थान",
        "field_type": FormFieldType.TEXT,
        "section_type": "declaration_consent",
        "section_title": "Declaration and Consent",
        "en_patterns": [
            r"\bplace\s*:",
            r"\bplace\b",
        ],
        "hi_patterns": [
            r"\bस्थान\s*:",
            r"\bस्थान\b",
        ],
    },
    {
        "canonical_key": "declaration.date",
        "label_en": "Date",
        "label_hi": "दिनांक",
        "field_type": FormFieldType.DATE,
        "section_type": "declaration_consent",
        "section_title": "Declaration and Consent",
        "en_patterns": [
            r"\bdate\s*:",
            r"date\s*of\s*application",
        ],
        "hi_patterns": [
            r"\bदिनांक\s*:",
            r"\bतारीख\s*:",
        ],
    },
]


# ---------------------------------------------------------------------------
# Helper Inspection Functions
# ---------------------------------------------------------------------------

def _detect_mandatory_and_optional(text: str) -> Tuple[bool, bool, str]:
    """
    Detect if text explicitly marks a field as mandatory or optional.
    Returns (is_required, is_optional, requirement_source).
    """
    text_lower = text.lower()

    # Explicit mandatory text
    if re.search(r"\(mandatory\)|\[mandatory\]|\(compulsory\)|\[compulsory\]|\(अनिवार्य\)|\[अनिवार्य\]|अनिवार्य\s*है", text_lower):
        return True, False, "explicit_text"

    # Explicit asterisk marker
    # Matches '*' before or after label (e.g. "Name*", "*Name", "Name *:", "Name (*)")
    if "*" in text or "★" in text:
        return True, False, "explicit_asterisk"

    # Explicit optional text
    if re.search(r"\(optional\)|\[optional\]|\(ऐच्छिक\)|\[ऐच्छिक\]|\(वैकल्पिक\)|\[वैकल्पिक\]", text_lower):
        return False, True, "explicit_text"

    return False, False, "default"


def _clean_label_text(text: str) -> str:
    """Strip leading numbering (1., 2(a)), trailing punctuation, and mandatory markers."""
    cleaned = re.sub(r"^\s*(\d+[\.\)]|[a-zA-Z][\.\)]|\([a-zA-Z0-9]+\))\s*", "", text)
    cleaned = re.sub(r"[\*★]", "", cleaned)
    cleaned = re.sub(r"\((mandatory|compulsory|optional|अनिवार्य|ऐच्छिक|वैकल्पिक)\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[:\.\-_]+$", "", cleaned).strip()
    return cleaned


def _detect_existing_value(raw_line: str) -> Optional[str]:
    """
    Extract pre-filled value if line contains a label followed by a value.
    Filters out blank underlines like '_______', empty brackets '[   ]',
    and option choice prompts like 'General / OBC / SC / ST'.
    """
    parts = re.split(r"[:\-–]\s*", raw_line, maxsplit=1)
    if len(parts) == 2:
        val = parts[1].strip()
        # Filter out option choices or placeholders
        if "/" in val and any(c in val.lower() for c in ["general", "obc", "sc", "st", "ews", "male", "female", "other"]):
            return None
        if "[" in val and "]" in val and re.search(r"\[\s*\]", val):
            return None
        # Check if value is not an empty underline or placeholder
        if val and not re.fullmatch(r"[_.\-\s\[\]\(\)]+", val):
            if len(val) > 1 and not val.lower().startswith("mandatory") and not val.lower().startswith("optional"):
                return val
    return None


def _detect_language(text: str) -> str:
    """Detect whether text is predominantly English, Hindi, or Bilingual."""
    devanagari_count = len(re.findall(r"[\u0900-\u097F]", text))
    latin_count = len(re.findall(r"[A-Za-z]", text))

    if devanagari_count > 0 and latin_count > 0:
        return "bilingual"
    elif devanagari_count > latin_count:
        return "hi"
    return "en"


def _detect_checkboxes_and_choices(line: str) -> Tuple[bool, List[str]]:
    """Detect checkboxes or multiple choice patterns like '[ ] Male  [ ] Female'."""
    choices: List[str] = []
    # Pattern for brackets or squares followed by text
    bracket_matches = re.findall(r"[\[\(\☐\☑\✓\✔]\s*[xX✓✔]?\s*[\]\)]\s*([A-Za-z\u0900-\u097F]+)", line)
    if bracket_matches and len(bracket_matches) >= 2:
        return True, [c.strip() for c in bracket_matches]

    # Slash-separated choices: e.g. "Male / Female / Other" or "पुरुष / महिला"
    if "/" in line:
        parts = [p.strip() for p in line.split("/") if len(p.strip()) > 1]
        if 2 <= len(parts) <= 5:
            # Check if parts look like choices
            if any(p.lower() in ["male", "female", "other", "yes", "no", "पुरुष", "महिला", "हाँ", "नहीं"] for p in parts):
                return True, parts

    return False, []


def _detect_table_structure(lines: List[str], start_idx: int) -> Tuple[bool, int, List[str]]:
    """
    Detect whether a cluster of lines forms an educational or marks table.
    Returns (is_table, end_idx, detected_headers).
    """
    table_keywords = [
        "exam", "board", "university", "passing year", "roll no", "marks", "percentage",
        "परीक्षा", "बोर्ड", "उत्तीर्ण वर्ष", "रोल नंबर", "प्राप्तांक", "प्रतिशत"
    ]
    if start_idx >= len(lines):
        return False, start_idx, []

    line = lines[start_idx].lower()
    matches = [kw for kw in table_keywords if kw in line]
    if len(matches) >= 3:
        # Detected table header line!
        headers = [h.strip() for h in re.split(r"[\t|;,]+|\s{2,}", lines[start_idx]) if h.strip()]
        # Check subsequent rows
        curr = start_idx + 1
        while curr < len(lines):
            row_text = lines[curr]
            # If line is another table row (contains numbers/subjects)
            if re.search(r"\d{4}|\d{2,3}%|\b10th\b|\b12th\b|class\s*10|secondary", row_text.lower()):
                curr += 1
            else:
                break
        return True, curr, headers

    return False, start_idx, []


# ---------------------------------------------------------------------------
# Core Form Structure Detector Engine
# ---------------------------------------------------------------------------

def detect_form_structure(
    lines: List[str],
    filename: str = "form_template.pdf",
    page_numbers: Optional[List[int]] = None,
    ocr_items: Optional[List[OCRItem]] = None,
    total_pages: int = 1,
) -> DetectedFormStructure:
    """
    Detects the full structural layout of a blank or partially completed form template.
    Parses field labels, widget types, required/optional indicators, choices, and sections.
    """
    form_id = f"form_{uuid.uuid4().hex[:12]}"
    if not lines:
        return DetectedFormStructure(
            form_id=form_id,
            filename=filename,
            total_pages=total_pages,
            summary="Empty form document: No lines detected to analyze.",
        )

    all_text = " ".join(lines)
    language_detected = _detect_language(all_text)

    flat_fields: List[DetectedFormField] = []
    seen_labels: Set[str] = set()
    tables_count = 0
    checkboxes_count = 0
    is_partially_completed = False

    i = 0
    total_lines = len(lines)

    while i < total_lines:
        line = lines[i].strip()
        if not line or len(line) < 2:
            i += 1
            continue

        page_num = page_numbers[i] if page_numbers and i < len(page_numbers) else 1

        # 1. Check for Table Structures
        is_table, table_end, table_headers = _detect_table_structure(lines, i)
        if is_table:
            tables_count += 1
            # Add table field for each header
            for col_idx, header in enumerate(table_headers):
                field_id = f"fld_p{page_num}_{len(flat_fields)+1:03d}"
                flat_fields.append(
                    DetectedFormField(
                        field_id=field_id,
                        label_raw=f"Table Column: {header}",
                        label_clean=header,
                        label_en=header,
                        field_type=FormFieldType.TABLE_CELL,
                        section_type="educational_qualifications",
                        section_title="Educational Qualifications",
                        is_required=True,
                        requirement_source="inferred",
                        page_number=page_num,
                        detection_confidence=0.90,
                        table_metadata={"row": 0, "col": col_idx, "header": header},
                    )
                )
            i = table_end
            continue

        # 2. Check for Checkbox / Choice groups
        has_checkboxes, detected_choices = _detect_checkboxes_and_choices(line)
        if has_checkboxes:
            checkboxes_count += 1

        # 3. Match against known Indian Form Field Definitions
        matched_def: Optional[Dict[str, Any]] = None
        best_match_len = 0
        line_lower = line.lower()

        for field_def in KNOWN_FIELD_DEFINITIONS:
            # Prevent generic full_name match if father/mother/guardian is present in line
            if field_def["canonical_key"] == "personal.full_name":
                if any(w in line_lower for w in ["father", "mother", "guardian", "पिता", "माता", "अभिभावक"]):
                    continue

            # Check English regex patterns
            for pattern in field_def.get("en_patterns", []):
                if re.search(pattern, line_lower):
                    if len(pattern) > best_match_len:
                        matched_def = field_def
                        best_match_len = len(pattern)

            # Check Hindi regex patterns
            for pattern in field_def.get("hi_patterns", []):
                if re.search(pattern, line):
                    if len(pattern) > best_match_len:
                        matched_def = field_def
                        best_match_len = len(pattern)

        # 4. Mandatory / Optional Detection
        is_req, is_opt, req_src = _detect_mandatory_and_optional(line)

        # 5. Existing Pre-filled Value Detection
        existing_val = _detect_existing_value(line)
        if existing_val:
            is_partially_completed = True

        # 6. Build DetectedFormField
        if matched_def:
            clean_lbl = _clean_label_text(matched_def["label_en"])
            field_id = f"fld_p{page_num}_{len(flat_fields)+1:03d}"

            # Distinct field detection confidence (not OCR confidence)
            # High confidence if explicit pattern and colon match
            det_confidence = 0.95 if (":" in line or "-" in line or is_req or is_opt) else 0.85
            if clean_lbl in seen_labels:
                det_confidence *= 0.80  # slightly lower confidence for duplicate labels

            seen_labels.add(clean_lbl)

            # Determine field type: override with choices if present
            f_type = matched_def["field_type"]
            f_choices = matched_def.get("choices", [])
            if has_checkboxes and detected_choices:
                f_choices = detected_choices
                f_type = FormFieldType.RADIO if len(f_choices) <= 3 else FormFieldType.CHECKBOX

            # Lookup OCR bounding box if available
            f_bbox: Optional[OCRBoundingBox] = None
            f_ocr_conf = 1.0
            if ocr_items:
                for item in ocr_items:
                    if item.page_number == page_num and any(w.lower() in item.text.lower() for w in clean_lbl.split()):
                        f_bbox = item.bbox
                        f_ocr_conf = item.confidence
                        break

            requires_rev = det_confidence < 0.60 or f_ocr_conf < 0.60
            rev_reason = None
            if requires_rev:
                rev_reason = "Low OCR or detection confidence on form label"

            flat_fields.append(
                DetectedFormField(
                    field_id=field_id,
                    label_raw=line,
                    label_clean=clean_lbl,
                    label_en=matched_def.get("label_en"),
                    label_hi=matched_def.get("label_hi"),
                    field_type=f_type,
                    section_type=matched_def.get("section_type", "personal_information"),
                    section_title=matched_def.get("section_title", "Personal Information"),
                    is_required=is_req,
                    is_optional=is_opt,
                    requirement_source=req_src,
                    existing_value=existing_val,
                    suggested_profile_key=matched_def.get("canonical_key"),
                    page_number=page_num,
                    bbox=f_bbox,
                    ocr_confidence=round(f_ocr_conf, 2),
                    detection_confidence=round(det_confidence, 2),
                    is_inferred=False,
                    requires_review=requires_rev,
                    review_reason=rev_reason,
                    choices=f_choices,
                )
            )
        elif (":" in line or "_" in line or is_req) and len(line) <= 80:
            # Generic/Unknown Detected Field (Do NOT invent labels, take clean literal line)
            clean_lbl = _clean_label_text(line)
            if clean_lbl and len(clean_lbl) > 2:
                field_id = f"fld_p{page_num}_{len(flat_fields)+1:03d}"
                flat_fields.append(
                    DetectedFormField(
                        field_id=field_id,
                        label_raw=line,
                        label_clean=clean_lbl,
                        label_en=clean_lbl,
                        field_type=FormFieldType.TEXT,
                        section_type="personal_information",
                        section_title="General Details",
                        is_required=is_req,
                        is_optional=is_opt,
                        requirement_source=req_src,
                        existing_value=existing_val,
                        suggested_profile_key=None,
                        page_number=page_num,
                        ocr_confidence=0.85,
                        detection_confidence=0.70,
                        is_inferred=True,
                        requires_review=True,
                        review_reason="Generic unclassified form label",
                    )
                )

        i += 1

    # 7. Group Flat Fields into Structured Form Sections
    section_map: Dict[str, List[DetectedFormField]] = {}
    for fld in flat_fields:
        section_map.setdefault(fld.section_type, []).append(fld)

    structured_sections: List[DetectedFormSection] = []
    for sec_type, sec_fields in section_map.items():
        sec_meta = SECTION_METADATA.get(FormSectionType(sec_type), {}) if sec_type in [e.value for e in FormSectionType] else {}
        title_en = sec_meta.get("title_en", sec_fields[0].section_title)
        title_hi = sec_meta.get("title_hi", "")
        structured_sections.append(
            DetectedFormSection(
                section_id=f"sec_{sec_type}",
                section_type=sec_type,
                title_en=title_en,
                title_hi=title_hi,
                page_number=sec_fields[0].page_number,
                fields=sec_fields,
                confidence=round(sum(f.detection_confidence for f in sec_fields) / len(sec_fields), 2),
            )
        )

    # 8. Compute Counts & Summary
    required_count = sum(1 for f in flat_fields if f.is_required)
    optional_count = sum(1 for f in flat_fields if f.is_optional)
    uncertain_count = sum(1 for f in flat_fields if f.requires_review)

    summary = (
        f"Analyzed {total_pages}-page {language_detected.upper()} form template. "
        f"Detected {len(flat_fields)} fields ({required_count} required, {optional_count} optional) "
        f"across {len(structured_sections)} sections. "
        f"Form status: {'Partially Completed' if is_partially_completed else 'Blank Template'}."
    )

    return DetectedFormStructure(
        form_id=form_id,
        filename=filename,
        total_pages=total_pages,
        language_detected=language_detected,
        is_blank_form=not is_partially_completed,
        total_fields_detected=len(flat_fields),
        required_fields_count=required_count,
        optional_fields_count=optional_count,
        uncertain_fields_count=uncertain_count,
        sections=structured_sections,
        flat_fields=flat_fields,
        tables_detected=tables_count,
        checkboxes_detected=checkboxes_count,
        summary=summary,
    )


def analyze_form_document(
    file_bytes: bytes,
    filename: str = "application_form.pdf"
) -> DetectedFormStructure:
    """
    High-level entrypoint: ingests raw PDF or image bytes, runs OpenCV & EasyOCR,
    and returns a structured DetectedFormStructure.
    """
    from app.services.ocr_service import process_document_ocr

    # Run complete document OCR pipeline (supports single/multi-page PDFs and images)
    ocr_result: DocumentOCRResult = process_document_ocr(file_bytes, filename)

    # Extract all lines with page number attribution
    flat_lines: List[str] = []
    page_numbers: List[int] = []
    all_ocr_items: List[OCRItem] = []

    page_ocr_meta: Dict[int, Dict[str, Any]] = {}
    for page in ocr_result.pages:
        for line in page.raw_lines:
            flat_lines.append(line)
            page_numbers.append(page.page_number)
        all_ocr_items.extend(page.items)
        page_ocr_meta[page.page_number] = {
            "ocr_width": page.dimensions[0],
            "ocr_height": page.dimensions[1],
            "original_width": page.original_dimensions[0],
            "original_height": page.original_dimensions[1],
            "skew_angle_deg": page.skew_angle_deg,
            "rotation": page.rotation,
        }

    detected = detect_form_structure(
        lines=flat_lines,
        filename=filename,
        page_numbers=page_numbers,
        ocr_items=all_ocr_items,
        total_pages=ocr_result.total_pages,
    )
    detected.page_ocr_meta = page_ocr_meta
    return detected
