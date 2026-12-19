"""
FormSaathi AI — Form Filler Service (Phase 4: Milestone 4.2)
============================================================
Smart Profile-to-Form Mapping, Provenance Tracking, and Conflict Resolution.

Responsibilities:
1. Map verified ApplicantProfile fields to detected form fields (DetectedFormStructure).
2. Attach comprehensive source provenance (document name, source type, confidence).
3. Detect conflicts between existing pre-filled form values and applicant profile values.
4. Provide normalized comparison (case, whitespace, dates, phones) to avoid false conflicts.
5. Protect verified fields with locking mechanisms preventing silent overwrites.
6. Support manual review, conflict resolution, and draft state management.
"""

from __future__ import annotations

import re
import time
import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models import (
    ApplicantProfile,
    DetectedFormField,
    DetectedFormSection,
    DetectedFormStructure,
    DraftFieldStatus,
    FieldProvenance,
    FormDraftField,
    FormDraftSection,
    FormDraftState,
    FormFieldType,
    UpdateDraftFieldRequest,
)


# Canonical mapping from profile dotted path to accessor logic
CANONICAL_PROFILE_MAP = {
    "personal.full_name": lambda p: p.personal.full_name,
    "personal.father_name": lambda p: p.personal.father_name,
    "personal.mother_name": lambda p: p.personal.mother_name,
    "personal.date_of_birth": lambda p: p.personal.date_of_birth,
    "personal.dob": lambda p: p.personal.date_of_birth,
    "personal.gender": lambda p: p.personal.gender,
    "personal.category": lambda p: p.personal.category,
    "personal.nationality": lambda p: p.personal.nationality,
    "personal.email": lambda p: p.personal.email,
    "personal.phone": lambda p: p.personal.phone,
    "personal.mobile": lambda p: p.personal.phone,
    "identity.aadhaar_number": lambda p: p.identity.aadhaar_number,
    "identity.pan_number": lambda p: p.identity.pan_number,
    "address.house_street": lambda p: p.address.house_street,
    "address.village_city": lambda p: p.address.village_city,
    "address.district": lambda p: p.address.district,
    "address.state": lambda p: p.address.state,
    "address.pincode": lambda p: p.address.pincode,
    "academic.qualification": lambda p: p.academic.qualification,
    "academic.board_or_university": lambda p: p.academic.board_or_university,
    "academic.institution_name": lambda p: p.academic.institution_name,
    "academic.roll_number": lambda p: p.academic.roll_number,
    "academic.passing_year": lambda p: str(p.academic.passing_year) if p.academic.passing_year is not None else None,
    "academic.percentage": lambda p: str(p.academic.percentage) if p.academic.percentage is not None else None,
}


def mask_aadhaar_value(val: Any) -> Optional[str]:
    """Format Aadhaar number as masked string XXXX-XXXX-1234 for privacy compliance."""
    if val is None:
        return None
    raw = str(val).replace(" ", "").replace("-", "")
    if len(raw) >= 4:
        return f"XXXX-XXXX-{raw[-4:]}"
    return str(val)


def normalize_string_value(val: Any) -> str:
    """Normalize string for robust semantic comparison (case, spacing, punctuation)."""
    if val is None:
        return ""
    s = str(val).strip().lower()
    # Normalize multiple whitespace characters
    s = re.sub(r"\s+", " ", s)
    # Strip trailing full-stops, commas, dashes
    s = re.sub(r"^[,\-.:;]+|[,\-.:;]+$", "", s).strip()
    return s


def normalize_date_for_comparison(val: Any) -> Optional[str]:
    """Parse various date formats (YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY) to standard ISO YYYY-MM-DD."""
    if not val:
        return None
    s = str(val).strip()
    formats = [
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%Y/%m/%d",
        "%d %B %Y",
        "%d %b %Y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def normalize_phone_for_comparison(val: Any) -> Optional[str]:
    """Normalize phone number to 10 digits."""
    if not val:
        return None
    digits = re.sub(r"\D", "", str(val))
    if len(digits) >= 10:
        return digits[-10:]
    return digits if digits else None


def normalize_aadhaar_for_comparison(val: Any) -> Optional[str]:
    """Normalize Aadhaar number by extracting only digits."""
    if not val:
        return None
    digits = re.sub(r"\D", "", str(val))
    return digits if digits else None


def are_values_equivalent(val1: Any, val2: Any, field_type: FormFieldType = FormFieldType.TEXT) -> bool:
    """
    Intelligently check if two field values are equivalent without false conflicts.
    Handles dates, phone numbers, Aadhaar numbers, and case-insensitive strings.
    """
    if val1 is None and val2 is None:
        return True
    if val1 is None or val2 is None:
        return False

    str1 = str(val1).strip()
    str2 = str(val2).strip()
    if not str1 and not str2:
        return True
    if not str1 or not str2:
        return False

    # Exact string match
    if str1 == str2:
        return True

    # Date equivalence (e.g. 2000-08-15 vs 15/08/2000)
    if field_type == FormFieldType.DATE or "date" in str1.lower() or "dob" in str1.lower():
        d1 = normalize_date_for_comparison(str1)
        d2 = normalize_date_for_comparison(str2)
        if d1 and d2:
            return d1 == d2

    # Phone number equivalence (e.g. +91 9876543210 vs 9876543210)
    p1 = normalize_phone_for_comparison(str1)
    p2 = normalize_phone_for_comparison(str2)
    if p1 and p2 and len(p1) == 10 and len(p2) == 10:
        return p1 == p2

    # Aadhaar equivalence (e.g. 1234 5678 9012 vs 123456789012)
    a1 = normalize_aadhaar_for_comparison(str1)
    a2 = normalize_aadhaar_for_comparison(str2)
    if a1 and a2 and len(a1) == 12 and len(a2) == 12:
        return a1 == a2

    # General normalized text match
    norm1 = normalize_string_value(str1)
    norm2 = normalize_string_value(str2)
    return norm1 == norm2


class FormFillerService:
    """
    Core service responsible for mapping applicant profile data into detected form layouts,
    tracing provenance, detecting conflicts, and protecting verified field values.
    """

    @classmethod
    def extract_profile_value(cls, profile: ApplicantProfile, key: str) -> Optional[str]:
        """Safely extract a value from an ApplicantProfile using a canonical key."""
        if not key or not profile:
            return None

        # Direct canonical lookup
        getter = CANONICAL_PROFILE_MAP.get(key)
        if getter:
            try:
                val = getter(profile)
                return str(val) if val is not None else None
            except Exception:
                pass

        # Dotted attribute traversal fallback
        parts = key.split(".", 1)
        if len(parts) == 2:
            sec_name, fld_name = parts
            sec = getattr(profile, sec_name, None)
            if sec and hasattr(sec, fld_name):
                val = getattr(sec, fld_name)
                return str(val) if val is not None else None

        return None

    @classmethod
    def resolve_field_provenance(
        cls,
        canonical_key: Optional[str],
        profile_value: Optional[str],
        is_verified: bool,
        field_mappings: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[FieldProvenance]:
        """
        Construct a FieldProvenance record identifying source document, source type, and confidence.
        """
        if not canonical_key or profile_value is None:
            return None

        source_type = "profile"
        source_doc = None
        confidence = 1.0

        if field_mappings:
            for m in field_mappings:
                m_target = m.get("target_field") or (m.target_field if hasattr(m, "target_field") else None)
                if m_target == canonical_key:
                    source_doc = m.get("source_document") or (m.source_document if hasattr(m, "source_document") else None)
                    source_type = m.get("source_type") or "document"
                    conf_val = m.get("confidence") or (m.confidence if hasattr(m, "confidence") else 1.0)
                    try:
                        confidence = float(conf_val)
                    except (ValueError, TypeError):
                        confidence = 1.0
                    break

        # If verified, confidence is established at maximum certainty
        if is_verified:
            confidence = max(confidence, 0.95)

        return FieldProvenance(
            source_type=source_type,
            source_document=source_doc,
            profile_key=canonical_key,
            confidence=round(confidence, 3),
            is_profile_verified=is_verified,
            timestamp=time.time(),
        )

    @classmethod
    def map_profile_to_form(
        cls,
        profile: ApplicantProfile,
        form: DetectedFormStructure,
        verified_fields: Optional[Set[str]] = None,
        field_mappings: Optional[List[Dict[str, Any]]] = None,
    ) -> FormDraftState:
        """
        Map ApplicantProfile fields to detected form structure with provenance and conflict detection.

        Parameters:
        -----------
        profile: ApplicantProfile
            The applicant's current profile.
        form: DetectedFormStructure
            The scanned/analyzed form template from Milestone 4.1.
        verified_fields: Set[str], optional
            Set of confirmed profile keys (e.g. {'personal.full_name'}).
        field_mappings: List[Dict[str, Any]], optional
            Optional session document mappings containing source filenames.

        Returns:
        --------
        FormDraftState:
            Fully populated form draft containing mapped fields, conflict states, and provenance.
        """
        v_fields = verified_fields or set()
        draft_id = f"draft_{uuid.uuid4().hex[:12]}"
        created_at = time.time()

        draft_sections: List[FormDraftSection] = []
        flat_draft_fields: List[FormDraftField] = []

        total_count = 0
        mapped_count = 0
        unmapped_count = 0
        conflict_count = 0
        needs_review_count = 0
        locked_count = 0

        # Iterate through detected sections and fields
        for section in form.sections:
            draft_section_fields: List[FormDraftField] = []

            for field in section.fields:
                total_count += 1
                canonical_key = field.suggested_profile_key

                # Standardize alias keys
                if canonical_key == "personal.dob":
                    canonical_key = "personal.date_of_birth"
                elif canonical_key == "personal.mobile":
                    canonical_key = "personal.phone"

                # Extract profile value
                raw_profile_value = cls.extract_profile_value(profile, canonical_key) if canonical_key else None
                is_verified = (canonical_key in v_fields) if canonical_key else False

                # Format Aadhaar value safely for draft display
                if canonical_key == "identity.aadhaar_number":
                    display_profile_value = mask_aadhaar_value(raw_profile_value)
                else:
                    display_profile_value = raw_profile_value

                existing_val = field.existing_value

                # Determine provenance
                provenance = cls.resolve_field_provenance(
                    canonical_key=canonical_key,
                    profile_value=display_profile_value,
                    is_verified=is_verified,
                    field_mappings=field_mappings,
                )

                # Initialize field states
                status: DraftFieldStatus = DraftFieldStatus.UNMAPPED
                suggested_value: Optional[str] = display_profile_value
                final_value: Optional[str] = None
                has_conflict: bool = False
                conflict_details: Optional[Dict[str, Any]] = None
                requires_review: bool = False
                review_reason: Optional[str] = None
                is_locked: bool = False

                # -------------------------------------------------------------
                # Conflict & Mapping Logic
                # -------------------------------------------------------------
                if existing_val and suggested_value:
                    # Both existing form value and profile value are present
                    equivalent = are_values_equivalent(
                        existing_val, suggested_value, field.field_type
                    )

                    if equivalent:
                        # Values match under normalization — clean mapping
                        final_value = existing_val
                        if is_verified:
                            status = DraftFieldStatus.LOCKED
                            is_locked = True
                        else:
                            status = DraftFieldStatus.MAPPED
                    else:
                        # Conflict detected: form has one value, profile has another
                        has_conflict = True
                        status = DraftFieldStatus.CONFLICT
                        requires_review = True
                        # Preserve existing form value; NEVER overwrite silently
                        final_value = existing_val
                        conflict_details = {
                            "existing_value": existing_val,
                            "suggested_value": suggested_value,
                            "explanation": (
                                f"The uploaded form contains '{existing_val}', "
                                f"while the applicant profile has '{suggested_value}'."
                            ),
                            "suggested_resolution": (
                                "Please review and confirm whether to keep the form's "
                                "existing value or update it with the profile value."
                            ),
                        }
                        review_reason = "Conflict between existing form value and applicant profile."

                elif existing_val and not suggested_value:
                    # Form already has a value, but profile has no data for this field
                    final_value = existing_val
                    suggested_value = None
                    if field.detection_confidence < 0.65 or field.requires_review:
                        status = DraftFieldStatus.NEEDS_REVIEW
                        requires_review = True
                        review_reason = field.review_reason or "Low confidence field detection."
                    else:
                        status = DraftFieldStatus.MAPPED

                elif not existing_val and suggested_value:
                    # Form is blank for this field; mapped from profile
                    final_value = suggested_value
                    if is_verified:
                        status = DraftFieldStatus.LOCKED
                        is_locked = True
                    else:
                        if field.detection_confidence < 0.65 or field.requires_review:
                            status = DraftFieldStatus.NEEDS_REVIEW
                            requires_review = True
                            review_reason = field.review_reason or "Low confidence field detection."
                        else:
                            status = DraftFieldStatus.MAPPED

                else:
                    # Neither form nor profile has a value
                    final_value = None
                    suggested_value = None
                    status = DraftFieldStatus.UNMAPPED
                    if field.is_required:
                        requires_review = True
                        review_reason = "Mandatory field requires applicant input."

                # Inherit upstream review flags from detection milestone
                if field.requires_review and not has_conflict:
                    requires_review = True
                    review_reason = review_reason or field.review_reason or "Flagged for manual review during detection."
                    if status != DraftFieldStatus.LOCKED:
                        status = DraftFieldStatus.NEEDS_REVIEW

                # Tally counts
                if status == DraftFieldStatus.CONFLICT:
                    conflict_count += 1
                elif status == DraftFieldStatus.LOCKED:
                    locked_count += 1
                    mapped_count += 1
                elif status == DraftFieldStatus.MAPPED:
                    mapped_count += 1
                elif status == DraftFieldStatus.NEEDS_REVIEW:
                    needs_review_count += 1
                    if final_value:
                        mapped_count += 1
                    else:
                        unmapped_count += 1
                elif status == DraftFieldStatus.UNMAPPED:
                    unmapped_count += 1

                # Construct FormDraftField
                draft_field = FormDraftField(
                    field_id=field.field_id,
                    label=field.label_clean or field.label_raw,
                    label_hi=field.label_hi,
                    field_type=field.field_type,
                    section_type=field.section_type,
                    section_title=field.section_title,
                    is_required=field.is_required,
                    is_optional=field.is_optional,
                    requirement_source=field.requirement_source,
                    existing_value=existing_val,
                    suggested_value=suggested_value,
                    final_value=final_value,
                    status=status,
                    provenance=provenance,
                    is_locked=is_locked,
                    has_conflict=has_conflict,
                    conflict_details=conflict_details,
                    requires_review=requires_review,
                    review_reason=review_reason,
                    choices=field.choices,
                    page_number=field.page_number,
                    bbox=field.bbox,
                )

                draft_section_fields.append(draft_field)
                flat_draft_fields.append(draft_field)

            # Construct FormDraftSection
            draft_sections.append(
                FormDraftSection(
                    section_id=section.section_id,
                    section_type=section.section_type,
                    title_en=section.title_en,
                    title_hi=section.title_hi,
                    fields=draft_section_fields,
                )
            )

        completion_pct = round((mapped_count / total_count) * 100) if total_count > 0 else 0

        return FormDraftState(
            draft_id=draft_id,
            form_id=form.form_id,
            filename=form.filename,
            total_fields=total_count,
            mapped_fields_count=mapped_count,
            unmapped_fields_count=unmapped_count,
            conflict_fields_count=conflict_count,
            needs_review_count=needs_review_count,
            locked_fields_count=locked_count,
            sections=draft_sections,
            fields=flat_draft_fields,
            completion_percentage=completion_pct,
            created_at=created_at,
            updated_at=created_at,
        )

    @classmethod
    def update_draft_field(
        cls,
        draft: FormDraftState,
        request: UpdateDraftFieldRequest,
        session_verified_fields: Optional[Set[str]] = None,
    ) -> Tuple[FormDraftField, str]:
        """
        Update an individual draft field with validation, conflict resolution, and lock protection.

        Parameters:
        -----------
        draft: FormDraftState
            The active form draft to mutate.
        request: UpdateDraftFieldRequest
            The update instructions (field_id, value, action, reason).
        session_verified_fields: Set[str], optional
            Session verified fields for checking lock constraints.

        Returns:
        --------
        Tuple[FormDraftField, str]:
            The updated field and a success/informational message.

        Raises:
        -------
        KeyError: If field_id is not found in draft.
        ValueError: If an attempt is made to overwrite a locked field without explicit unlock.
        """
        target_field: Optional[FormDraftField] = None

        # Search across flat fields
        for fld in draft.fields:
            if fld.field_id == request.field_id:
                target_field = fld
                break

        if not target_field:
            raise KeyError(f"Field with ID '{request.field_id}' not found in current draft.")

        action = request.action.lower() if request.action else "update"

        # ---------------------------------------------------------------------
        # Lock Protection: Prevent silent overwrite of locked fields
        # ---------------------------------------------------------------------
        if target_field.is_locked and action not in ("unlock", "force_update"):
            raise ValueError(
                f"Field '{target_field.label}' is locked and verified. "
                "Explicitly unlock the field before modifying its value."
            )

        msg = "Field updated successfully."

        if action == "unlock":
            target_field.is_locked = False
            if target_field.status == DraftFieldStatus.LOCKED:
                target_field.status = DraftFieldStatus.MAPPED
            msg = f"Field '{target_field.label}' has been unlocked for editing."

        elif action == "lock":
            target_field.is_locked = True
            target_field.status = DraftFieldStatus.LOCKED
            msg = f"Field '{target_field.label}' is now locked and protected."

        elif action == "accept_suggested":
            if not target_field.suggested_value:
                raise ValueError("No suggested profile value available to accept.")
            target_field.final_value = target_field.suggested_value
            target_field.has_conflict = False
            target_field.conflict_details = None
            target_field.requires_review = False
            target_field.review_reason = None
            target_field.status = DraftFieldStatus.MAPPED
            msg = f"Accepted suggested profile value '{target_field.suggested_value}' for '{target_field.label}'."

        elif action == "accept_existing":
            if not target_field.existing_value:
                raise ValueError("No existing form value available to accept.")
            target_field.final_value = target_field.existing_value
            target_field.has_conflict = False
            target_field.conflict_details = None
            target_field.requires_review = False
            target_field.review_reason = None
            target_field.status = DraftFieldStatus.MAPPED
            msg = f"Retained existing form value '{target_field.existing_value}' for '{target_field.label}'."

        elif action in ("update", "force_update"):
            new_val = request.value
            # Handle Aadhaar masking if applicable
            if target_field.provenance and target_field.provenance.profile_key == "identity.aadhaar_number":
                new_val = mask_aadhaar_value(new_val)

            target_field.final_value = new_val
            target_field.has_conflict = False
            target_field.conflict_details = None

            # Attach manual provenance
            target_field.provenance = FieldProvenance(
                source_type="manual",
                source_document="user_manual_edit",
                profile_key=target_field.provenance.profile_key if target_field.provenance else None,
                confidence=1.0,
                is_profile_verified=False,
                timestamp=time.time(),
            )

            if new_val:
                target_field.status = DraftFieldStatus.MAPPED
                target_field.requires_review = False
                target_field.review_reason = None
            else:
                target_field.status = DraftFieldStatus.UNMAPPED
                if target_field.is_required:
                    target_field.requires_review = True
                    target_field.review_reason = "Mandatory field requires applicant input."

            msg = f"Updated '{target_field.label}' with user-confirmed value."

        else:
            raise ValueError(f"Unknown update action '{action}'.")

        # Sync within section fields
        for sec in draft.sections:
            for f in sec.fields:
                if f.field_id == target_field.field_id:
                    # Update properties
                    f.final_value = target_field.final_value
                    f.status = target_field.status
                    f.is_locked = target_field.is_locked
                    f.has_conflict = target_field.has_conflict
                    f.conflict_details = target_field.conflict_details
                    f.requires_review = target_field.requires_review
                    f.review_reason = target_field.review_reason
                    f.provenance = target_field.provenance
                    break

        # Re-tally draft summary statistics
        cls._recalculate_draft_stats(draft)
        return target_field, msg

    @classmethod
    def _recalculate_draft_stats(cls, draft: FormDraftState) -> None:
        """Recalculate summary metrics across all fields in the draft."""
        mapped = 0
        unmapped = 0
        conflicts = 0
        review = 0
        locked = 0

        for fld in draft.fields:
            if fld.status == DraftFieldStatus.CONFLICT:
                conflicts += 1
            elif fld.status == DraftFieldStatus.LOCKED:
                locked += 1
                mapped += 1
            elif fld.status == DraftFieldStatus.MAPPED:
                mapped += 1
            elif fld.status == DraftFieldStatus.NEEDS_REVIEW:
                review += 1
                if fld.final_value:
                    mapped += 1
                else:
                    unmapped += 1
            elif fld.status == DraftFieldStatus.UNMAPPED:
                unmapped += 1

        draft.mapped_fields_count = mapped
        draft.unmapped_fields_count = unmapped
        draft.conflict_fields_count = conflicts
        draft.needs_review_count = review
        draft.locked_fields_count = locked
        draft.completion_percentage = (
            round((mapped / draft.total_fields) * 100) if draft.total_fields > 0 else 0
        )
        draft.updated_at = time.time()
