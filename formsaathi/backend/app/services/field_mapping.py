"""
Smart Field Mapping Service for FormSaathi AI.
Bridges OCR-extracted entities and the canonical ApplicantProfile,
providing confidence scoring, multi-page attribution, conflict detection,
and verified-field protection against accidental overwrites.
"""

from typing import Any, Dict, List, Optional, Set, Tuple
from pydantic import BaseModel, Field

from app.models import ApplicantProfile, build_profile_leniently

FIELD_LABELS: Dict[str, str] = {
    "personal.full_name": "Full Legal Name",
    "personal.father_name": "Father's Full Name",
    "personal.mother_name": "Mother's Full Name",
    "personal.date_of_birth": "Date of Birth",
    "personal.gender": "Gender",
    "personal.category": "Category / Caste",
    "personal.email": "Email Address",
    "personal.phone": "Mobile Number",
    "personal.nationality": "Nationality",
    "identity.aadhaar_number": "Aadhaar Number",
    "identity.pan_number": "PAN Number",
    "address.pincode": "Postal PIN Code",
    "address.state": "State of Residence",
    "address.district": "District",
    "address.village_city": "Village / City",
    "address.house_street": "House / Street Address",
    "academic.roll_number": "Board Roll Number",
    "academic.qualification": "Highest Qualification",
    "academic.passing_year": "Passing Year",
    "academic.percentage": "Percentage Marks",
    "academic.board_or_university": "Board / University",
    "academic.institution_name": "Institution Name",
}


class FieldMappingItem(BaseModel):
    """Represents a mapped field proposal linking OCR extraction to applicant profile."""
    target_field: str = Field(..., description="Dotted path e.g. personal.full_name")
    field_label: str = Field(..., description="Human-readable field description")
    extracted_value: str = Field(..., description="Extracted raw value from document")
    current_profile_value: Optional[str] = Field(default=None, description="Existing value in profile")
    source_document: str = Field(..., description="Originating document filename")
    source_page_number: int = Field(default=1, description="Page number of source document")
    ocr_confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="OCR text recognition confidence")
    mapping_confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="Semantic field alignment confidence")
    explanation: str = Field(..., description="Explainable reason for mapping or conflict")
    is_verified: bool = Field(default=False, description="Whether this field has been verified by the user")
    has_conflict: bool = Field(default=False, description="True if extracted value conflicts with existing profile")
    conflicting_values: List[str] = Field(default_factory=list, description="List of conflicting values if detected")
    suggested_action: str = Field(
        default="review",
        description="'auto_apply', 'review', 'conflict_resolution', or 'protected'"
    )


class FieldMappingBatch(BaseModel):
    """Batch of field mappings produced for a document or active session."""
    session_id: str
    items: List[FieldMappingItem] = Field(default_factory=list)
    total_items: int = 0
    conflicts_count: int = 0
    verified_count: int = 0


def get_nested_value(profile: ApplicantProfile, dotted_path: str) -> Optional[Any]:
    """Retrieve value from ApplicantProfile using dotted path notation."""
    parts = dotted_path.split(".", 1)
    if len(parts) == 2:
        section_name, field_name = parts
        section = getattr(profile, section_name, None)
        if section and hasattr(section, field_name):
            val = getattr(section, field_name)
            return str(val) if val is not None else None
    return None


def set_nested_value(profile_dict: Dict[str, Any], dotted_path: str, value: Any) -> None:
    """Set value in a raw profile dict using dotted path notation."""
    parts = dotted_path.split(".", 1)
    if len(parts) == 2:
        section_name, field_name = parts
        if section_name not in profile_dict:
            profile_dict[section_name] = {}
        profile_dict[section_name][field_name] = value


def build_field_mappings(
    extracted_entities: Dict[str, Any],
    current_profile: ApplicantProfile,
    verified_fields: Set[str],
    source_document: str = "uploaded_document",
    source_page_number: int = 1,
    default_ocr_confidence: float = 0.95,
) -> List[FieldMappingItem]:
    """
    Produce structured field mapping proposals comparing newly extracted entities
    with the applicant's existing profile, checking for verified fields and conflicts.
    """
    mappings: List[FieldMappingItem] = []

    # Map entity keys from OCR service to canonical profile paths
    entity_key_map: Dict[str, str] = {
        "name": "personal.full_name",
        "full_name": "personal.full_name",
        "father_name": "personal.father_name",
        "mother_name": "personal.mother_name",
        "dob": "personal.date_of_birth",
        "date_of_birth": "personal.date_of_birth",
        "gender": "personal.gender",
        "category": "personal.category",
        "email": "personal.email",
        "phone": "personal.phone",
        "mobile": "personal.phone",
        "aadhaar": "identity.aadhaar_number",
        "aadhaar_number": "identity.aadhaar_number",
        "pan": "identity.pan_number",
        "pan_number": "identity.pan_number",
        "pincode": "address.pincode",
        "pin": "address.pincode",
        "state": "address.state",
        "roll_number": "academic.roll_number",
        "qualification": "academic.qualification",
        "passing_year": "academic.passing_year",
        "percentage": "academic.percentage",
    }
    # Also support direct dotted canonical keys
    for canonical in FIELD_LABELS.keys():
        entity_key_map[canonical.lower()] = canonical

    # Unpack nested dictionaries if provided (e.g. {"personal": {"full_name": "..."}})
    flat_entities: Dict[str, Any] = {}
    for k, v in extracted_entities.items():
        if isinstance(v, dict):
            for sub_k, sub_v in v.items():
                flat_entities[f"{k}.{sub_k}"] = sub_v
        else:
            flat_entities[k] = v

    def _vals_match(val1: Optional[str], val2: Optional[str], fld: str) -> bool:
        if val1 is None or val2 is None:
            return False
        v1, v2 = str(val1).strip().lower(), str(val2).strip().lower()
        if v1 == v2:
            return True
        if "phone" in fld or "mobile" in fld:
            import re
            d1 = re.sub(r"\D", "", v1)
            d2 = re.sub(r"\D", "", v2)
            return d1[-10:] == d2[-10:] if len(d1) >= 10 and len(d2) >= 10 else d1 == d2
        if "aadhaar" in fld:
            import re
            d1 = re.sub(r"\D", "", v1)
            d2 = re.sub(r"\D", "", v2)
            return d1 == d2
        return False

    for raw_key, raw_val in flat_entities.items():
        if raw_val is None or str(raw_val).strip() == "":
            continue

        target_field = entity_key_map.get(raw_key.lower().strip())
        if not target_field:
            continue

        str_val = str(raw_val).strip()
        field_label = FIELD_LABELS.get(target_field, target_field)
        current_val = get_nested_value(current_profile, target_field)
        is_verified = target_field in verified_fields

        has_conflict = False
        conflicting_vals: List[str] = []
        mapping_conf = 0.95

        # Check for verified field protection
        if is_verified:
            suggested_action = "protected"
            explanation = (
                f"{field_label} is already verified by the applicant. "
                f"Automatic replacement was prevented to protect your confirmed data."
            )
        # Check for conflict with existing unverified value
        elif current_val is not None and not _vals_match(current_val, str_val, target_field):
            has_conflict = True
            conflicting_vals = [current_val, str_val]
            suggested_action = "conflict_resolution"
            explanation = (
                f"Conflict detected between existing profile value '{current_val}' and "
                f"document extracted value '{str_val}'. Please review and choose."
            )
            mapping_conf = 0.70
        # Clean match with existing value
        elif current_val is not None and _vals_match(current_val, str_val, target_field):
            suggested_action = "keep_existing"
            explanation = f"Extracted value confirms existing profile record for {field_label}."
            mapping_conf = 0.98
        # New value for empty profile field
        else:
            suggested_action = "auto_apply"
            explanation = (
                f"New value detected for {field_label} from {source_document} (Page {source_page_number})."
            )
            mapping_conf = 0.90

        mappings.append(
            FieldMappingItem(
                target_field=target_field,
                field_label=field_label,
                extracted_value=str_val,
                current_profile_value=current_val,
                source_document=source_document,
                source_page_number=source_page_number,
                ocr_confidence=default_ocr_confidence,
                mapping_confidence=mapping_conf,
                explanation=explanation,
                is_verified=is_verified,
                has_conflict=has_conflict,
                conflicting_values=conflicting_vals,
                suggested_action=suggested_action,
            )
        )

    return mappings
