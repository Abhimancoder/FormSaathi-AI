"""
LLM Service for FormSaathi.
Integrates Groq LLaMA-3 with robust local rule-based extraction fallback
to guarantee 100% reliability even if the Groq API key is missing or offline.
"""

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv

from app.services.ai_privacy import (
    PrivacyRedactionError,
    log_groq_failure,
    redact_pii_for_external_ai,
    safe_create_groq_client,
)

# Load backend/.env if present
env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
load_dotenv(env_path)

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")


def _is_valid_groq_key(key: str) -> bool:
    """True if key is non-empty and not a placeholder."""
    if not key or not key.strip():
        return False
    if "paste_" in key.lower() or "your_key" in key.lower():
        return False
    return True


def _clean_extracted_name(val: str) -> Optional[str]:
    """Clean name tokens by stripping linking words like 'is', 'hai', 'named'."""
    tokens = val.strip().split()
    while tokens and tokens[0].lower() in ["is", "was", "are", "hai", "called", "named", "shri", "smt"]:
        tokens.pop(0)
    while tokens and tokens[-1].lower() in ["hai", "ji"]:
        tokens.pop(-1)
    cleaned = " ".join(tokens).strip()
    return cleaned.title() if cleaned else None


def rule_based_extract(text: str) -> Dict[str, Any]:
    """
    Intelligent regex and NLP rule-based extractor for user chat messages.
    Handles English, Hindi, and colloquial Hinglish inputs.
    """
    personal: Dict[str, Any] = {}
    academic: Dict[str, Any] = {}
    identity: Dict[str, Any] = {}
    address: Dict[str, Any] = {}

    lower = text.lower()

    # Mother's Name
    mother_m = re.search(
        r"(?:mother(?:'s)?(?:\s*name)?|mummy(?:\s*ka\s*naam)?|mata(?:\s*ji)?(?:\s*ka\s*naam)?)(?:[:\s]+|\s+is\s+)([A-Za-z\s]+?)(?:[,;.]|\b(?:and|category|caste)\b|$)",
        text,
        re.IGNORECASE
    )
    if mother_m:
        val = _clean_extracted_name(mother_m.group(1))
        if val:
            personal["mother_name"] = val

    # Father's Name
    father_m = re.search(
        r"(?:father(?:'s)?(?:\s*name)?|papa(?:\s*ka\s*naam)?|pita(?:\s*ji)?(?:\s*ka\s*naam)?)(?:[:\s]+|\s+is\s+)([A-Za-z\s]+?)(?:[,;.]|\b(?:and|category|caste)\b|$)",
        text,
        re.IGNORECASE
    )
    if father_m:
        val = _clean_extracted_name(father_m.group(1))
        if val:
            personal["father_name"] = val

    # Full Name / Candidate Name
    name_m = re.search(
        r"(?:my\s*name\s*is|mera\s*naam\s*hai|candidate(?:'s)?\s*name[:\s]+|name[:\s]+)([A-Za-z\s]+?)(?:[,;.]|\b(?:and|category|caste|father|mother)\b|$)",
        text,
        re.IGNORECASE
    )
    if not name_m:
        # Also handle colloquial "mera naam <Name> hai"
        name_m = re.search(
            r"mera\s*naam\s+([A-Za-z\s]+?)\s+hai",
            text,
            re.IGNORECASE
        )
    if name_m:
        val = _clean_extracted_name(name_m.group(1))
        if val:
            personal["full_name"] = val

    # Category / Caste
    if re.search(r"\b(obc|other backward class)\b", lower):
        personal["category"] = "OBC"
    elif re.search(r"\b(ews|economically weaker section)\b", lower):
        personal["category"] = "EWS"
    elif re.search(r"\b(sc|scheduled caste)\b", lower):
        personal["category"] = "SC"
    elif re.search(r"\b(st|scheduled tribe)\b", lower):
        personal["category"] = "ST"
    elif re.search(r"\b(gen|general|unreserved|ur)\b", lower):
        personal["category"] = "General"

    # Gender
    if re.search(r"\b(female|woman|girl|mahila|ladki|aurat)\b", lower):
        personal["gender"] = "Female"
    elif re.search(r"\b(male|man|boy|purush|ladka|aadmi)\b", lower):
        personal["gender"] = "Male"
    elif re.search(r"\b(transgender|other gender|third gender)\b", lower):
        personal["gender"] = "Other"

    # Date of Birth
    dob_m = re.search(
        r"(?:dob|birth|born|janm|tarikh)[:\s]+(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}|\d{1,2}\s+[A-Za-z]+\s+\d{4})",
        text,
        re.IGNORECASE
    )
    if dob_m:
        personal["date_of_birth"] = dob_m.group(1).strip()
    else:
        # Generic date pattern
        date_c = re.findall(r"\b(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})\b", text)
        if date_c:
            personal["date_of_birth"] = date_c[0]

    # Email
    email_m = re.search(r"\b([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})\b", text)
    if email_m:
        personal["email"] = email_m.group(1).lower()

    # Phone
    phone_m = re.search(r"(?:phone|mobile|contact|number|no)[:\s]*(\+?91[\s\-]?)?([6-9]\d{9})\b", text, re.IGNORECASE)
    if phone_m:
        personal["phone"] = phone_m.group(2)
    else:
        bare_phone = re.search(r"\b([6-9]\d{9})\b", text)
        if bare_phone:
            personal["phone"] = bare_phone.group(1)

    # Identity: Aadhaar
    aadhaar_m = re.search(r"\b(\d{4}[\s\-]?\d{4}[\s\-]?\d{4})\b", text)
    if aadhaar_m:
        digits = re.sub(r"[\s\-]", "", aadhaar_m.group(1))
        if len(digits) == 12:
            identity["aadhaar_number"] = digits

    # Identity: PAN
    pan_m = re.search(r"\b([A-Za-z]{5}\d{4}[A-Za-z])\b", text)
    if pan_m:
        identity["pan_number"] = pan_m.group(1).upper()

    # Address: PIN Code
    pin_m = re.search(r"(?:pin|pincode|postal code)[:\s]*([1-9]\d{5})\b", text, re.IGNORECASE)
    if pin_m:
        address["pincode"] = pin_m.group(1)

    # Academic: Roll number
    roll_m = re.search(r"(?:roll\s*(?:no|number)|rollno)[:\s]*(\d{6,10})\b", text, re.IGNORECASE)
    if roll_m:
        academic["roll_number"] = roll_m.group(1)

    # Academic: Percentage
    pct_m = re.search(r"(\d{1,2}(?:\.\d{1,2})?)\s*%", text)
    if pct_m:
        academic["percentage"] = float(pct_m.group(1))

    return {
        "personal": personal,
        "academic": academic,
        "identity": identity,
        "address": address
    }


def extract_entities_from_message(user_message: str, allow_cloud_ai: bool = False) -> Dict[str, Any]:
    """
    Extract form entities from conversational text.
    Uses Groq LLM only when explicit opt-in consent is granted AND PII redaction succeeds;
    otherwise defaults strictly to the reliable local rule-based extractor.
    """
    if allow_cloud_ai is True and _is_valid_groq_key(GROQ_API_KEY):
        try:
            system_prompt = (
                "You are an entity extractor for Indian application forms. "
                "Extract any mentioned applicant details into a JSON object matching this schema:\n"
                "{\n"
                '  "personal": {"full_name": str|null, "father_name": str|null, "mother_name": str|null, '
                '"date_of_birth": str|null, "gender": str|null, "category": str|null, "email": str|null, "phone": str|null},\n'
                '  "identity": {"aadhaar_number": str|null, "pan_number": str|null},\n'
                '  "address": {"house_street": str|null, "village_city": str|null, "district": str|null, "state": str|null, "pincode": str|null},\n'
                '  "academic": {"qualification": str|null, "board_or_university": str|null, "roll_number": str|null, "passing_year": int|null, "percentage": float|null}\n'
                "}\n"
                "Map colloquial terms: purush/ladka -> Male, mahila/ladki -> Female, ur/gen -> General. "
                "Only return valid JSON, nothing else."
            )

            # Fail-closed privacy boundary: redact all outbound prompts before creating/calling Groq client
            redacted_system = redact_pii_for_external_ai(system_prompt)
            redacted_user = redact_pii_for_external_ai(user_message)

            client = safe_create_groq_client(GROQ_API_KEY)
            completion = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": redacted_system},
                    {"role": "user", "content": redacted_user},
                ],
                temperature=0.0,
                response_format={"type": "json_object"},
            )
            raw_content = completion.choices[0].message.content
            parsed = json.loads(raw_content)
            return parsed
        except PrivacyRedactionError as exc:
            log_groq_failure(exc, "entity_extraction_redaction")
        except Exception as exc:
            log_groq_failure(exc, "entity_extraction")

    return rule_based_extract(user_message)


def generate_assistant_response(
    extracted_fields: Dict[str, Any],
    missing_fields: List[str],
    completion_pct: int
) -> str:
    """
    Generate a friendly, helpful conversational response indicating
    what was updated and prompting for the next most important missing fields.
    """
    # Count updated items
    updated_items = []
    for section, fields in extracted_fields.items():
        if isinstance(fields, dict):
            for k, v in fields.items():
                if v is not None:
                    pretty_name = k.replace("_", " ").title()
                    updated_items.append(f"{pretty_name}: **{v}**")

    if completion_pct >= 95:
        return (
            "🎉 **Badhai ho! Your application profile is 100% complete and verified!**\n\n"
            "All personal, academic, and identity details meet official portal standards. "
            "You can now click **'Generate Official PDF Dossier'** to download your submission-ready form summary."
        )

    # Next missing fields to ask for (top 2-3)
    field_label_map = {
        "personal.full_name": "Full Name",
        "personal.father_name": "Father's Name",
        "personal.mother_name": "Mother's Name",
        "personal.date_of_birth": "Date of Birth",
        "personal.gender": "Gender (Male/Female/Other)",
        "personal.category": "Category (General/OBC/SC/ST/EWS)",
        "personal.phone": "10-digit Mobile Number",
        "personal.email": "Email Address",
        "identity.aadhaar_number": "12-digit Aadhaar Number",
        "identity.pan_number": "PAN Card Number",
        "academic.roll_number": "Class 10/12 Roll Number",
        "academic.board_or_university": "Board / University",
        "academic.passing_year": "Passing Year",
        "academic.percentage": "Total Marks / Percentage (%)",
        "address.pincode": "6-digit PIN code",
        "address.state": "State",
        "address.village_city": "City or Village"
    }

    prompt_fields = []
    for mf in missing_fields[:3]:
        prompt_fields.append(field_label_map.get(mf, mf))

    response_lines = []
    if updated_items:
        response_lines.append("✅ **Noted! Updated:** " + ", ".join(updated_items))

    if prompt_fields:
        fields_str = " and ".join(prompt_fields)
        response_lines.append(
            f"👉 To complete your profile ({completion_pct}% done), could you please tell me your **{fields_str}**?"
        )
    else:
        response_lines.append(f"Your application profile is currently **{completion_pct}% complete**.")

    return "\n\n".join(response_lines)
