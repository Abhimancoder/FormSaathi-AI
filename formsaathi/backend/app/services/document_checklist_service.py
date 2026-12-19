"""
FormSaathi AI — Document Checklist Service (Phase 4: Milestone 4.4)
===================================================================
Intelligent Supporting Document Checklist Engine grounded in the 4-Level
Evidence Hierarchy, official guidance provenance, and strict verification states.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models import (
    ApplicantProfile,
    ChecklistEvidenceDetails,
    ChecklistEvidenceLevel,
    ChecklistRequirementClassification,
    DetectedFormStructure,
    DocumentChecklistItem,
    DocumentChecklistResponse,
    DocumentVerificationStatus,
    FormDraftState,
    FormFieldType,
)


# Reference Knowledge Guidelines Database (Static Metadata — Live URL Verification Not Performed)
OFFICIAL_KNOWLEDGE_GUIDELINES: Dict[str, Dict[str, Any]] = {
    "caste_certificate": {
        "issuing_authority": "Ministry of Personnel, Public Grievances and Pensions (DoPT)",
        "official_source_title": "Consolidated Instructions on Reservation for SC, ST, and OBC in Services",
        "source_url": "https://dopt.gov.in/reservation-sc-st-obc",
        "section_or_rule": "OM No. 36012/22/93-Estt.(SCT), Annexure-A",
        "publication_date": "1993-09-08 (Updated 2024)",
        "last_verified_date": None,
        "is_verified_source": False,
        "source_verification_status": "unverified",
    },
    "ews_income_certificate": {
        "issuing_authority": "Department of Personnel and Training (DoPT), Govt. of India",
        "official_source_title": "Reservation for Economically Weaker Sections (EWSs) in Civil Posts and Services",
        "source_url": "https://dopt.gov.in/sites/default/files/EWS_Instructions.pdf",
        "section_or_rule": "OM No. 36039/1/2019-Estt (Res)",
        "publication_date": "2019-01-31",
        "last_verified_date": None,
        "is_verified_source": False,
        "source_verification_status": "unverified",
    },
    "disability_certificate": {
        "issuing_authority": "Department of Empowerment of Persons with Disabilities, MSJE",
        "official_source_title": "Rights of Persons with Disabilities Rules & UDID Portal Standards",
        "source_url": "https://www.swavlambancard.gov.in/",
        "section_or_rule": "RPwD Act 2016, Section 58",
        "publication_date": "2017-06-15",
        "last_verified_date": None,
        "is_verified_source": False,
        "source_verification_status": "unverified",
    },
    "matriculation_certificate": {
        "issuing_authority": "Union Public Service Commission (UPSC) & Staff Selection Commission (SSC)",
        "official_source_title": "General Instructions to Candidates — Proof of Date of Birth",
        "source_url": "https://upsc.gov.in/examinations/general-instructions",
        "section_or_rule": "Notice Rule 4(A): Mandatory Proof of Date of Birth",
        "publication_date": "2024-02-14",
        "last_verified_date": None,
        "is_verified_source": False,
        "source_verification_status": "unverified",
    },
}


class DocumentChecklistService:
    """
    Intelligent supporting document checklist engine.
    Constructs an evidence-grounded checklist with strict provenance and human-in-the-loop tracking.
    """

    @classmethod
    def generate_checklist(
        cls,
        draft: FormDraftState,
        detected_form: Optional[DetectedFormStructure] = None,
        profile: Optional[ApplicantProfile] = None,
        session_field_mappings: Optional[List[Dict[str, Any]]] = None,
        checklist_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
        language: str = "en",
    ) -> DocumentChecklistResponse:
        """
        Generate an applicant-specific supporting document checklist.

        Parameters:
        -----------
        draft: FormDraftState
            Active form draft.
        detected_form: DetectedFormStructure, optional
            Detected template with OCR text lines and page instructions.
        profile: ApplicantProfile, optional
            Current applicant profile.
        session_field_mappings: List[Dict[str, Any]], optional
            Documents already ingested during earlier phases.
        checklist_overrides: Dict[str, Dict[str, Any]], optional
            Manual applicant status updates.
        language: str
            Language code ("en", "hi", "hinglish").

        Returns:
        --------
        DocumentChecklistResponse:
            Checklist items grounded in the 4-level evidence hierarchy.
        """
        overrides = checklist_overrides or {}
        lang = language.lower() if language in ("en", "hi", "hinglish") else "en"

        # Ingested documents index: doc_name -> filename
        existing_docs = cls._extract_existing_document_uploads(draft, session_field_mappings)

        # Scan detected form text for explicit instructions (Level 1 Evidence)
        explicit_form_instructions = cls._scan_form_for_document_instructions(detected_form)

        items: List[DocumentChecklistItem] = []

        # ---------------------------------------------------------------------
        # 1. Photograph & Signature Detection
        # ---------------------------------------------------------------------
        photo_sig_items = cls._evaluate_photo_and_signature(
            draft, explicit_form_instructions, existing_docs, overrides, lang
        )
        items.extend(photo_sig_items)

        # ---------------------------------------------------------------------
        # 2. Date of Birth Supporting Document
        # ---------------------------------------------------------------------
        dob_item = cls._evaluate_dob_document(
            draft, detected_form, explicit_form_instructions, existing_docs, overrides, lang
        )
        if dob_item:
            items.append(dob_item)

        # ---------------------------------------------------------------------
        # 3. Category / Caste Certificate (Reservation)
        # ---------------------------------------------------------------------
        caste_item = cls._evaluate_category_certificate(
            draft, profile, explicit_form_instructions, existing_docs, overrides, lang
        )
        if caste_item:
            items.append(caste_item)

        # ---------------------------------------------------------------------
        # 4. Identity Document (Aadhaar / PAN / Voter ID)
        # ---------------------------------------------------------------------
        ident_item = cls._evaluate_identity_document(
            draft, explicit_form_instructions, existing_docs, overrides, lang
        )
        if ident_item:
            items.append(ident_item)

        # ---------------------------------------------------------------------
        # 5. Educational / Academic Certificates
        # ---------------------------------------------------------------------
        acad_item = cls._evaluate_academic_document(
            draft, explicit_form_instructions, existing_docs, overrides, lang
        )
        if acad_item:
            items.append(acad_item)

        # ---------------------------------------------------------------------
        # 6. Disability / PwD / UDID Certificate (when relevant to form/profile)
        # ---------------------------------------------------------------------
        pwd_item = cls._evaluate_disability_document(
            draft, explicit_form_instructions, existing_docs, overrides, lang
        )
        if pwd_item:
            items.append(pwd_item)

        # ---------------------------------------------------------------------
        # 6. Any other explicit document instructions detected on form
        # ---------------------------------------------------------------------
        extra_items = cls._evaluate_extra_form_instructions(
            explicit_form_instructions, items, existing_docs, overrides, lang
        )
        items.extend(extra_items)

        # Tally metrics
        explicit_req = sum(1 for it in items if it.requirement_classification == ChecklistRequirementClassification.EXPLICITLY_REQUIRED)
        official_sup = sum(1 for it in items if it.requirement_classification == ChecklistRequirementClassification.OFFICIALLY_SUPPORTED)
        suggested = sum(1 for it in items if it.requirement_classification == ChecklistRequirementClassification.SUGGESTED_FOR_VERIFICATION)
        uploaded = sum(1 for it in items if it.verification_status in (DocumentVerificationStatus.UPLOADED, DocumentVerificationStatus.UNDER_REVIEW, DocumentVerificationStatus.VERIFIED))
        verified = sum(1 for it in items if it.verification_status == DocumentVerificationStatus.VERIFIED)
        pending_action = sum(1 for it in items if it.verification_status in (DocumentVerificationStatus.NOT_PROVIDED, DocumentVerificationStatus.REJECTED, DocumentVerificationStatus.EXPIRED, DocumentVerificationStatus.NEEDS_REPLACEMENT))

        return DocumentChecklistResponse(
            form_id=draft.form_id,
            filename=draft.filename,
            total_documents_identified=len(items),
            explicitly_required_count=explicit_req,
            officially_supported_count=official_sup,
            suggested_count=suggested,
            uploaded_count=uploaded,
            verified_count=verified,
            pending_action_count=pending_action,
            items=items,
        )

    # -------------------------------------------------------------------------
    # Evaluation Sub-Routines
    # -------------------------------------------------------------------------

    @classmethod
    def _evaluate_photo_and_signature(
        cls,
        draft: FormDraftState,
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> List[DocumentChecklistItem]:
        """Evaluate passport photograph and signature requirements."""
        results: List[DocumentChecklistItem] = []

        # Check for signature field
        sig_flds = [f for f in draft.fields if f.field_type == FormFieldType.SIGNATURE or "signature" in f.label.lower() or "हस्ताक्षर" in f.label]
        if sig_flds:
            chk_id = "chk_doc_signature"
            ovr = overrides.get(chk_id, {})

            # Check Level 1 Form Evidence
            form_ev = explicit_inst.get("signature")
            if form_ev or any(f.is_required for f in sig_flds):
                classif = ChecklistRequirementClassification.EXPLICITLY_REQUIRED
                level = ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE
                details = ChecklistEvidenceDetails(
                    page_number=form_ev.get("page", 1) if form_ev else sig_flds[0].page_number,
                    detected_instruction=form_ev.get("text", "Sign in the box provided") if form_ev else "Signature field explicitly marked required",
                    is_verified_source=False,
                )
            else:
                classif = ChecklistRequirementClassification.SUGGESTED_FOR_VERIFICATION
                level = ChecklistEvidenceLevel.LEVEL_3_GENERAL_GUIDANCE
                details = None

            v_status = cls._resolve_verification_status(ovr, existing_docs.get("signature"))
            uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("signature"))

            results.append(
                DocumentChecklistItem(
                    checklist_id=chk_id,
                    document_name="Scanned Applicant Signature",
                    document_category="signature",
                    related_field_ids=[f.field_id for f in sig_flds],
                    reason="Required to authenticate the declaration and personal statements made in the application.",
                    requirement_classification=classif,
                    evidence_level=level,
                    evidence_details=details,
                    verification_status=v_status,
                    uploaded_filename=uploaded_fn,
                    applicant_action="Upload a clean scanned copy of your official signature on white paper.",
                    confidence=0.95,
                    last_updated_at=time.time(),
                )
            )

        # Check for photograph instruction
        photo_ev = explicit_inst.get("photograph") or explicit_inst.get("photo")
        if photo_ev:
            chk_id = "chk_doc_photograph"
            ovr = overrides.get(chk_id, {})
            v_status = cls._resolve_verification_status(ovr, existing_docs.get("photograph"))
            uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("photograph"))

            results.append(
                DocumentChecklistItem(
                    checklist_id=chk_id,
                    document_name="Recent Passport Size Photograph",
                    document_category="photograph",
                    related_field_ids=[],
                    reason="Required for candidate visual verification on examination admit cards and attendance sheets.",
                    requirement_classification=ChecklistRequirementClassification.EXPLICITLY_REQUIRED,
                    evidence_level=ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE,
                    evidence_details=ChecklistEvidenceDetails(
                        page_number=photo_ev.get("page", 1),
                        detected_instruction=photo_ev.get("text", "Affix recent passport size photograph"),
                    ),
                    verification_status=v_status,
                    uploaded_filename=uploaded_fn,
                    applicant_action="Affix or upload a clear, recent color photograph with a light background.",
                    confidence=0.98,
                    last_updated_at=time.time(),
                )
            )

        return results

    @staticmethod
    def _localize(lang: str, en_text: str, hi_text: str, hinglish_text: str) -> str:
        """Select localized explanation text for English, Hindi, or Hinglish."""
        if lang == "hi":
            return hi_text
        if lang == "hinglish":
            return hinglish_text
        return en_text

    @classmethod
    def _evaluate_dob_document(
        cls,
        draft: FormDraftState,
        detected_form: Optional[DetectedFormStructure],
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> Optional[DocumentChecklistItem]:
        """
        Evaluate proof of date of birth without making false mandatory assumptions
        and without applying UPSC/SSC rules globally to unrelated forms.
        """
        dob_flds = [f for f in draft.fields if f.field_type == FormFieldType.DATE or "birth" in f.label.lower() or "dob" in f.label.lower() or "जन्म" in f.label]
        if not dob_flds:
            return None

        chk_id = "chk_doc_dob_proof"
        ovr = overrides.get(chk_id, {})

        # Level 1: Form explicitly requests certificate
        form_ev = explicit_inst.get("matriculation") or explicit_inst.get("birth_certificate") or explicit_inst.get("10th")
        if form_ev:
            classif = ChecklistRequirementClassification.EXPLICITLY_REQUIRED
            level = ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE
            details = ChecklistEvidenceDetails(
                page_number=form_ev.get("page", 1),
                detected_instruction=form_ev.get("text"),
                is_verified_source=False,
                source_verification_status="unverified",
            )
            reason = cls._localize(
                lang,
                "The uploaded form explicitly instructs candidates to enclose proof of Date of Birth.",
                "अपलोड किए गए फ़ॉर्म में जन्म तिथि का प्रमाण संलग्न करने का स्पष्ट निर्देश है।",
                "Uploaded form me Date of Birth proof attach karne ka explicit instruction hai.",
            )
        else:
            # Scope UPSC/SSC Rule 4(A) strictly to UPSC/SSC forms
            context_parts = [draft.filename or ""]
            if detected_form:
                context_parts.append(detected_form.filename or "")
                context_parts.append(detected_form.summary or "")
                for sec in detected_form.sections:
                    context_parts.append(sec.title_en or "")
            context_text = " ".join(context_parts).lower()
            is_upsc_or_ssc = any(k in context_text for k in ("upsc", "union public service", "ssc", "staff selection"))

            ref = OFFICIAL_KNOWLEDGE_GUIDELINES.get("matriculation_certificate")
            if is_upsc_or_ssc and ref and any(f.is_required for f in dob_flds):
                classif = ChecklistRequirementClassification.OFFICIALLY_SUPPORTED
                level = ChecklistEvidenceLevel.LEVEL_2_OFFICIAL_SOURCE
                details = ChecklistEvidenceDetails(
                    issuing_authority=ref["issuing_authority"],
                    official_source_title=ref["official_source_title"],
                    source_url=ref["source_url"],
                    section_or_rule=ref["section_or_rule"],
                    publication_date=ref["publication_date"],
                    last_verified_date=ref["last_verified_date"],
                    is_verified_source=False,
                    source_verification_status="unverified",
                )
                reason = cls._localize(
                    lang,
                    "Scoped UPSC/SSC recruitment instructions refer to a Matriculation certificate as proof of Date of Birth (external URL unverified).",
                    "यूपीएससी/एसएससी भर्ती निर्देशों के अनुसार जन्म तिथि के प्रमाण हेतु 10वीं का प्रमाणपत्र मान्य है (बाहरी लिंक असत्यापित)।",
                    "UPSC/SSC recruitment rules ke hisab se DOB proof ke liye Matriculation certificate reference hai (external URL unverified).",
                )
            else:
                # Level 3: Suggested for verification (do not impose UPSC/SSC rule on unrelated forms)
                classif = ChecklistRequirementClassification.SUGGESTED_FOR_VERIFICATION
                level = ChecklistEvidenceLevel.LEVEL_3_GENERAL_GUIDANCE
                details = None
                reason = cls._localize(
                    lang,
                    "A proof of birth document is suggested for verification; confirm exact accepted documents in the target institution's notice.",
                    "जन्म तिथि के सत्यापन के लिए प्रमाणपत्र रखने की सलाह दी जाती है; कृपया संबंधित संस्थान के निर्देशों की पुष्टि करें।",
                    "DOB verification ke liye birth proof rakhna suggested hai; exact requirement target institution ke notice se confirm karein.",
                )

        uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("matriculation") or existing_docs.get("marksheet"))
        v_status = cls._resolve_verification_status(ovr, uploaded_fn)

        return DocumentChecklistItem(
            checklist_id=chk_id,
            document_name="Class 10 Certificate / Birth Certificate (Proof of Date of Birth)",
            document_category="academic",
            related_field_ids=[f.field_id for f in dob_flds],
            reason=reason,
            requirement_classification=classif,
            evidence_level=level,
            evidence_details=details,
            verification_status=v_status,
            uploaded_filename=uploaded_fn,
            applicant_action=cls._localize(
                lang,
                "Keep your Class 10 certificate or official municipal birth certificate ready for verification.",
                "सत्यापन के लिए अपनी 10वीं की मार्कशीट या जन्म प्रमाणपत्र तैयार रखें।",
                "Verification ke liye Class 10 certificate ya birth certificate ready rakhein.",
            ),
            confidence=0.92,
            last_updated_at=time.time(),
        )

    @classmethod
    def _evaluate_category_certificate(
        cls,
        draft: FormDraftState,
        profile: Optional[ApplicantProfile],
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> Optional[DocumentChecklistItem]:
        """
        Evaluate caste / reservation certificate based on Level 1 form evidence first,
        then applicable reference guidelines. Never apply an unconditional global exemption.
        """
        cat_flds = [f for f in draft.fields if "category" in f.label.lower() or "caste" in f.label.lower() or "श्रेणी" in f.label]
        if not cat_flds:
            return None

        chk_id = "chk_doc_caste_cert"
        ovr = overrides.get(chk_id, {})

        # Determine applicant's category value
        val = None
        for f in cat_flds:
            if f.final_value:
                val = f.final_value.strip()
                break
        if not val and profile and profile.personal.category:
            val = profile.personal.category

        is_reserved = bool(val and val.lower() in ("obc", "sc", "st", "ews"))
        is_general = bool(val and val.lower() in ("general", "gen", "unreserved", "ur", "सामान्य"))
        form_ev = explicit_inst.get("caste") or explicit_inst.get("category_certificate") or explicit_inst.get("reservation")

        # 1. Level 1: Uploaded form instructions take top precedence
        if form_ev:
            classif = ChecklistRequirementClassification.EXPLICITLY_REQUIRED
            level = ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE
            details = ChecklistEvidenceDetails(
                page_number=form_ev.get("page", 1),
                detected_instruction=form_ev.get("text"),
                is_verified_source=False,
                source_verification_status="unverified",
            )
            reason = cls._localize(
                lang,
                "The uploaded form explicitly instructs candidates to attach a copy of their social category / reservation certificate.",
                "अपलोड किए गए फ़ॉर्म में जाति / श्रेणी प्रमाणपत्र संलग्न करने का स्पष्ट निर्देश है।",
                "Uploaded form me social category / reservation certificate attach karne ka explicit instruction hai.",
            )
        # 2. Level 2: Reserved category reference guideline (unverified live URL)
        elif is_reserved:
            ref = OFFICIAL_KNOWLEDGE_GUIDELINES.get("caste_certificate") if val.lower() != "ews" else OFFICIAL_KNOWLEDGE_GUIDELINES.get("ews_income_certificate")
            classif = ChecklistRequirementClassification.OFFICIALLY_SUPPORTED
            level = ChecklistEvidenceLevel.LEVEL_2_OFFICIAL_SOURCE
            details = ChecklistEvidenceDetails(
                issuing_authority=ref["issuing_authority"],
                official_source_title=ref["official_source_title"],
                source_url=ref["source_url"],
                section_or_rule=ref["section_or_rule"],
                publication_date=ref["publication_date"],
                last_verified_date=ref["last_verified_date"],
                is_verified_source=False,
                source_verification_status="unverified",
            )
            reason = cls._localize(
                lang,
                f"Reference DoPT reservation instructions indicate a valid {val.upper()} certificate is needed to claim reservation benefits (external URL unverified).",
                f"डीओपीटी संदर्भ दिशानिर्देशों के अनुसार {val.upper()} आरक्षण लाभ हेतु वैध प्रमाणपत्र आवश्यक है (बाहरी लिंक असत्यापित)।",
                f"DoPT reference guidelines ke hisab se {val.upper()} reservation claim ke liye valid certificate chahiye (external URL unverified).",
            )
        # 3. General/UR: Do not apply unconditional hardcoded exemption; require confirmation against form notice
        elif is_general:
            classif = ChecklistRequirementClassification.UNKNOWN
            level = ChecklistEvidenceLevel.LEVEL_4_INSUFFICIENT_EVIDENCE
            details = None
            reason = cls._localize(
                lang,
                "Applicant category is General/Unreserved. Caste reservation certificates are generally not applicable, but confirm against the specific form or scheme notice (e.g., EWS/domicile exceptions).",
                "आवेदक सामान्य (General) श्रेणी से हैं। सामान्यतः जाति प्रमाणपत्र लागू नहीं होता, परंतु कृपया विशिष्ट फ़ॉर्म या योजना के नियमों से पुष्टि करें।",
                "Applicant General/Unreserved category se hai. Generally caste certificate lagoo nahi hota, lekin specific form ya scheme notice se confirm karein.",
            )
        # 4. Unconfirmed category
        else:
            classif = ChecklistRequirementClassification.UNKNOWN
            level = ChecklistEvidenceLevel.LEVEL_4_INSUFFICIENT_EVIDENCE
            details = None
            reason = cls._localize(
                lang,
                "Category is unconfirmed. Check official guidelines to determine if reservation documentation is needed.",
                "श्रेणी की पुष्टि नहीं हुई है। कृपया आधिकारिक दिशानिर्देशों की जाँच करें।",
                "Category unconfirmed hai. Official guidelines check karein ki certificate chahiye ya nahi.",
            )

        uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("caste"))
        v_status = cls._resolve_verification_status(ovr, uploaded_fn)

        doc_title = f"{val.upper()} Category Certificate" if is_reserved else "Caste / Social Category Certificate"

        return DocumentChecklistItem(
            checklist_id=chk_id,
            document_name=doc_title,
            document_category="reservation",
            related_field_ids=[f.field_id for f in cat_flds],
            reason=reason,
            requirement_classification=classif,
            evidence_level=level,
            evidence_details=details,
            verification_status=v_status,
            uploaded_filename=uploaded_fn,
            applicant_action=cls._localize(
                lang,
                "Confirm applicability from the official notification; if claiming reservation, obtain a valid certificate from a competent authority.",
                "आधिकारिक अधिसूचना से आवश्यकता की पुष्टि करें; आरक्षण हेतु सक्षम प्राधिकारी का प्रमाणपत्र तैयार रखें।",
                "Official notification se applicability confirm karein; agar reservation claim kar rahe hain to valid certificate ready rakhein.",
            ),
            confidence=0.95 if is_reserved else 0.70,
            last_updated_at=time.time(),
        )

    @classmethod
    def _evaluate_identity_document(
        cls,
        draft: FormDraftState,
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> Optional[DocumentChecklistItem]:
        """Evaluate identity document requirement (Aadhaar / Photo ID)."""
        ident_flds = [f for f in draft.fields if "aadhaar" in f.label.lower() or "pan" in f.label.lower() or "identity" in f.section_type]
        if not ident_flds:
            return None

        chk_id = "chk_doc_identity_proof"
        ovr = overrides.get(chk_id, {})

        form_ev = explicit_inst.get("aadhaar") or explicit_inst.get("identity")
        if form_ev:
            classif = ChecklistRequirementClassification.EXPLICITLY_REQUIRED
            level = ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE
            details = ChecklistEvidenceDetails(
                page_number=form_ev.get("page", 1),
                detected_instruction=form_ev.get("text"),
            )
            reason = "The uploaded form explicitly requires attaching or verifying an official photo identity document."
        else:
            classif = ChecklistRequirementClassification.SUGGESTED_FOR_VERIFICATION
            level = ChecklistEvidenceLevel.LEVEL_3_GENERAL_GUIDANCE
            details = None
            reason = "Government exam centers require presenting the original photo identity card mentioned in the application."

        uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("aadhaar") or existing_docs.get("identity"))
        v_status = cls._resolve_verification_status(ovr, uploaded_fn)

        return DocumentChecklistItem(
            checklist_id=chk_id,
            document_name="Government Photo Identity Card (Aadhaar / Voter ID / PAN)",
            document_category="identity",
            related_field_ids=[f.field_id for f in ident_flds],
            reason=cls._localize(
                lang,
                reason,
                "आवेदन में दर्ज पहचान विवरण के सत्यापन हेतु मूल फोटो पहचान पत्र की आवश्यकता होती है।",
                "Application me enter ki gayi ID verify karne ke liye original photo ID card zaroori hota hai.",
            ),
            requirement_classification=classif,
            evidence_level=level,
            evidence_details=details,
            verification_status=v_status,
            uploaded_filename=uploaded_fn,
            applicant_action=cls._localize(
                lang,
                "Ensure your original photo ID is available and that the name matches your application exactly.",
                "सुनिश्चित करें कि मूल फोटो पहचान पत्र उपलब्ध है और नाम आवेदन से मेल खाता है।",
                "Check karein ki original photo ID available hai aur name application se match karta hai.",
            ),
            confidence=0.95,
            last_updated_at=time.time(),
        )

    @classmethod
    def _evaluate_academic_document(
        cls,
        draft: FormDraftState,
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> Optional[DocumentChecklistItem]:
        """Evaluate qualifying educational marksheet requirement."""
        acad_flds = [f for f in draft.fields if "academic" in f.section_type or "roll" in f.label.lower() or "board" in f.label.lower() or "marks" in f.label.lower()]
        if not acad_flds:
            return None

        chk_id = "chk_doc_qualifying_marksheet"
        ovr = overrides.get(chk_id, {})

        form_ev = explicit_inst.get("marksheet") or explicit_inst.get("degree") or explicit_inst.get("academic")
        if form_ev:
            classif = ChecklistRequirementClassification.EXPLICITLY_REQUIRED
            level = ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE
            details = ChecklistEvidenceDetails(
                page_number=form_ev.get("page", 1),
                detected_instruction=form_ev.get("text"),
            )
            reason = "The uploaded form explicitly specifies enclosing self-attested copies of qualifying examination marksheets."
        else:
            classif = ChecklistRequirementClassification.SUGGESTED_FOR_VERIFICATION
            level = ChecklistEvidenceLevel.LEVEL_3_GENERAL_GUIDANCE
            details = None
            reason = "Marksheet is required to corroborate marks, roll number, and passing year during document verification."

        uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("marksheet"))
        v_status = cls._resolve_verification_status(ovr, uploaded_fn)

        return DocumentChecklistItem(
            checklist_id=chk_id,
            document_name="Qualifying Examination Marksheet / Passing Certificate",
            document_category="academic",
            related_field_ids=[f.field_id for f in acad_flds],
            reason=cls._localize(
                lang,
                reason,
                "शैक्षणिक योग्यता, अंक और उत्तीर्ण वर्ष की पुष्टि के लिए अंकतालिका की आवश्यकता होती है।",
                "Marks, roll number aur passing year verify karne ke liye marksheet required hoti hai.",
            ),
            requirement_classification=classif,
            evidence_level=level,
            evidence_details=details,
            verification_status=v_status,
            uploaded_filename=uploaded_fn,
            applicant_action=cls._localize(
                lang,
                "Prepare self-attested photocopies of your final consolidated marksheet.",
                "अपनी अंतिम अंकतालिका की स्व-सत्यापित प्रतियां तैयार रखें।",
                "Final consolidated marksheet ki self-attested photocopies ready rakhein.",
            ),
            confidence=0.90,
            last_updated_at=time.time(),
        )

    @classmethod
    def _evaluate_disability_document(
        cls,
        draft: FormDraftState,
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> Optional[DocumentChecklistItem]:
        """Evaluate PwD / UDID disability certificate only when relevant to the form."""
        pwd_flds = [
            f for f in draft.fields
            if any(k in f.label.lower() for k in ("disability", "pwd", "divyang", "udid", "handicap"))
            or "दिव्यांग" in f.label
        ]
        form_ev = explicit_inst.get("disability")
        if not pwd_flds and not form_ev:
            return None

        chk_id = "chk_doc_disability_cert"
        ovr = overrides.get(chk_id, {})

        if form_ev:
            classif = ChecklistRequirementClassification.EXPLICITLY_REQUIRED
            level = ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE
            details = ChecklistEvidenceDetails(
                page_number=form_ev.get("page", 1),
                detected_instruction=form_ev.get("text"),
                is_verified_source=False,
                source_verification_status="unverified",
            )
            reason = cls._localize(
                lang,
                "The uploaded form explicitly instructs attaching a Disability / UDID certificate.",
                "अपलोड किए गए फ़ॉर्म में दिव्यांगता / UDID प्रमाणपत्र संलग्न करने का स्पष्ट निर्देश है।",
                "Uploaded form me Disability / UDID certificate attach karne ka explicit instruction hai.",
            )
        else:
            ref = OFFICIAL_KNOWLEDGE_GUIDELINES.get("disability_certificate")
            classif = ChecklistRequirementClassification.OFFICIALLY_SUPPORTED
            level = ChecklistEvidenceLevel.LEVEL_2_OFFICIAL_SOURCE
            details = ChecklistEvidenceDetails(
                issuing_authority=ref["issuing_authority"],
                official_source_title=ref["official_source_title"],
                source_url=ref["source_url"],
                section_or_rule=ref["section_or_rule"],
                publication_date=ref["publication_date"],
                last_verified_date=ref["last_verified_date"],
                is_verified_source=False,
                source_verification_status="unverified",
            )
            reason = cls._localize(
                lang,
                "Reference RPwD Act 2016 standards indicate a valid Disability / UDID certificate is required if claiming PwD provisions (external URL unverified).",
                "RPwD अधिनियम 2016 के संदर्भ मानकों के अनुसार दिव्यांगजन लाभ हेतु वैध UDID प्रमाणपत्र आवश्यक है (बाहरी लिंक असत्यापित)।",
                "RPwD Act 2016 reference ke hisab se PwD benefit claim karne par valid Disability / UDID certificate chahiye (external URL unverified).",
            )

        uploaded_fn = ovr.get("uploaded_filename", existing_docs.get("disability"))
        v_status = cls._resolve_verification_status(ovr, uploaded_fn)

        return DocumentChecklistItem(
            checklist_id=chk_id,
            document_name="Disability Certificate / UDID Card",
            document_category="reservation",
            related_field_ids=[f.field_id for f in pwd_flds],
            reason=reason,
            requirement_classification=classif,
            evidence_level=level,
            evidence_details=details,
            verification_status=v_status,
            uploaded_filename=uploaded_fn,
            applicant_action=cls._localize(
                lang,
                "Keep your valid UDID card or medical board disability certificate ready if applicable.",
                "यदि लागू हो तो अपना वैध UDID कार्ड या दिव्यांगता प्रमाणपत्र तैयार रखें।",
                "Agar applicable ho to valid UDID card ya disability certificate ready rakhein.",
            ),
            confidence=0.90,
            last_updated_at=time.time(),
        )

    @classmethod
    def _evaluate_extra_form_instructions(
        cls,
        explicit_inst: Dict[str, Dict[str, Any]],
        existing_items: List[DocumentChecklistItem],
        existing_docs: Dict[str, str],
        overrides: Dict[str, Dict[str, Any]],
        lang: str,
    ) -> List[DocumentChecklistItem]:
        """Add any additional explicit document attachments detected in form OCR instructions."""
        extra: List[DocumentChecklistItem] = []
        covered_keys = {"photograph", "photo", "signature", "matriculation", "birth_certificate", "10th", "caste", "category_certificate", "reservation", "aadhaar", "identity", "marksheet", "degree", "academic", "disability"}

        for k, info in explicit_inst.items():
            if k not in covered_keys:
                chk_id = f"chk_doc_custom_{k}"
                ovr = overrides.get(chk_id, {})
                uploaded_fn = ovr.get("uploaded_filename", existing_docs.get(k))
                v_status = cls._resolve_verification_status(ovr, uploaded_fn)

                extra.append(
                    DocumentChecklistItem(
                        checklist_id=chk_id,
                        document_name=f"Supporting Document: {k.replace('_', ' ').title()}",
                        document_category="other",
                        related_field_ids=[],
                        reason=f"Detected instruction on page {info.get('page', 1)}: '{info.get('text')}'",
                        requirement_classification=ChecklistRequirementClassification.EXPLICITLY_REQUIRED,
                        evidence_level=ChecklistEvidenceLevel.LEVEL_1_FORM_EVIDENCE,
                        evidence_details=ChecklistEvidenceDetails(
                            page_number=info.get("page", 1),
                            detected_instruction=info.get("text"),
                        ),
                        verification_status=v_status,
                        uploaded_filename=uploaded_fn,
                        applicant_action=f"Enclose document as instructed on page {info.get('page', 1)}.",
                        confidence=0.95,
                        last_updated_at=time.time(),
                    )
                )

        return extra

    # -------------------------------------------------------------------------
    # Text Analysis & Scanning Helpers
    # -------------------------------------------------------------------------

    @classmethod
    def _scan_form_for_document_instructions(
        cls, detected_form: Optional[DetectedFormStructure]
    ) -> Dict[str, Dict[str, Any]]:
        """
        Scan form OCR lines and instructions for explicit document attachment directives.
        Example triggers: 'Enclose copy of...', 'Attach self-attested...', 'Affix photograph'
        """
        instructions: Dict[str, Dict[str, Any]] = {}
        if not detected_form:
            return instructions

        # Patterns for document instructions
        patterns = {
            "photograph": r"(affix|paste|attach|upload)\s+(recent\s+)?(passport|photo|photograph)",
            "signature": r"(affix|put|sign|upload)\s+(your\s+)?signature",
            "caste": r"(attach|enclose|submit|upload)\s+(copy\s+of\s+)?(caste|category|sc|st|obc|ews)\s+certificate",
            "matriculation": r"(attach|enclose|submit|upload)\s+(copy\s+of\s+)?(matriculation|10th|class\s*10|secondary)\s+(certificate|marksheet)",
            "marksheet": r"(attach|enclose|submit|upload)\s+(self-attested\s+)?(copy\s+of\s+)?(marksheet|degree|diploma)",
            "aadhaar": r"(attach|enclose|submit|upload)\s+(copy\s+of\s+)?aadhaar(\s+card)?",
            "domicile": r"(attach|enclose|submit|upload)\s+(copy\s+of\s+)?(domicile|prc|residential)\s+certificate",
            "income": r"(attach|enclose|submit|upload)\s+(copy\s+of\s+)?income\s+certificate",
            "disability": r"(attach|enclose|submit|upload)\s+(copy\s+of\s+)?(disability|pwd|udid)\s+(certificate|card)",
        }

        # Scan section titles and raw labels
        for sec in detected_form.sections:
            for f in sec.fields:
                raw = f.label_raw.lower()
                for key, pat in patterns.items():
                    if re.search(pat, raw):
                        instructions[key] = {
                            "text": f.label_raw,
                            "page": f.page_number,
                        }

        return instructions

    @classmethod
    def _extract_existing_document_uploads(
        cls,
        draft: FormDraftState,
        session_field_mappings: Optional[List[Dict[str, Any]]],
    ) -> Dict[str, str]:
        """Identify which documents have already been uploaded in this session."""
        docs: Dict[str, str] = {}

        # 1. From field provenances
        for fld in draft.fields:
            if fld.provenance and fld.provenance.source_document:
                doc_name = fld.provenance.source_document.lower()
                if "aadhaar" in doc_name:
                    docs["aadhaar"] = fld.provenance.source_document
                elif "marksheet" in doc_name or "10th" in doc_name or "matric" in doc_name:
                    docs["marksheet"] = fld.provenance.source_document
                    docs["matriculation"] = fld.provenance.source_document
                elif "caste" in doc_name:
                    docs["caste"] = fld.provenance.source_document

        # 2. From session field mappings
        if session_field_mappings:
            for m in session_field_mappings:
                s_doc = m.get("source_document") or (m.source_document if hasattr(m, "source_document") else None)
                if s_doc:
                    s_lower = str(s_doc).lower()
                    if "aadhaar" in s_lower:
                        docs["aadhaar"] = str(s_doc)
                    elif "marksheet" in s_lower or "10th" in s_lower:
                        docs["marksheet"] = str(s_doc)
                    elif "caste" in s_lower:
                        docs["caste"] = str(s_doc)

        return docs

    @classmethod
    def _resolve_verification_status(
        cls,
        override: Dict[str, Any],
        uploaded_filename: Optional[str],
    ) -> DocumentVerificationStatus:
        """
        Resolve verification status:
        - Manual overrides take precedence (e.g. citizen marked uploaded, verified, rejected).
        - Existing uploaded files transition to UPLOADED or UNDER_REVIEW.
        - Otherwise NOT_PROVIDED.
        """
        if override and "status" in override:
            try:
                return DocumentVerificationStatus(override["status"])
            except ValueError:
                pass

        if uploaded_filename:
            return DocumentVerificationStatus.UPLOADED

        return DocumentVerificationStatus.NOT_PROVIDED
