"""
Smart Form Section Understanding Service for FormSaathi AI.
Classifies complex Indian government application forms and educational documents
into standardized, explainable semantic sections supporting English, Hindi, and Hinglish.

Recognized Standard Sections:
  1. Personal Information (व्यक्तिगत विवरण)
  2. Contact Information (संपर्क विवरण)
  3. Educational Qualifications (शैक्षणिक योग्यता)
  4. Category and Reservation Details (वर्ग एवं आरक्षण विवरण)
  5. Domicile and Residence Details (मूल निवास विवरण)
  6. Family Information (पारिवारिक विवरण)
  7. Income Information (आय संबंधी विवरण)
  8. Declaration and Consent (घोषणा एवं सहमति)
  9. Supporting Documents (संलग्न दस्तावेज)
  10. Unknown / Unclassified (अवर्गीकृत)
"""

import re
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from pydantic import BaseModel, Field


class FormSectionType(str, Enum):
    PERSONAL_INFO = "personal_information"
    CONTACT_INFO = "contact_information"
    EDUCATIONAL_QUALIFICATIONS = "educational_qualifications"
    RESERVATION_CATEGORY = "reservation_category"
    DOMICILE_RESIDENCE = "domicile_residence"
    FAMILY_INFO = "family_information"
    INCOME_INFO = "income_information"
    DECLARATION_CONSENT = "declaration_consent"
    SUPPORTING_DOCS = "supporting_documents"
    UNKNOWN = "unknown_unclassified"


SECTION_METADATA: Dict[FormSectionType, Dict[str, str]] = {
    FormSectionType.PERSONAL_INFO: {
        "title_en": "Personal Information",
        "title_hi": "व्यक्तिगत विवरण",
        "description": "Applicant basic identity, name, date of birth, gender, and nationality."
    },
    FormSectionType.CONTACT_INFO: {
        "title_en": "Contact Information",
        "title_hi": "संपर्क विवरण",
        "description": "Mobile number, email address, postal address, district, state, and PIN code."
    },
    FormSectionType.EDUCATIONAL_QUALIFICATIONS: {
        "title_en": "Educational Qualifications",
        "title_hi": "शैक्षणिक योग्यता",
        "description": "Board/university exams, roll numbers, passing years, marks, and percentages."
    },
    FormSectionType.RESERVATION_CATEGORY: {
        "title_en": "Category and Reservation Details",
        "title_hi": "वर्ग एवं आरक्षण विवरण",
        "description": "Social reservation categories (General, OBC, SC, ST, EWS) and quotas."
    },
    FormSectionType.DOMICILE_RESIDENCE: {
        "title_en": "Domicile and Residence Details",
        "title_hi": "मूल निवास विवरण",
        "description": "State of eligibility, permanent residence verification, and domicile proof."
    },
    FormSectionType.FAMILY_INFO: {
        "title_en": "Family Information",
        "title_hi": "पारिवारिक विवरण",
        "description": "Father's name, mother's name, and legal guardian details."
    },
    FormSectionType.INCOME_INFO: {
        "title_en": "Income Information",
        "title_hi": "आय संबंधी विवरण",
        "description": "Annual household income, certificate issuance, and BPL/EWS verification."
    },
    FormSectionType.DECLARATION_CONSENT: {
        "title_en": "Declaration and Consent",
        "title_hi": "घोषणा एवं सहमति",
        "description": "Legal declaration of authenticity, date, place, and applicant signature."
    },
    FormSectionType.SUPPORTING_DOCS: {
        "title_en": "Supporting Documents",
        "title_hi": "संलग्न दस्तावेज",
        "description": "Checklist of attached certificates, marksheets, and identity proofs."
    },
    FormSectionType.UNKNOWN: {
        "title_en": "Unclassified Section",
        "title_hi": "अवर्गीकृत भाग",
        "description": "Content with insufficient semantic confidence to assign a formal section."
    }
}


SECTION_KEYWORDS: Dict[FormSectionType, List[str]] = {
    FormSectionType.PERSONAL_INFO: [
        "candidate name", "applicant name", "full name", "first name", "last name",
        "date of birth", "dob", "gender", "male", "female", "transgender",
        "marital status", "nationality", "religion", "aadhaar", "pan card", "personal", "profile",
        "नाम", "विद्यार्थी का नाम", "आवेदक का नाम", "जन्म तिथि", "जन्म तारीख", "लिंग",
        "पुरुष", "महिला", "वैवाहिक स्थिति", "राष्ट्रीयता", "धर्म"
    ],
    FormSectionType.CONTACT_INFO: [
        "contact", "phone", "mobile", "telephone", "email", "address", "permanent address",
        "correspondence address", "present address", "district", "city", "state",
        "pincode", "pin code", "postal code", "house no", "street", "post office", "address details",
        "संपर्क", "मोबाइल", "फोन", "ईमेल", "पता", "पत्राचार का पता", "स्थायी पता",
        "जिला", "राज्य", "पिन कोड", "डाकघर"
    ],
    FormSectionType.EDUCATIONAL_QUALIFICATIONS: [
        "education", "qualification", "class 10", "class 12", "matriculation", "secondary",
        "high school", "senior secondary", "graduation", "degree", "board", "university",
        "cbse", "icse", "state board", "roll no", "roll number", "passing year", "year of passing",
        "marks obtained", "maximum marks", "percentage", "cgpa", "grade", "division", "subject",
        "शैक्षणिक योग्यता", "शिक्षा", "माध्यमिक", "उच्च माध्यमिक", "अनुक्रमांक", "बोर्ड",
        "उत्तीर्ण वर्ष", "प्राप्तांक", "पूर्णांक", "प्रतिशत", "श्रेणी", "विषय"
    ],
    FormSectionType.RESERVATION_CATEGORY: [
        "category", "caste", "reservation", "general", "unreserved", "ur", "obc",
        "other backward class", "sc", "scheduled caste", "st", "scheduled tribe",
        "ews", "economically weaker section", "non-creamy layer", "creamy layer",
        "sub-caste", "pwd", "disability", "physically handicapped", "quota", "ex-servicemen",
        "वर्ग", "जाति", "आरक्षण", "सामान्य", "अन्य पिछड़ा वर्ग", "अनुसूचित जाति",
        "अनुसूचित जनजाति", "आर्थिक रूप से कमजोर वर्ग", "गैर-क्रीमी लेयर", "दिव्यांग", "उप-जाति",
        "विशेष योग्यजन", "दिव्यांगता"
    ],
    FormSectionType.DOMICILE_RESIDENCE: [
        "domicile", "residence", "resident", "state of eligibility", "native state",
        "domicile certificate", "residential certificate", "issuing authority", "tehsil",
        "duration of stay", "bonafide resident", "local resident",
        "अधिवास", "मूल निवास", "स्थायी निवासी", "निवास प्रमाण पत्र", "प्रमाण पत्र संख्या", "तहसील"
    ],
    FormSectionType.FAMILY_INFO: [
        "father", "father's name", "fathers name", "mother", "mother's name", "mothers name",
        "guardian", "guardian's name", "spouse", "parent details", "occupation of father",
        "पिता", "पिता का नाम", "माता", "माता का नाम", "अभिभावक", "अभिभावक का नाम", "पति/पत्नी"
    ],
    FormSectionType.INCOME_INFO: [
        "family income", "annual income", "household income", "income certificate",
        "gross annual income", "issuing officer", "tehsildar", "revenue officer", "bpl",
        "below poverty line", "salary", "agricultural income", "income from all sources",
        "पारिवारिक आय", "वार्षिक आय", "आय प्रमाण पत्र", "सकल वार्षिक आय", "तहसीलदार",
        "बीपीएल", "गरीबी रेखा"
    ],
    FormSectionType.DECLARATION_CONSENT: [
        "declaration", "undertaking", "consent", "i hereby declare", "solemn affirmation",
        "true and correct", "place", "date", "signature of applicant", "signature of candidate",
        "signature of parent", "thumb impression", "agree to the terms", "terms and conditions",
        "घोषणा", "वचनबद्धता", "सहमति", "मैं एतद्द्वारा घोषणा करता", "सत्य और सही",
        "स्थान", "दिनांक", "आवेदक के हस्ताक्षर", "हस्ताक्षर", "शपथ पत्र"
    ],
    FormSectionType.SUPPORTING_DOCS: [
        "documents enclosed", "enclosures", "list of documents", "attached documents",
        "photocopy", "self-attested", "marksheet copy", "certificate copy", "id proof",
        "upload photo", "signature upload", "annexure",
        "संलग्नक", "संलग्न दस्तावेज", "प्रमाण पत्रों की सूची", "स्वप्रमाणित प्रति", "अनुलग्नक"
    ]
}


class ClassifiedSection(BaseModel):
    """Semantic section extracted and classified from document text."""
    section_type: FormSectionType
    title_en: str
    title_hi: str
    confidence: float
    detected_keywords: List[str]
    line_start_idx: int
    line_end_idx: int
    page_number: int = 1
    extracted_lines: List[str]
    explanation: str


class FormUnderstandingResult(BaseModel):
    """Full document structural classification response."""
    document_name: str
    total_lines: int
    total_sections_detected: int
    sections: List[ClassifiedSection]
    overall_classification_confidence: float
    summary: str


def _score_text_for_section(text: str, section_type: FormSectionType) -> Tuple[float, List[str]]:
    """
    Compute heuristic match score (0.0 to 1.0) and matched keywords for a section type.
    """
    text_lower = text.lower()
    keywords = SECTION_KEYWORDS.get(section_type, [])
    matched_kw: List[str] = []

    for kw in keywords:
        pattern = r"\b" + re.escape(kw) + r"\b" if re.match(r"^[A-Za-z0-9]", kw) else re.escape(kw)
        if re.search(pattern, text_lower):
            matched_kw.append(kw)

    if not matched_kw:
        return 0.0, []

    # Score based on number and diversity of detected keywords
    raw_score = min(1.0, 0.40 + (len(matched_kw) * 0.15))
    return round(raw_score, 2), matched_kw


def classify_form_sections(
    lines: List[str],
    document_name: str = "document",
    page_number: int = 1,
    min_confidence: float = 0.40
) -> FormUnderstandingResult:
    """
    Intelligently segment and classify document lines into standard Indian form sections.
    Operates on sliding line blocks to detect headers and contiguous field clusters.
    """
    if not lines or len(lines) == 0:
        return FormUnderstandingResult(
            document_name=document_name,
            total_lines=0,
            total_sections_detected=0,
            sections=[],
            overall_classification_confidence=0.0,
            summary="Empty document: No text lines available to classify form sections."
        )

    sections: List[ClassifiedSection] = []
    total_lines = len(lines)

    # Strategy: Group lines into semantic chunks (windows of 2-5 lines)
    # or identify section headers and partition content accordingly.
    window_size = 4
    step = 2

    # Step 1: Score sliding windows
    candidates: List[Tuple[int, int, FormSectionType, float, List[str]]] = []

    i = 0
    while i < total_lines:
        window_end = min(i + window_size, total_lines)
        window_text = " ".join(lines[i:window_end])

        best_sec = FormSectionType.UNKNOWN
        best_score = 0.0
        best_kws: List[str] = []

        for sec_type in SECTION_KEYWORDS.keys():
            score, kws = _score_text_for_section(window_text, sec_type)
            if score > best_score:
                best_score = score
                best_sec = sec_type
                best_kws = kws

        if best_score >= min_confidence and best_sec != FormSectionType.UNKNOWN:
            candidates.append((i, window_end, best_sec, best_score, best_kws))

        i += step

    # Step 2: Merge overlapping or contiguous candidates of the same section type
    merged_sections: List[ClassifiedSection] = []

    # Fallback to whole-document section scoring if windowing is too sparse
    if not candidates:
        full_doc_text = " ".join(lines)
        for sec_type in SECTION_KEYWORDS.keys():
            score, kws = _score_text_for_section(full_doc_text, sec_type)
            if score >= min_confidence:
                meta = SECTION_METADATA[sec_type]
                explanation = (
                    f"Identified {meta['title_en']} from document text matching "
                    f"keywords: {', '.join(kws[:5])}."
                )
                merged_sections.append(
                    ClassifiedSection(
                        section_type=sec_type,
                        title_en=meta["title_en"],
                        title_hi=meta["title_hi"],
                        confidence=score,
                        detected_keywords=kws,
                        line_start_idx=0,
                        line_end_idx=total_lines,
                        page_number=page_number,
                        extracted_lines=lines[:10],
                        explanation=explanation
                    )
                )
    else:
        # Group candidates by section type and consolidate line bounds
        sec_buckets: Dict[FormSectionType, Dict[str, Any]] = {}
        for start, end, sec_type, score, kws in candidates:
            if sec_type not in sec_buckets:
                sec_buckets[sec_type] = {
                    "start": start,
                    "end": end,
                    "scores": [score],
                    "keywords": set(kws)
                }
            else:
                sec_buckets[sec_type]["start"] = min(sec_buckets[sec_type]["start"], start)
                sec_buckets[sec_type]["end"] = max(sec_buckets[sec_type]["end"], end)
                sec_buckets[sec_type]["scores"].append(score)
                sec_buckets[sec_type]["keywords"].update(kws)

        for sec_type, data in sec_buckets.items():
            meta = SECTION_METADATA[sec_type]
            kws_list = sorted(list(data["keywords"]))
            avg_score = round(sum(data["scores"]) / len(data["scores"]), 2)
            sub_lines = lines[data["start"]:data["end"]]
            explanation = (
                f"Identified {meta['title_en']} ({meta['title_hi']}) covering lines "
                f"{data['start']+1} to {data['end']} based on detected terms: {', '.join(kws_list[:5])}."
            )
            merged_sections.append(
                ClassifiedSection(
                    section_type=sec_type,
                    title_en=meta["title_en"],
                    title_hi=meta["title_hi"],
                    confidence=avg_score,
                    detected_keywords=kws_list,
                    line_start_idx=data["start"],
                    line_end_idx=data["end"],
                    page_number=page_number,
                    extracted_lines=sub_lines,
                    explanation=explanation
                )
            )

    # If still no recognized section, return UNKNOWN
    if not merged_sections:
        meta = SECTION_METADATA[FormSectionType.UNKNOWN]
        merged_sections.append(
            ClassifiedSection(
                section_type=FormSectionType.UNKNOWN,
                title_en=meta["title_en"],
                title_hi=meta["title_hi"],
                confidence=0.10,
                detected_keywords=[],
                line_start_idx=0,
                line_end_idx=total_lines,
                page_number=page_number,
                extracted_lines=lines[:5],
                explanation="Content did not match any standard public service form section keywords with sufficient confidence."
            )
        )

    # Sort sections by occurrence
    merged_sections.sort(key=lambda s: s.line_start_idx)

    # Document summary
    sec_names = [s.title_en for s in merged_sections if s.section_type != FormSectionType.UNKNOWN]
    avg_conf = round(sum(s.confidence for s in merged_sections) / len(merged_sections), 2)

    if sec_names:
        summary = f"Detected {len(sec_names)} form section(s): {', '.join(sec_names)}."
    else:
        summary = "Document layout is unclassified or generic text."

    return FormUnderstandingResult(
        document_name=document_name,
        total_lines=total_lines,
        total_sections_detected=len(merged_sections),
        sections=merged_sections,
        overall_classification_confidence=avg_conf,
        summary=summary
    )
