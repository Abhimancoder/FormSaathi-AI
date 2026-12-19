"""
FormSaathi AI — Milestone 4.2 Test Suite
========================================
Comprehensive automated tests for Smart Profile-to-Form Mapping,
Source Provenance, Conflict Detection, Locked-Field Protection,
Aadhaar Masking, and Session Isolation.
"""

import pytest
from starlette.testclient import TestClient

from app.main import app
from app.models import (
    ApplicantProfile,
    DetectedFormField,
    DetectedFormSection,
    DetectedFormStructure,
    DraftFieldStatus,
    FormFieldType,
    UpdateDraftFieldRequest,
)
from app.services.form_filler_service import (
    FormFillerService,
    are_values_equivalent,
    mask_aadhaar_value,
    normalize_date_for_comparison,
    normalize_phone_for_comparison,
    normalize_string_value,
)
from app.services.profile_service import session_store


@pytest.fixture(autouse=True)
def clean_sessions():
    """Ensure session store is clean before and after each test."""
    with session_store._lock:
        session_store._sessions.clear()
    yield
    with session_store._lock:
        session_store._sessions.clear()


def _build_synthetic_detected_form() -> DetectedFormStructure:
    """Helper to build a realistic detected form structure for tests."""
    f1 = DetectedFormField(
        field_id="fld_p1_001",
        label_raw="Full Name*:",
        label_clean="Full Name",
        label_en="Full Name",
        label_hi="पूरा नाम",
        field_type=FormFieldType.TEXT,
        section_type="personal_information",
        section_title="Personal Information",
        is_required=True,
        requirement_source="explicit_asterisk",
        suggested_profile_key="personal.full_name",
        detection_confidence=0.95,
        page_number=1,
    )
    f2 = DetectedFormField(
        field_id="fld_p1_002",
        label_raw="Father's Name:",
        label_clean="Father's Name",
        label_en="Father's Name",
        label_hi="पिता का नाम",
        field_type=FormFieldType.TEXT,
        section_type="personal_information",
        section_title="Personal Information",
        is_required=False,
        suggested_profile_key="personal.father_name",
        detection_confidence=0.92,
        page_number=1,
    )
    f3 = DetectedFormField(
        field_id="fld_p1_003",
        label_raw="Date of Birth (DD/MM/YYYY)*:",
        label_clean="Date of Birth",
        label_en="Date of Birth",
        label_hi="जन्म तिथि",
        field_type=FormFieldType.DATE,
        section_type="personal_information",
        section_title="Personal Information",
        is_required=True,
        requirement_source="explicit_asterisk",
        suggested_profile_key="personal.date_of_birth",
        detection_confidence=0.96,
        page_number=1,
    )
    f4 = DetectedFormField(
        field_id="fld_p1_004",
        label_raw="Email Address:",
        label_clean="Email Address",
        label_en="Email Address",
        label_hi="ईमेल पता",
        field_type=FormFieldType.TEXT,
        section_type="personal_information",
        section_title="Personal Information",
        is_required=False,
        suggested_profile_key="personal.email",
        detection_confidence=0.90,
        page_number=1,
    )
    f5 = DetectedFormField(
        field_id="fld_p1_005",
        label_raw="Aadhaar Number*:",
        label_clean="Aadhaar Number",
        label_en="Aadhaar Number",
        label_hi="आधार संख्या",
        field_type=FormFieldType.TEXT,
        section_type="identity_documents",
        section_title="Identity Documents",
        is_required=True,
        requirement_source="explicit_asterisk",
        suggested_profile_key="identity.aadhaar_number",
        detection_confidence=0.94,
        page_number=1,
    )

    sec_personal = DetectedFormSection(
        section_id="sec_01",
        section_type="personal_information",
        title_en="Personal Information",
        title_hi="व्यक्तिगत विवरण",
        fields=[f1, f2, f3, f4],
    )
    sec_identity = DetectedFormSection(
        section_id="sec_02",
        section_type="identity_documents",
        title_en="Identity Documents",
        title_hi="पहचान दस्तावेज़",
        fields=[f5],
    )

    return DetectedFormStructure(
        form_id="test_form_01",
        filename="recruitment_application.pdf",
        total_pages=1,
        language_detected="en",
        is_blank_form=True,
        total_fields_detected=5,
        required_fields_count=3,
        optional_fields_count=2,
        sections=[sec_personal, sec_identity],
        flat_fields=[f1, f2, f3, f4, f5],
    )


# ===========================================================================
# 1. Verified vs. Unverified Profile Mapping
# ===========================================================================

def test_verified_vs_unverified_profile_mapping():
    """
    Verified profile fields must be protected and marked LOCKED with verified provenance.
    Unverified profile fields map as MAPPED and remain unlocked.
    """
    profile = ApplicantProfile()
    profile.personal.full_name = "Amit Kumar"
    profile.personal.email = "amit.kumar@example.com"

    form = _build_synthetic_detected_form()
    verified_fields = {"personal.full_name"}  # Name is verified, email is unverified

    draft = FormFillerService.map_profile_to_form(
        profile=profile,
        form=form,
        verified_fields=verified_fields,
    )

    fld_name = next(f for f in draft.fields if f.field_id == "fld_p1_001")
    fld_email = next(f for f in draft.fields if f.field_id == "fld_p1_004")

    # Name is verified: must be LOCKED and is_locked=True
    assert fld_name.status == DraftFieldStatus.LOCKED
    assert fld_name.is_locked is True
    assert fld_name.final_value == "Amit Kumar"
    assert fld_name.provenance is not None
    assert fld_name.provenance.is_profile_verified is True

    # Email is unverified: must be MAPPED and is_locked=False
    assert fld_email.status == DraftFieldStatus.MAPPED
    assert fld_email.is_locked is False
    assert fld_email.final_value == "amit.kumar@example.com"
    assert fld_email.provenance is not None
    assert fld_email.provenance.is_profile_verified is False


# ===========================================================================
# 2. Normalized Comparison to Avoid False Conflicts
# ===========================================================================

def test_exact_and_normalized_matches_avoid_false_conflicts():
    """
    Case differences, spacing, date formats, and phone formats must NOT trigger false conflicts.
    """
    # 1. Case and whitespace
    assert are_values_equivalent("Amit Kumar", "AMIT KUMAR") is True
    assert are_values_equivalent("  Rahul   Sharma. ", "Rahul Sharma") is True

    # 2. Date normalization (DD/MM/YYYY vs YYYY-MM-DD)
    assert are_values_equivalent("15/08/2000", "2000-08-15", FormFieldType.DATE) is True
    assert are_values_equivalent("15-08-2000", "2000-08-15", FormFieldType.DATE) is True
    assert are_values_equivalent("15/08/2000", "2001-08-15", FormFieldType.DATE) is False

    # 3. Phone normalization (+91 vs bare 10-digit)
    assert are_values_equivalent("+91 9876543210", "9876543210") is True

    # 4. Aadhaar normalization (with and without spaces)
    assert are_values_equivalent("1234 5678 9012", "123456789012") is True


def test_form_mapping_with_normalized_values():
    """Ensure equivalent normalized values map cleanly without conflict flags."""
    profile = ApplicantProfile()
    profile.personal.full_name = "Priya Sharma"
    profile.personal.date_of_birth = "2001-05-12"

    form = _build_synthetic_detected_form()
    # Form has pre-filled values with alternative valid formatting
    fld_name = form.flat_fields[0]
    fld_name.existing_value = "PRIYA SHARMA"

    fld_dob = form.flat_fields[2]
    fld_dob.existing_value = "12/05/2001"

    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)

    draft_name = next(f for f in draft.fields if f.field_id == "fld_p1_001")
    draft_dob = next(f for f in draft.fields if f.field_id == "fld_p1_003")

    assert draft_name.has_conflict is False
    assert draft_name.status == DraftFieldStatus.MAPPED

    assert draft_dob.has_conflict is False
    assert draft_dob.status == DraftFieldStatus.MAPPED


# ===========================================================================
# 3. Conflict Detection and Value Preservation
# ===========================================================================

def test_conflict_detection_preserves_both_values():
    """
    When form has 'Rahul S.' and profile has 'Rahul Sharma':
    1. Detect conflict.
    2. Preserve both values.
    3. Status is CONFLICT and requires_review=True.
    4. final_value preserves existing form value (never silently overwrites).
    """
    profile = ApplicantProfile()
    profile.personal.full_name = "Rahul Sharma"

    form = _build_synthetic_detected_form()
    fld_name = form.flat_fields[0]
    fld_name.existing_value = "Rahul S."

    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)
    draft_name = next(f for f in draft.fields if f.field_id == "fld_p1_001")

    assert draft_name.has_conflict is True
    assert draft_name.status == DraftFieldStatus.CONFLICT
    assert draft_name.requires_review is True
    # Existing form value is preserved!
    assert draft_name.final_value == "Rahul S."
    assert draft_name.existing_value == "Rahul S."
    assert draft_name.suggested_value == "Rahul Sharma"

    # Explanation and resolution guidance
    assert draft_name.conflict_details is not None
    assert "Rahul S." in draft_name.conflict_details["explanation"]
    assert "Rahul Sharma" in draft_name.conflict_details["explanation"]
    assert draft.conflict_fields_count == 1


# ===========================================================================
# 4. Missing Applicant Information Handling
# ===========================================================================

def test_missing_applicant_information_unmapped():
    """
    Fields missing in ApplicantProfile remain UNMAPPED.
    Never invents or hallucinates missing data.
    """
    profile = ApplicantProfile()
    # Profile has name, but no father's name or email
    profile.personal.full_name = "Sunil Verma"

    form = _build_synthetic_detected_form()
    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)

    fld_father = next(f for f in draft.fields if f.field_id == "fld_p1_002")
    fld_email = next(f for f in draft.fields if f.field_id == "fld_p1_004")

    assert fld_father.status == DraftFieldStatus.UNMAPPED
    assert fld_father.suggested_value is None
    assert fld_father.final_value is None

    assert fld_email.status == DraftFieldStatus.UNMAPPED
    assert fld_email.suggested_value is None


# ===========================================================================
# 5. Duplicate Labels Across Different Sections
# ===========================================================================

def test_duplicate_labels_in_different_sections():
    """
    Forms containing duplicate labels (e.g. 'State' in correspondence vs permanent)
    must preserve unique field_id and map without collision.
    """
    f_corr = DetectedFormField(
        field_id="fld_corr_state",
        label_raw="State:",
        label_clean="State",
        field_type=FormFieldType.TEXT,
        section_type="correspondence_address",
        section_title="Correspondence Address",
        suggested_profile_key="address.state",
    )
    f_perm = DetectedFormField(
        field_id="fld_perm_state",
        label_raw="State:",
        label_clean="State",
        field_type=FormFieldType.TEXT,
        section_type="permanent_address",
        section_title="Permanent Address",
        suggested_profile_key="address.state",
    )

    sec_corr = DetectedFormSection(
        section_id="sec_corr",
        section_type="correspondence_address",
        title_en="Correspondence Address",
        title_hi="पत्राचार का पता",
        fields=[f_corr],
    )
    sec_perm = DetectedFormSection(
        section_id="sec_perm",
        section_type="permanent_address",
        title_en="Permanent Address",
        title_hi="स्थायी पता",
        fields=[f_perm],
    )

    form = DetectedFormStructure(
        form_id="dup_label_form",
        filename="address_form.pdf",
        sections=[sec_corr, sec_perm],
        flat_fields=[f_corr, f_perm],
    )

    profile = ApplicantProfile()
    profile.address.state = "Maharashtra"

    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)

    assert len(draft.fields) == 2
    corr_state = next(f for f in draft.fields if f.field_id == "fld_corr_state")
    perm_state = next(f for f in draft.fields if f.field_id == "fld_perm_state")

    assert corr_state.final_value == "Maharashtra"
    assert perm_state.final_value == "Maharashtra"
    assert corr_state.section_type == "correspondence_address"
    assert perm_state.section_type == "permanent_address"


# ===========================================================================
# 6. Ambiguous and Low-Confidence Field Review
# ===========================================================================

def test_low_confidence_fields_require_review():
    """Fields with low detection confidence must be flagged for manual review."""
    f_low = DetectedFormField(
        field_id="fld_blurry_01",
        label_raw="Roll No / Reg #??",
        label_clean="Roll Number",
        field_type=FormFieldType.TEXT,
        section_type="academic_details",
        section_title="Academic Details",
        suggested_profile_key="academic.roll_number",
        detection_confidence=0.50,  # Below 0.65 threshold
        requires_review=True,
        review_reason="Low OCR confidence on label",
    )
    sec = DetectedFormSection(
        section_id="sec_acad",
        section_type="academic_details",
        title_en="Academic Details",
        title_hi="शैक्षणिक विवरण",
        fields=[f_low],
    )
    form = DetectedFormStructure(
        form_id="low_conf_form",
        filename="marksheet_app.pdf",
        sections=[sec],
        flat_fields=[f_low],
    )

    profile = ApplicantProfile()
    profile.academic.roll_number = "10293847"

    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)
    draft_fld = draft.fields[0]

    assert draft_fld.status == DraftFieldStatus.NEEDS_REVIEW
    assert draft_fld.requires_review is True
    assert "Low OCR confidence" in draft_fld.review_reason


# ===========================================================================
# 7. Locked-Field Protection
# ===========================================================================

def test_locked_field_protection_blocks_silent_overwrite():
    """Attempting to update a locked/verified field without unlocking raises ValueError."""
    profile = ApplicantProfile()
    profile.personal.full_name = "Rajesh Khanna"

    form = _build_synthetic_detected_form()
    verified_fields = {"personal.full_name"}

    draft = FormFillerService.map_profile_to_form(
        profile=profile,
        form=form,
        verified_fields=verified_fields,
    )

    req = UpdateDraftFieldRequest(
        field_id="fld_p1_001",
        value="Different Name",
        action="update",
    )

    # Must raise ValueError to protect verified field
    with pytest.raises(ValueError, match="is locked and verified"):
        FormFillerService.update_draft_field(draft=draft, request=req)

    # But if applicant explicitly requests 'unlock', it succeeds
    unlock_req = UpdateDraftFieldRequest(
        field_id="fld_p1_001",
        action="unlock",
    )
    fld, msg = FormFillerService.update_draft_field(draft=draft, request=unlock_req)
    assert fld.is_locked is False

    # Now manual update succeeds
    fld, msg = FormFillerService.update_draft_field(draft=draft, request=req)
    assert fld.final_value == "Different Name"


# ===========================================================================
# 8. Conflict Resolution Actions
# ===========================================================================

def test_conflict_resolution_accept_suggested_and_existing():
    """
    Applicants can resolve conflicts by choosing either 'accept_suggested' or 'accept_existing'.
    """
    profile = ApplicantProfile()
    profile.personal.full_name = "Vikas Sharma"

    form = _build_synthetic_detected_form()
    form.flat_fields[0].existing_value = "Vikas S."

    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)

    # 1. Resolve by accepting suggested profile value
    req_suggested = UpdateDraftFieldRequest(
        field_id="fld_p1_001",
        action="accept_suggested",
    )
    fld, msg = FormFillerService.update_draft_field(draft=draft, request=req_suggested)

    assert fld.final_value == "Vikas Sharma"
    assert fld.has_conflict is False
    assert fld.status == DraftFieldStatus.MAPPED

    # 2. Re-introduce conflict on another draft and resolve with accept_existing
    draft2 = FormFillerService.map_profile_to_form(profile=profile, form=form)
    req_existing = UpdateDraftFieldRequest(
        field_id="fld_p1_001",
        action="accept_existing",
    )
    fld2, msg2 = FormFillerService.update_draft_field(draft=draft2, request=req_existing)

    assert fld2.final_value == "Vikas S."
    assert fld2.has_conflict is False
    assert fld2.status == DraftFieldStatus.MAPPED


# ===========================================================================
# 9. Source Provenance Tracking on Manual Edits
# ===========================================================================

def test_manual_edit_attaches_provenance():
    """Manual updates must record source_type='manual' and is_profile_verified=False."""
    profile = ApplicantProfile()
    form = _build_synthetic_detected_form()

    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)

    req = UpdateDraftFieldRequest(
        field_id="fld_p1_002",
        value="Harish Verma",
        action="update",
    )
    fld, msg = FormFillerService.update_draft_field(draft=draft, request=req)

    assert fld.final_value == "Harish Verma"
    assert fld.provenance is not None
    assert fld.provenance.source_type == "manual"
    assert fld.provenance.source_document == "user_manual_edit"
    assert fld.provenance.is_profile_verified is False


# ===========================================================================
# 10. Client-Facing Aadhaar Masking
# ===========================================================================

def test_client_facing_aadhaar_masking():
    """
    Aadhaar number values in suggested_value, final_value, and client responses
    must be masked to XXXX-XXXX-1234 to preserve citizen privacy.
    """
    profile = ApplicantProfile()
    profile.identity.aadhaar_number = "987654321098"

    form = _build_synthetic_detected_form()
    draft = FormFillerService.map_profile_to_form(profile=profile, form=form)

    fld_aadhaar = next(f for f in draft.fields if f.field_id == "fld_p1_005")

    # Raw 12 digits must never appear in draft suggested or final value
    assert "987654321098" not in fld_aadhaar.suggested_value
    assert fld_aadhaar.suggested_value == "XXXX-XXXX-1098"
    assert fld_aadhaar.final_value == "XXXX-XXXX-1098"


# ===========================================================================
# 11. REST API Endpoints Integration & Session Isolation
# ===========================================================================

def test_draft_api_endpoints_workflow():
    """
    End-to-end integration test of GET /api/forms/draft and POST /api/forms/draft/update-field.
    """
    client = TestClient(app)

    # 1. Initially, no draft exists
    resp = client.get("/api/forms/draft")
    assert resp.status_code == 200
    assert resp.json()["has_draft"] is False

    # 2. Ingest form lines to create template and initial draft
    lines = [
        "Candidate Full Name*: ______________",
        "Date of Birth*: ______________",
        "Social Category (General / OBC / SC / ST): ______________",
    ]
    resp_detect = client.post("/api/forms/detect-structure", json={"lines": lines, "filename": "ssc_cgl.pdf"})
    assert resp_detect.status_code == 200
    cookies = resp_detect.cookies

    # 3. GET /api/forms/draft should now return active draft
    resp_draft = client.get("/api/forms/draft", cookies=cookies)
    assert resp_draft.status_code == 200
    data = resp_draft.json()
    assert data["has_draft"] is True
    draft = data["draft"]
    assert draft["total_fields"] >= 2

    target_field_id = draft["fields"][0]["field_id"]

    # 4. Update a field via POST /api/forms/draft/update-field
    update_payload = {
        "field_id": target_field_id,
        "value": "Ananya Roy",
        "action": "update",
    }
    resp_update = client.post("/api/forms/draft/update-field", json=update_payload, cookies=cookies)
    assert resp_update.status_code == 200
    update_data = resp_update.json()
    assert update_data["success"] is True
    assert update_data["field"]["final_value"] == "Ananya Roy"
    assert update_data["draft_summary"]["mapped"] >= 1

    # 5. Invalid field ID returns 404
    bad_req = {"field_id": "non_existent_fld_999", "value": "Test", "action": "update"}
    resp_bad = client.post("/api/forms/draft/update-field", json=bad_req, cookies=cookies)
    assert resp_bad.status_code == 404


def test_session_isolated_drafts():
    """
    Drafts belonging to Client A must never leak to Client B.
    """
    client_a = TestClient(app)
    client_b = TestClient(app)

    # Client A initializes a draft
    lines_a = ["Applicant Full Name*: ______________"]
    resp_a = client_a.post("/api/forms/detect-structure", json={"lines": lines_a, "filename": "form_a.pdf"})
    cookies_a = resp_a.cookies

    # Client B checks their draft: must be empty
    resp_b = client_b.get("/api/forms/draft")
    assert resp_b.json()["has_draft"] is False

    # Client A updates their draft
    draft_a = resp_a.json()["draft"]
    fld_id = draft_a["fields"][0]["field_id"]
    client_a.post(
        "/api/forms/draft/update-field",
        json={"field_id": fld_id, "value": "Client A Secret Name", "action": "update"},
        cookies=cookies_a,
    )

    # Client B initializes a different draft
    lines_b = ["Roll Number: ______________"]
    resp_b_init = client_b.post("/api/forms/detect-structure", json={"lines": lines_b, "filename": "form_b.pdf"})
    cookies_b = resp_b_init.cookies

    draft_b = client_b.get("/api/forms/draft", cookies=cookies_b).json()["draft"]
    assert "Client A Secret Name" not in str(draft_b)
    assert draft_b["filename"] == "form_b.pdf"


# ===========================================================================
# 12. Edge Cases, Lifecycle, & Comprehensive Metrics
# ===========================================================================

def test_unauthorized_or_non_existent_draft_access():
    """Attempting to update a draft before one is uploaded returns 400 Bad Request."""
    client = TestClient(app)
    req = {"field_id": "fld_001", "value": "Test", "action": "update"}
    resp = client.post("/api/forms/draft/update-field", json=req)
    assert resp.status_code == 400
    assert "No active form draft" in resp.json()["detail"]


def test_unlock_and_relock_lifecycle():
    """Verify that a field can be unlocked, modified, and re-locked securely."""
    profile = ApplicantProfile()
    profile.personal.full_name = "Sunita Rao"
    form = _build_synthetic_detected_form()

    draft = FormFillerService.map_profile_to_form(
        profile=profile, form=form, verified_fields={"personal.full_name"}
    )
    fld = draft.fields[0]
    assert fld.is_locked is True

    # 1. Update fails while locked
    req_fail = UpdateDraftFieldRequest(field_id="fld_p1_001", value="Sunita R.", action="update")
    with pytest.raises(ValueError, match="is locked and verified"):
        FormFillerService.update_draft_field(draft=draft, request=req_fail)

    # 2. Unlock succeeds
    req_unlock = UpdateDraftFieldRequest(field_id="fld_p1_001", action="unlock")
    fld, _ = FormFillerService.update_draft_field(draft=draft, request=req_unlock)
    assert fld.is_locked is False

    # 3. Update succeeds while unlocked
    fld, _ = FormFillerService.update_draft_field(draft=draft, request=req_fail)
    assert fld.final_value == "Sunita R."

    # 4. Re-lock succeeds
    req_relock = UpdateDraftFieldRequest(field_id="fld_p1_001", action="lock")
    fld, _ = FormFillerService.update_draft_field(draft=draft, request=req_relock)
    assert fld.is_locked is True

    # 5. Subsequent update blocked again
    with pytest.raises(ValueError, match="is locked and verified"):
        FormFillerService.update_draft_field(draft=draft, request=req_fail)


def test_mixed_partially_filled_form_comprehensive_metrics():
    """
    Test a realistic 4-field form with a mixture of exact matches, conflicts,
    verified additions, and missing data, asserting all summary counts.
    """
    f1 = DetectedFormField(
        field_id="f1",
        label_raw="Full Name:",
        label_clean="Full Name",
        suggested_profile_key="personal.full_name",
        existing_value="Amit Kumar",  # Match
    )
    f2 = DetectedFormField(
        field_id="f2",
        label_raw="Father's Name:",
        label_clean="Father's Name",
        suggested_profile_key="personal.father_name",
        existing_value="R. K. Sharma",  # Conflict
    )
    f3 = DetectedFormField(
        field_id="f3",
        label_raw="Date of Birth:",
        label_clean="Date of Birth",
        field_type=FormFieldType.DATE,
        suggested_profile_key="personal.date_of_birth",
        existing_value=None,  # Blank on form, present in verified profile
    )
    f4 = DetectedFormField(
        field_id="f4",
        label_raw="Roll Number:",
        label_clean="Roll Number",
        suggested_profile_key="academic.roll_number",
        existing_value=None,  # Blank on form, missing in profile
    )

    sec = DetectedFormSection(
        section_id="sec_mixed",
        section_type="personal",
        title_en="Personal",
        title_hi="व्यक्तिगत",
        fields=[f1, f2, f3, f4],
    )
    form = DetectedFormStructure(
        form_id="mixed_form",
        filename="mixed_form.pdf",
        sections=[sec],
        flat_fields=[f1, f2, f3, f4],
    )

    profile = ApplicantProfile()
    profile.personal.full_name = "Amit Kumar"
    profile.personal.father_name = "Ram Kumar Sharma"
    profile.personal.date_of_birth = "1999-11-20"

    draft = FormFillerService.map_profile_to_form(
        profile=profile,
        form=form,
        verified_fields={"personal.date_of_birth"},
    )

    assert draft.total_fields == 4
    assert draft.conflict_fields_count == 1  # f2
    assert draft.locked_fields_count == 1    # f3
    assert draft.unmapped_fields_count == 1  # f4
    assert draft.mapped_fields_count == 2    # f1 and f3


def test_date_normalization_edge_cases():
    """Ensure robust date parsing across international and Indian government formats."""
    assert normalize_date_for_comparison("2002-12-01") == "2002-12-01"
    assert normalize_date_for_comparison("01/12/2002") == "2002-12-01"
    assert normalize_date_for_comparison("01-12-2002") == "2002-12-01"
    assert normalize_date_for_comparison("01 Dec 2002") == "2002-12-01"
    assert normalize_date_for_comparison("1 December 2002") == "2002-12-01"
    assert normalize_date_for_comparison("invalid-date") is None


def test_document_provenance_attachment_from_session_mappings():
    """Document filenames from earlier OCR ingestion must be traced into field provenance."""
    profile = ApplicantProfile()
    profile.personal.full_name = "Kavita Yadav"

    form = _build_synthetic_detected_form()
    field_mappings = [
        {
            "target_field": "personal.full_name",
            "source_document": "aadhaar_card_front.pdf",
            "source_type": "document",
            "confidence": 0.98,
        }
    ]

    draft = FormFillerService.map_profile_to_form(
        profile=profile,
        form=form,
        field_mappings=field_mappings,
    )
    fld_name = draft.fields[0]

    assert fld_name.provenance is not None
    assert fld_name.provenance.source_document == "aadhaar_card_front.pdf"
    assert fld_name.provenance.source_type == "document"
    assert fld_name.provenance.confidence == 0.98

