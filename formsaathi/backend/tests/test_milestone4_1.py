"""
Milestone 4.1 Test Suite — Form Structure Detector & Field Models.

Validates:
  1. Blank form detection.
  2. Partially completed form detection.
  3. English form templates.
  4. Hindi (Devanagari) form templates.
  5. Mixed-language / bilingual form templates.
  6. Educational tables and checkbox/radio groups.
  7. Multi-page form field provenance (page numbers & bounding boxes).
  8. Missing or generic labels (inferred fields).
  9. Low-confidence OCR flagging and manual review triggers.
  10. Duplicate field labels and unique ID generation.
  11. Unusual layout markers (*, mandatory, compulsory, अनिवार्य, optional, ऐच्छिक).
  12. Invalid, corrupted, or empty input resilience.
  13. Session-isolated form storage and API contracts.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import (
    DetectedFormField,
    DetectedFormSection,
    DetectedFormStructure,
    FormFieldType,
    OCRBoundingBox,
    OCRItem,
)
from app.services.form_structure_detector import (
    _clean_label_text,
    _detect_checkboxes_and_choices,
    _detect_existing_value,
    _detect_language,
    _detect_mandatory_and_optional,
    _detect_table_structure,
    detect_form_structure,
)


# ===========================================================================
# 1. Blank Form Template Detection
# ===========================================================================

def test_blank_form_template_detection():
    blank_lines = [
        "UPSC Civil Services Preliminary Application Form 2025",
        "1. Candidate Full Name: _______________________",
        "2. Father's Full Name: ________________________",
        "3. Date of Birth (DD/MM/YYYY): [          ]",
        "4. Gender: [ ] Male   [ ] Female   [ ] Other",
        "5. Category: General / OBC / SC / ST / EWS",
        "6. Mobile Number: _______________",
        "7. Email Address: _______________",
        "8. Permanent Address: __________________________",
        "9. Place: _______________",
        "10. Signature of Candidate: _______________",
    ]
    res = detect_form_structure(blank_lines, filename="upsc_blank_form.pdf", total_pages=1)
    assert res.is_blank_form is True
    assert res.total_fields_detected >= 8
    assert res.required_fields_count >= 0
    # Every detected field should have no existing value
    for f in res.flat_fields:
        assert f.existing_value is None, f"Expected no existing value for blank field: {f.label_clean}"


# ===========================================================================
# 2. Partially Completed Form Detection
# ===========================================================================

def test_partially_completed_form_detection():
    partially_filled_lines = [
        "National Scholarship Application Form",
        "1. Candidate Name: Amit Kumar Patel",
        "2. Father's Name: Ramesh Patel",
        "3. Date of Birth: 15/08/2003",
        "4. Mobile Number: 9876543210",
        "5. Email Address: _______________________",
        "6. Annual Family Income: ________________",
    ]
    res = detect_form_structure(partially_filled_lines, filename="partial_scholarship.pdf")
    assert res.is_blank_form is False
    # Check that existing values were parsed
    name_field = next((f for f in res.flat_fields if "name" in f.label_clean.lower()), None)
    assert name_field is not None
    assert name_field.existing_value == "Amit Kumar Patel"

    dob_field = next((f for f in res.flat_fields if "birth" in f.label_clean.lower()), None)
    assert dob_field is not None
    assert dob_field.existing_value == "15/08/2003"


# ===========================================================================
# 3. English Form Layout & Label Recognition
# ===========================================================================

def test_english_form_label_recognition():
    lines = [
        "Government of India - Staff Selection Commission",
        "Candidate's Full Name: ____________________",
        "Mother's Name: ____________________",
        "Aadhaar Number: ____________________",
        "PAN Card Number: ____________________",
        "PIN Code: ____________________",
        "District: ____________________",
        "State of Residence: ____________________",
        "Annual Family Income: ____________________",
    ]
    res = detect_form_structure(lines, filename="ssc_form.pdf")
    assert res.language_detected == "en"
    clean_labels = [f.label_clean for f in res.flat_fields]
    assert "Full Name" in clean_labels
    assert "Mother's Name" in clean_labels
    assert "Aadhaar Number" in clean_labels
    assert "PAN Number" in clean_labels
    assert "PIN Code" in clean_labels
    assert "Annual Family Income" in clean_labels


# ===========================================================================
# 4. Hindi (Devanagari) Form Layout & Label Recognition
# ===========================================================================

def test_hindi_form_label_recognition():
    lines = [
        "राजस्थान लोक सेवा आयोग, अजमेर - आवेदन पत्र",
        "1. अभ्यर्थी का पूरा नाम: ____________________",
        "2. पिता का नाम: ____________________",
        "3. जन्म तिथि: ____________________",
        "4. आरक्षण श्रेणी: ____________________",
        "5. आधार संख्या: ____________________",
        "6. मोबाइल नंबर: ____________________",
        "7. स्थायी पता: ____________________",
        "8. मूल निवास राज्य: ____________________",
        "9. अभ्यर्थी के हस्ताक्षर: ____________________",
    ]
    res = detect_form_structure(lines, filename="rpsc_hindi_form.pdf")
    assert res.language_detected == "hi"
    assert res.total_fields_detected >= 7
    # Check Hindi labels
    hi_labels = [f.label_hi for f in res.flat_fields if f.label_hi]
    assert "पूरा नाम" in hi_labels
    assert "पिता का नाम" in hi_labels
    assert "जन्म तिथि" in hi_labels
    assert "आधार संख्या" in hi_labels


# ===========================================================================
# 5. Mixed-Language / Bilingual Form Recognition
# ===========================================================================

def test_bilingual_form_recognition():
    lines = [
        "Central Armed Police Forces Application / केन्द्रीय सशस्त्र पुलिस बल आवेदन पत्र",
        "Candidate Name / अभ्यर्थी का नाम: ____________________",
        "Father's Name / पिता का नाम: ____________________",
        "Date of Birth / जन्म तिथि: ____________________",
        "Gender / लिंग: [ ] Male / पुरुष   [ ] Female / महिला",
        "Aadhaar No / आधार नंबर: ____________________",
    ]
    res = detect_form_structure(lines, filename="capf_bilingual.pdf")
    assert res.language_detected == "bilingual"
    assert res.total_fields_detected >= 5
    for f in res.flat_fields:
        assert f.label_en is not None
        assert f.label_hi is not None


# ===========================================================================
# 6. Tables & Checkbox / Option Group Detection
# ===========================================================================

def test_educational_table_detection():
    lines = [
        "Educational Qualifications Details:",
        "Exam Passed | Board / University | Passing Year | Marks Obtained | Percentage",
        "Class 10    | CBSE Board         | 2019         | 425            | 85.0%",
        "Class 12    | CBSE Board         | 2021         | 440            | 88.0%",
        "Personal Contact:",
        "Mobile Number: 9876543210",
    ]
    res = detect_form_structure(lines, filename="table_form.pdf")
    assert res.tables_detected >= 1
    table_fields = [f for f in res.flat_fields if f.field_type == FormFieldType.TABLE_CELL]
    assert len(table_fields) >= 3
    for tf in table_fields:
        assert tf.table_metadata is not None
        assert "header" in tf.table_metadata


def test_checkbox_and_radio_group_detection():
    lines = [
        "Candidate Category:",
        "Category: [ ] General   [ ] OBC   [ ] SC   [ ] ST   [ ] EWS",
        "Gender: [ ] Male   [ ] Female   [ ] Other",
        "Declaration: [ ] I hereby agree to the terms and conditions",
    ]
    res = detect_form_structure(lines, filename="choices_form.pdf")
    assert res.checkboxes_detected >= 1
    choice_fields = [f for f in res.flat_fields if f.field_type in (FormFieldType.RADIO, FormFieldType.CHECKBOX)]
    assert len(choice_fields) >= 1
    # Check that choices list is populated
    cat_field = next((f for f in choice_fields if "category" in f.label_clean.lower()), None)
    if cat_field:
        assert len(cat_field.choices) >= 2


# ===========================================================================
# 7. Multi-Page Provenance (Page Numbers & Bounding Boxes)
# ===========================================================================

def test_multipage_form_provenance():
    lines = [
        "Page 1 Header",
        "Candidate Full Name: ____________________",
        "Date of Birth: ____________________",
        "Page 2 Header",
        "Permanent Address: ____________________",
        "Board Roll Number: ____________________",
    ]
    page_numbers = [1, 1, 1, 2, 2, 2]
    mock_ocr_items = [
        OCRItem(text="Candidate Full Name", confidence=0.98, bbox=OCRBoundingBox(polygon=[[10,10],[100,10],[100,30],[10,30]], x=10, y=10, width=90, height=20), page_number=1),
        OCRItem(text="Permanent Address", confidence=0.92, bbox=OCRBoundingBox(polygon=[[15,50],[120,50],[120,70],[15,70]], x=15, y=50, width=105, height=20), page_number=2),
    ]

    res = detect_form_structure(
        lines=lines,
        filename="multipage_form.pdf",
        page_numbers=page_numbers,
        ocr_items=mock_ocr_items,
        total_pages=2,
    )
    assert res.total_pages == 2
    p1_fields = [f for f in res.flat_fields if f.page_number == 1]
    p2_fields = [f for f in res.flat_fields if f.page_number == 2]
    assert len(p1_fields) >= 1
    assert len(p2_fields) >= 1

    # Check bounding box attachment
    name_field = next((f for f in p1_fields if "name" in f.label_clean.lower()), None)
    assert name_field is not None
    assert name_field.bbox is not None
    assert name_field.bbox.x == 10
    assert name_field.ocr_confidence == 0.98


# ===========================================================================
# 8. Missing / Generic Labels (Inferred Fields)
# ===========================================================================

def test_generic_and_inferred_labels():
    lines = [
        "Miscellaneous Information:",
        "Reference Number: ____________________",
        "Special Category Code: ____________________",
    ]
    res = detect_form_structure(lines, filename="misc_form.pdf")
    inferred_fields = [f for f in res.flat_fields if f.is_inferred]
    assert len(inferred_fields) >= 1
    for inf in inferred_fields:
        assert inf.requires_review is True
        assert inf.review_reason is not None


# ===========================================================================
# 9. Low-Confidence OCR Flagging & Manual Review Trigger
# ===========================================================================

def test_low_confidence_ocr_flagging():
    lines = [
        "Candidate Full Name: ____________________",
    ]
    page_numbers = [1]
    low_conf_items = [
        OCRItem(text="Candidate Full Name", confidence=0.45, bbox=OCRBoundingBox(polygon=[[0,0],[10,0],[10,10],[0,10]], x=0, y=0, width=10, height=10), page_number=1)
    ]
    res = detect_form_structure(
        lines=lines,
        filename="blurred_form.jpg",
        page_numbers=page_numbers,
        ocr_items=low_conf_items,
    )
    name_field = res.flat_fields[0]
    assert name_field.ocr_confidence == 0.45
    assert name_field.requires_review is True
    assert "confidence" in name_field.review_reason.lower()


# ===========================================================================
# 10. Duplicate Field Labels & Unique ID Generation
# ===========================================================================

def test_duplicate_field_labels():
    lines = [
        "1. State: ____________________",
        "2. State: ____________________",
    ]
    res = detect_form_structure(lines, filename="dup_labels.pdf")
    assert len(res.flat_fields) == 2
    # Field IDs must be strictly unique
    field_ids = [f.field_id for f in res.flat_fields]
    assert len(field_ids) == len(set(field_ids))
    # Second duplicate should have slightly adjusted detection confidence
    assert res.flat_fields[1].detection_confidence < res.flat_fields[0].detection_confidence


# ===========================================================================
# 11. Unusual Layout & Mandatory / Optional Markers
# ===========================================================================

@pytest.mark.parametrize("line, expected_req, expected_opt, expected_source", [
    ("Candidate Name*: ____________________", True, False, "explicit_asterisk"),
    ("* Father's Name: ____________________", True, False, "explicit_asterisk"),
    ("Email Address (Mandatory): ____________________", True, False, "explicit_text"),
    ("Mobile Number (Compulsory): ____________________", True, False, "explicit_text"),
    ("आधार संख्या (अनिवार्य): ____________________", True, False, "explicit_text"),
    ("Landline Number (Optional): ____________________", False, True, "explicit_text"),
    ("वैकल्पिक दूरभाष (ऐच्छिक): ____________________", False, True, "explicit_text"),
    ("Permanent Address: ____________________", False, False, "default"),
])
def test_unusual_mandatory_optional_markers(line, expected_req, expected_opt, expected_source):
    is_req, is_opt, src = _detect_mandatory_and_optional(line)
    assert is_req == expected_req
    assert is_opt == expected_opt
    assert src == expected_source


# ===========================================================================
# 12. Invalid, Corrupted & Empty Input Resilience
# ===========================================================================

def test_empty_and_corrupted_lines_resilience():
    empty_res = detect_form_structure([], filename="empty.pdf")
    assert empty_res.total_fields_detected == 0
    assert "Empty" in empty_res.summary

    garbage_res = detect_form_structure(["   ", "\n", "---", "..."], filename="garbage.pdf")
    assert garbage_res.total_fields_detected == 0


# ===========================================================================
# 13. API Endpoint Contracts & Session Isolation
# ===========================================================================

def test_detect_structure_api_endpoint():
    client = TestClient(app)
    payload = {
        "lines": [
            "Application for Technical Trainee 2026",
            "1. Candidate Name*: ____________________",
            "2. Date of Birth (Mandatory): ____________________",
            "3. Mobile Number: ____________________",
            "4. Alternate Contact (Optional): ____________________",
        ],
        "filename": "trainee_form.pdf",
    }
    resp = client.post("/api/forms/detect-structure", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert "session_id" in data
    assert data["form"]["total_fields_detected"] >= 3
    assert data["form"]["required_fields_count"] >= 2
    assert data["form"]["optional_fields_count"] >= 1

    # Verify session GET endpoint returns the detected form
    cookie = resp.cookies.get("session_id")
    get_resp = client.get("/api/forms/detected", cookies={"session_id": cookie})
    assert get_resp.status_code == 200
    get_data = get_resp.json()
    assert get_data["has_form"] is True
    assert get_data["form"]["filename"] == "trainee_form.pdf"


def test_session_isolated_form_storage():
    client_a = TestClient(app)
    client_b = TestClient(app)

    # Client A detects a form
    resp_a = client_a.post("/api/forms/detect-structure", json={
        "lines": ["Form A", "Candidate Name: ____________________"],
        "filename": "form_a.pdf"
    })
    assert resp_a.status_code == 200

    # Client B queries their detected form -> should be None
    resp_b = client_b.get("/api/forms/detected")
    assert resp_b.status_code == 200
    assert resp_b.json()["has_form"] is False

    # Client A queries their detected form -> should be present
    sid_a = resp_a.cookies.get("session_id")
    resp_a_get = client_a.get("/api/forms/detected", cookies={"session_id": sid_a})
    assert resp_a_get.status_code == 200
    assert resp_a_get.json()["has_form"] is True
    assert resp_a_get.json()["form"]["filename"] == "form_a.pdf"
