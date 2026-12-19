"""
FormSaathi AI — Missing Information Service (Phase 4: Milestone 4.4)
=====================================================================
Analyzes form drafts to identify missing values, unconfirmed profile data,
existing conflicts, and pending applicant actions without inventing data.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models import (
    ApplicantActionTask,
    ApplicantProfile,
    DraftFieldStatus,
    FormDraftField,
    FormDraftState,
    MissingFieldItem,
    MissingInformationAnalysis,
)
from app.services.form_filler_service import mask_aadhaar_value


class MissingInformationService:
    """
    Intelligent analysis service that audits the completeness, conflict status,
    and verification readiness of an application draft.
    """

    @classmethod
    def analyze_application(
        cls,
        draft: FormDraftState,
        profile: Optional[ApplicantProfile] = None,
        session_verified_fields: Optional[Set[str]] = None,
        language: str = "en",
    ) -> MissingInformationAnalysis:
        """
        Perform a comprehensive audit of the application draft.

        Parameters:
        -----------
        draft: FormDraftState
            Active form draft.
        profile: ApplicantProfile, optional
            Current applicant profile.
        session_verified_fields: Set[str], optional
            Set of confirmed profile keys.
        language: str
            Language code ("en", "hi", "hinglish").

        Returns:
        --------
        MissingInformationAnalysis:
            Dynamic audit counts, readiness score, and itemized missing/conflict details.
        """
        lang = language.lower() if language in ("en", "hi", "hinglish") else "en"

        total = len(draft.fields)
        completed = 0
        missing = 0
        unconfirmed = 0
        conflicting = 0
        needs_review = 0
        mandatory_incomplete = 0
        optional_incomplete = 0
        unknown_incomplete = 0

        missing_items: List[MissingFieldItem] = []

        for fld in draft.fields:
            has_val = bool(fld.final_value and str(fld.final_value).strip())
            is_conflict = bool(fld.has_conflict or fld.status == DraftFieldStatus.CONFLICT)
            requires_rev = bool(fld.requires_review or fld.status == DraftFieldStatus.NEEDS_REVIEW)
            is_unconfirmed = bool(
                fld.suggested_value
                and not fld.is_locked
                and (not fld.provenance or not fld.provenance.is_profile_verified)
            )

            # Classify requirement status
            if fld.requirement_source in ("explicit_asterisk", "explicit_text") and fld.is_required:
                req_class = "explicitly_mandatory"
            elif fld.is_optional or fld.requirement_source == "explicit_text":
                req_class = "explicitly_optional"
            else:
                req_class = "unknown"

            # Tally metrics
            if is_conflict:
                conflicting += 1
            if requires_rev:
                needs_review += 1
            if is_unconfirmed and not is_conflict:
                unconfirmed += 1

            if not has_val:
                missing += 1
                if req_class == "explicitly_mandatory":
                    mandatory_incomplete += 1
                elif req_class == "explicitly_optional":
                    optional_incomplete += 1
                else:
                    unknown_incomplete += 1
            else:
                if not is_conflict and not requires_rev:
                    completed += 1
                elif req_class == "explicitly_mandatory" and is_conflict:
                    # Mandatory field has unresolved conflict -> incomplete
                    mandatory_incomplete += 1

            # If field requires applicant attention, generate MissingFieldItem
            if not has_val or is_conflict or requires_rev or is_unconfirmed:
                current_status = "unmapped"
                if is_conflict:
                    current_status = "conflict"
                elif requires_rev:
                    current_status = "needs_review"
                elif is_unconfirmed:
                    current_status = "unconfirmed"

                # Format Aadhaar display safely BEFORE interpolating into guidance strings
                s_val = fld.suggested_value
                e_val = fld.existing_value
                is_aadhaar_field = (
                    (fld.provenance is not None and fld.provenance.profile_key == "identity.aadhaar_number")
                    or "aadhaar" in fld.label.lower()
                    or "आधार" in fld.label
                )
                if is_aadhaar_field:
                    s_val = mask_aadhaar_value(s_val)
                    e_val = mask_aadhaar_value(e_val)

                expl, rec_action = cls._generate_item_guidance(
                    field=fld,
                    req_class=req_class,
                    current_status=current_status,
                    lang=lang,
                    suggested_val=s_val,
                    existing_val=e_val,
                )

                missing_items.append(
                    MissingFieldItem(
                        field_id=fld.field_id,
                        label=fld.label,
                        section_title=fld.section_title,
                        requirement_classification=req_class,
                        explanation=expl,
                        current_status=current_status,
                        recommended_action=rec_action,
                        suggested_value=s_val,
                        existing_value=e_val,
                    )
                )

        # ---------------------------------------------------------------------
        # Dynamic Application Readiness Percentage Calculation
        # ---------------------------------------------------------------------
        # Readiness is strictly a measure of draft completeness and conflict resolution.
        # It is NOT an official legal eligibility score.
        if total == 0:
            readiness_status = "not_assessable"
            readiness_pct = 0
            if lang == "hi":
                readiness_expl = (
                    "आवेदन तैयारी का आकलन नहीं किया जा सकता (not_assessable) क्योंकि फ़ॉर्म में कोई फ़ील्ड नहीं मिला। "
                    "यह आधिकारिक पात्रता या चयन की गारंटी नहीं है।"
                )
            elif lang == "hinglish":
                readiness_expl = (
                    "Application readiness assess nahi ki ja sakti (not_assessable) kyunki form me koi field detect nahi hua. "
                    "Ye official eligibility ya selection guarantee nahi hai."
                )
            else:
                readiness_expl = (
                    "Application readiness is not assessable because zero form fields were detected. "
                    "This reflects draft completeness only; it is not an official legal eligibility decision."
                )
        else:
            readiness_status = "assessable"
            base_score = (completed / total) * 100
            # Penalize for unresolved conflicts (-10% each)
            conflict_penalty = conflicting * 10
            # If any mandatory field is incomplete, cap readiness at 85%
            readiness_pct = max(0, min(100, round(base_score - conflict_penalty)))
            if mandatory_incomplete > 0 and readiness_pct > 85:
                readiness_pct = 85

            if lang == "hi":
                readiness_expl = (
                    f"आवेदन तैयारी दर {readiness_pct}% है। "
                    "यह दर फ़ॉर्म भरने की पूर्णता दर्शाती है; यह आधिकारिक पात्रता या चयन की गारंटी नहीं है।"
                )
            elif lang == "hinglish":
                readiness_expl = (
                    f"Application readiness score {readiness_pct}% hai. "
                    "Ye score draft completion reflect karta hai; official eligibility ya selection guarantee nahi hai."
                )
            else:
                readiness_expl = (
                    f"Application readiness is {readiness_pct}%. "
                    "This reflects form field completion and conflict resolution only; it is not an official legal eligibility decision."
                )

        return MissingInformationAnalysis(
            total_detected_fields=total,
            completed_fields_count=completed,
            missing_fields_count=missing,
            unconfirmed_fields_count=unconfirmed,
            conflicting_fields_count=conflicting,
            needs_review_count=needs_review,
            mandatory_incomplete_count=mandatory_incomplete,
            optional_incomplete_count=optional_incomplete,
            unknown_status_incomplete_count=unknown_incomplete,
            readiness_status=readiness_status,
            readiness_percentage=readiness_pct,
            readiness_explanation=readiness_expl,
            missing_items=missing_items,
            created_at=time.time(),
        )

    @classmethod
    def generate_action_tasks(
        cls,
        draft: FormDraftState,
        analysis: MissingInformationAnalysis,
        language: str = "en",
        task_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[ApplicantActionTask]:
        """
        Generate prioritized, actionable tasks for the applicant based on draft audit.

        Priorities:
        - High: Unresolved conflicts and mandatory incomplete fields.
        - Medium: Unconfirmed suggested values and low-confidence detections.
        - Low: Optional incomplete fields.
        """
        lang = language.lower() if language in ("en", "hi", "hinglish") else "en"
        overrides = task_overrides or {}
        tasks: List[ApplicantActionTask] = []
        task_counter = 1

        for item in analysis.missing_items:
            task_id = f"task_{item.field_id}"
            task_override = overrides.get(task_id, {})
            current_status = task_override.get("status", "pending")

            # Determine task type and priority
            if item.current_status == "conflict":
                task_type = "resolve_conflict"
                priority = "high"
                if lang == "hi":
                    title = f"'{item.label}' में विसंगति (कॉन्फ्लिक्ट) सुलझाएं"
                    expl = f"फ़ॉर्म पर '{item.existing_value}' दर्ज है, जबकि प्रोफ़ाइल में '{item.suggested_value}' है।"
                    action = "समीक्षा करें और सही मान चुनें।"
                    reason = "फॉर्म सबमिशन में गलत जानकारी से आवेदन निरस्त हो सकता है।"
                elif lang == "hinglish":
                    title = f"'{item.label}' me conflict resolve karein"
                    expl = f"Form par '{item.existing_value}' hai, jabki profile me '{item.suggested_value}' hai."
                    action = "Details review karein aur sahi value select karein."
                    reason = "Conflicting data se application reject ho sakti hai."
                else:
                    title = f"Resolve conflict in '{item.label}'"
                    expl = f"Form contains '{item.existing_value}', while profile has '{item.suggested_value}'."
                    action = "Review conflicting values and select the correct option."
                    reason = "Conflicting information can cause application rejection."

            elif item.requirement_classification == "explicitly_mandatory":
                task_type = "provide_missing_info"
                priority = "high"
                if lang == "hi":
                    title = f"अनिवार्य फ़ील्ड '{item.label}' भरें"
                    expl = "यह फ़ील्ड आवेदन पत्र पर अनिवार्य (*) चिह्नित है और अभी रिक्त है।"
                    action = "आवश्यक विवरण दर्ज करें।"
                    reason = "अनिवार्य जानकारी के बिना फ़ॉर्म स्वीकार नहीं किया जाएगा।"
                elif lang == "hinglish":
                    title = f"Mandatory field '{item.label}' fill karein"
                    expl = "Ye field form par mandatory (*) mark hai aur abhi blank hai."
                    action = "Required information enter karein."
                    reason = "Mandatory details ke bina submission complete nahi ho sakti."
                else:
                    title = f"Fill mandatory field '{item.label}'"
                    expl = "This field is explicitly marked mandatory (*) and currently has no confirmed value."
                    action = "Provide the requested information."
                    reason = "The issuing authority requires this field for application processing."

            elif item.current_status == "unconfirmed":
                task_type = "review_unconfirmed"
                priority = "medium"
                if lang == "hi":
                    title = f"'{item.label}' के प्रस्तावित मान की पुष्टि करें"
                    expl = f"सिस्टम ने प्रोफ़ाइल से '{item.suggested_value}' प्रस्तावित किया है।"
                    action = "मान सत्यापित करें और स्वीकार या संशोधित करें।"
                    reason = "यह सुनिश्चित करने के लिए कि जानकारी इस विशिष्ट फ़ॉर्म के लिए सही है।"
                elif lang == "hinglish":
                    title = f"'{item.label}' ke suggested value ko confirm karein"
                    expl = f"System ne profile se '{item.suggested_value}' suggest kiya hai."
                    action = "Details verify karke accept ya edit karein."
                    reason = "Confirm karein ki suggested data is application ke liye accurate hai."
                else:
                    title = f"Confirm suggested value for '{item.label}'"
                    expl = f"System suggested '{item.suggested_value}' from your applicant profile."
                    action = "Verify the value and accept or edit it."
                    reason = "Ensures suggested data aligns with this specific application."

            elif item.requirement_classification == "explicitly_optional":
                task_type = "provide_missing_info"
                priority = "low"
                if lang == "hi":
                    title = f"ऐच्छिक फ़ील्ड '{item.label}' (वैकल्पिक)"
                    expl = "यह फ़ील्ड वैकल्पिक है; यदि लागू हो तो भरें या खाली छोड़ दें।"
                    action = "जानकारी भरें या स्किप करें।"
                    reason = "अतिरिक्त संचार अथवा रिकॉर्ड हेतु।"
                elif lang == "hinglish":
                    title = f"Optional field '{item.label}'"
                    expl = "Ye field optional hai; agar applicable hai to bharein ya skip karein."
                    action = "Details fill karein ya skip karein."
                    reason = "Optional additional information."
                else:
                    title = f"Optional field '{item.label}'"
                    expl = "This field is explicitly optional; complete if applicable or leave blank."
                    action = "Provide details or skip."
                    reason = "Supplementary information requested by the form."

            else:
                task_type = "verify_requirement"
                priority = "medium"
                if lang == "hi":
                    title = f"'{item.label}' की आवश्यकता की जाँच करें"
                    expl = "फ़ॉर्म पर यह स्पष्ट नहीं है कि यह अनिवार्य है या ऐच्छिक।"
                    action = "आधिकारिक दिशा-निर्देशों से जाँचें और निर्णय लें।"
                    reason = "अस्पष्ट आवश्यकता स्थिति।"
                elif lang == "hinglish":
                    title = f"'{item.label}' ki requirement verify karein"
                    expl = "Form par explicitly mandatory ya optional nahi likha hai."
                    action = "Official guidelines check karke details provide karein."
                    reason = "Uncertain requirement status."
                else:
                    title = f"Verify requirement for '{item.label}'"
                    expl = "The form does not explicitly state if this field is compulsory or optional."
                    action = "Check official guidelines and complete if required."
                    reason = "Requirement status is unconfirmed on the uploaded form."

            tasks.append(
                ApplicantActionTask(
                    task_id=task_id,
                    task_type=task_type,
                    title=title,
                    explanation=expl,
                    related_field_id=item.field_id,
                    priority=priority,
                    status=current_status,
                    suggested_action=action,
                    reason=reason,
                    deadline=None,  # No fabricated deadlines! Only real grounded deadlines.
                )
            )
            task_counter += 1

        # Sort tasks by priority: high first, medium second, low third
        priority_rank = {"high": 1, "medium": 2, "low": 3}
        tasks.sort(key=lambda t: priority_rank.get(t.priority, 2))
        return tasks

    @classmethod
    def _generate_item_guidance(
        cls,
        field: FormDraftField,
        req_class: str,
        current_status: str,
        lang: str,
        suggested_val: Optional[str] = None,
        existing_val: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Generate pedagogical explanation and recommended action in selected language using masked values."""
        lbl = field.label
        s_val = suggested_val if suggested_val is not None else field.suggested_value
        e_val = existing_val if existing_val is not None else field.existing_value

        if current_status == "conflict":
            if lang == "hi":
                expl = (
                    f"फ़ील्ड '{lbl}' में पहले से '{e_val}' अंकित है, "
                    f"लेकिन आपकी प्रोफ़ाइल में '{s_val}' है।"
                )
                action = "कॉन्फ्लिक्ट सुलझाने के लिए प्रोफ़ाइल मान स्वीकार करें अथवा मौजूदा मान रखें।"
            elif lang == "hinglish":
                expl = (
                    f"Field '{lbl}' me form par '{e_val}' likha hai, "
                    f"jabki profile me '{s_val}' hai."
                )
                action = "Conflict resolve karne ke liye profile value accept karein ya existing value retain karein."
            else:
                expl = (
                    f"Field '{lbl}' already has '{e_val}' on the form, "
                    f"but your profile contains '{s_val}'."
                )
                action = "Resolve the conflict by accepting the profile value or keeping the existing form value."

        elif current_status == "unconfirmed":
            if lang == "hi":
                expl = f"आपकी प्रोफ़ाइल से '{lbl}' के लिए '{s_val}' प्रस्तावित है, जिसकी पुष्टि आवश्यक है।"
                action = "प्रस्तावित मान की समीक्षा करें और पुष्टि करें।"
            elif lang == "hinglish":
                expl = f"Aapki profile se '{lbl}' ke liye '{s_val}' suggest kiya gaya hai, jo confirm hona baaki hai."
                action = "Suggested value review karke confirm karein."
            else:
                expl = f"Value '{s_val}' is suggested from your profile for '{lbl}', awaiting confirmation."
                action = "Review and confirm the suggested profile value."

        elif req_class == "explicitly_mandatory":
            if lang == "hi":
                expl = f"अनिवार्य फ़ील्ड '{lbl}' में कोई जानकारी नहीं है। यह फ़ील्ड अनिवार्य रूप से भरा जाना चाहिए।"
                action = "सबमिशन से पूर्व इस फ़ील्ड में आवश्यक विवरण दर्ज करें।"
            elif lang == "hinglish":
                expl = f"Mandatory field '{lbl}' blank hai. Ise bharna zaroori hai."
                action = "Submission se pehle required information enter karein."
            else:
                expl = f"Mandatory field '{lbl}' has no value. This field is explicitly required by the form."
                action = "Provide the required information before submitting your application."

        elif req_class == "explicitly_optional":
            if lang == "hi":
                expl = f"फ़ील्ड '{lbl}' ऐच्छिक (वैकल्पिक) है। यदि आपके पास विवरण है तो भरें, अन्यथा खाली छोड़ सकते हैं।"
                action = "यदि लागू हो तो विवरण दर्ज करें, अथवा आगे बढ़ें।"
            elif lang == "hinglish":
                expl = f"Field '{lbl}' optional hai. Agar details hain to fill karein, warna blank chhod sakte hain."
                action = "Details provide karein ya skip karein."
            else:
                expl = f"Field '{lbl}' is optional. You may provide details if applicable or leave it blank."
                action = "Enter information if applicable, or leave blank."

        else:
            if lang == "hi":
                expl = f"फ़ील्ड '{lbl}' रिक्त है। फ़ॉर्म पर यह स्पष्ट नहीं है कि यह अनिवार्य है या ऐच्छिक।"
                action = "आधिकारिक दिशा-निर्देशों की जाँच करें और यदि आवश्यक हो तो जानकारी भरें।"
            elif lang == "hinglish":
                expl = f"Field '{lbl}' blank hai. Form par mandatory ya optional explicitly mentioned nahi hai."
                action = "Official guidelines check karein aur required hone par details fill karein."
            else:
                expl = f"Field '{lbl}' is empty. The uploaded form does not explicitly indicate if it is mandatory or optional."
                action = "Verify requirements in official guidelines and complete if required."

        return expl, action
