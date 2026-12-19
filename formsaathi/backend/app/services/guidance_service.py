"""
FormSaathi AI — Guided Form Completion Service (Phase 4: Milestone 4.3)
========================================================================
Multilingual Pedagogical Guidance, Example Support, and Step-by-Step Confirmation.

Responsibilities:
1. Explain detected form fields in simple English, Hindi, and Hinglish.
2. Provide realistic illustrative examples with mandatory disclaimers:
   "EXAMPLE ONLY — NOT THE APPLICANT'S PERSONAL DATA".
3. Distinguish explicitly mandatory, explicitly optional, and unknown requirement statuses.
4. Provide step-by-step interactive confirmation workflows (accept, edit, reject, skip).
5. Guide applicants on missing information and supporting document requirements.
6. Enforce locked-field protection, Aadhaar masking, and zero data fabrication.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models import (
    ConfirmFieldStepRequest,
    ConfirmFieldStepResponse,
    DraftFieldStatus,
    FieldGuidanceInfo,
    FieldProvenance,
    FormDraftField,
    FormDraftState,
    FormFieldType,
    UpdateDraftFieldRequest,
)
from app.services.form_filler_service import FormFillerService, mask_aadhaar_value


# ---------------------------------------------------------------------------
# Multilingual Guidance Knowledge Dictionary
# ---------------------------------------------------------------------------

GUIDANCE_DICTIONARY: Dict[str, Dict[str, Dict[str, Any]]] = {
    "personal.full_name": {
        "en": {
            "meaning": "Your complete official name as registered on government identity proofs or school certificates.",
            "purpose": "Used to officially identify you and print your name on admit cards and final certificates.",
            "expected_format": "Full legal name in standard casing without titles (do not add Mr., Ms., or Shri).",
            "examples": ["Rahul Sharma", "Ananya Verma", "Priya Singh"],
            "supporting_documents": ["Class 10 Certificate", "Aadhaar Card", "Voter ID"],
        },
        "hi": {
            "meaning": "आपका पूरा आधिकारिक नाम जैसा कि सरकारी पहचान पत्र या स्कूल प्रमाण पत्र में दर्ज है।",
            "purpose": "आपकी आधिकारिक पहचान सत्यापित करने और प्रवेश पत्र/प्रमाणपत्र पर नाम मुद्रित करने के लिए उपयोग किया जाता है।",
            "expected_format": "पूरा नाम बिना किसी उपाधि (श्री, सुश्री आदि) के लिखें।",
            "examples": ["राहुल शर्मा", "अनन्या वर्मा", "प्रिया सिंह"],
            "supporting_documents": ["10वीं का प्रमाण पत्र", "आधार कार्ड", "मतदाता पहचान पत्र"],
        },
        "hinglish": {
            "meaning": "Aapka poora official naam jaisa ki school marksheet ya government ID card par likha hai.",
            "purpose": "Admit card aur official records me aapki legal pehchan ke liye zaroori hai.",
            "expected_format": "Poora naam likhein bina Mr., Ms., ya Shri lagaye.",
            "examples": ["Rahul Sharma", "Ananya Verma", "Priya Singh"],
            "supporting_documents": ["Class 10 Certificate", "Aadhaar Card", "Voter ID"],
        },
    },
    "personal.father_name": {
        "en": {
            "meaning": "The legal name of your father or legal guardian.",
            "purpose": "Required for lineage verification and background record matching.",
            "expected_format": "Full name in standard letters without prefixes like Late, Shri, or Dr.",
            "examples": ["Ramesh Kumar Sharma", "Suresh Chandra Verma"],
            "supporting_documents": ["Class 10 Marksheet", "Aadhaar Card", "Ration Card"],
        },
        "hi": {
            "meaning": "आपके पिता अथवा कानूनी अभिभावक का आधिकारिक नाम।",
            "purpose": "पारिवारिक विवरण और पहचान सत्यापन के लिए आवश्यक है।",
            "expected_format": "पूरा नाम बिना श्री, स्वर्गीय आदि उपसर्गों के।",
            "examples": ["रमेश कुमार शर्मा", "सुरेश चंद्र वर्मा"],
            "supporting_documents": ["10वीं की अंकतालिका", "आधार कार्ड", "राशन कार्ड"],
        },
        "hinglish": {
            "meaning": "Aapke pita ji ya legal guardian ka poora official naam.",
            "purpose": "Family details aur identity verification ke liye zaroori hota hai.",
            "expected_format": "Poora naam likhein bina Shri ya Late lagaye.",
            "examples": ["Ramesh Kumar Sharma", "Suresh Chandra Verma"],
            "supporting_documents": ["Class 10 Marksheet", "Aadhaar Card", "Ration Card"],
        },
    },
    "personal.mother_name": {
        "en": {
            "meaning": "The legal name of your mother.",
            "purpose": "Required for parentage records on government certificates.",
            "expected_format": "Full name without prefixes like Smt. or Late.",
            "examples": ["Sunita Devi", "Kavita Sharma"],
            "supporting_documents": ["Class 10 Marksheet", "Birth Certificate"],
        },
        "hi": {
            "meaning": "आपकी माता जी का आधिकारिक नाम।",
            "purpose": "सरकारी प्रमाणपत्रों पर माता-पिता के आधिकारिक रिकॉर्ड हेतु आवश्यक।",
            "expected_format": "पूरा नाम बिना श्रीमती, स्वर्गीय आदि के।",
            "examples": ["सुनीता देवी", "कविता शर्मा"],
            "supporting_documents": ["10वीं की अंकतालिका", "जन्म प्रमाण पत्र"],
        },
        "hinglish": {
            "meaning": "Aapki mata ji ka poora official naam.",
            "purpose": "Government records aur certificates par parentage verification ke liye.",
            "expected_format": "Poora naam likhein bina Smt. ya Late lagaye.",
            "examples": ["Sunita Devi", "Kavita Sharma"],
            "supporting_documents": ["Class 10 Marksheet", "Birth Certificate"],
        },
    },
    "personal.date_of_birth": {
        "en": {
            "meaning": "The date on which you were born, as verified on your official birth certificate or secondary marksheet.",
            "purpose": "Determines your age eligibility for the application category or examination.",
            "expected_format": "Standard date format (DD/MM/YYYY or YYYY-MM-DD).",
            "examples": ["15/08/2002", "01/01/2000"],
            "supporting_documents": ["Class 10 Certificate (Matriculation)", "Birth Certificate"],
        },
        "hi": {
            "meaning": "आपकी जन्म तिथि, जैसा कि आपकी 10वीं कक्षा के प्रमाणपत्र या जन्म प्रमाणपत्र में दर्ज है।",
            "purpose": "आवेदन अथवा परीक्षा के लिए आपकी आयु पात्रता निर्धारित करने के लिए आवश्यक है।",
            "expected_format": "मानक तिथि प्रारूप (दिन/माह/वर्ष जैसे 15/08/2002)।",
            "examples": ["15/08/2002", "01/01/2000"],
            "supporting_documents": ["10वीं कक्षा का प्रमाण पत्र (मैट्रिक)", "जन्म प्रमाण पत्र"],
        },
        "hinglish": {
            "meaning": "Aapki birth date jo 10th marksheet ya birth certificate par recorded hai.",
            "purpose": "Isse check kiya jata hai ki aapki age is form ke eligibility criteria me aati hai ya nahi.",
            "expected_format": "DD/MM/YYYY format (jaise 15/08/2002).",
            "examples": ["15/08/2002", "01/01/2000"],
            "supporting_documents": ["Class 10 Certificate (Matriculation)", "Birth Certificate"],
        },
    },
    "personal.gender": {
        "en": {
            "meaning": "Your legal gender identification.",
            "purpose": "Used for demographic classification, reservation quotas, and fee waivers where applicable.",
            "expected_format": "Select one: Male, Female, or Other.",
            "examples": ["Male", "Female", "Other"],
            "supporting_documents": ["Aadhaar Card", "Official Photo ID"],
        },
        "hi": {
            "meaning": "आपकी कानूनी लैंगिक पहचान।",
            "purpose": "जनसांख्यिकीय वर्गीकरण, आरक्षण कोटा और शुल्क छूट हेतु उपयोग किया जाता है।",
            "expected_format": "चुनें: पुरुष, महिला, या अन्य।",
            "examples": ["पुरुष (Male)", "महिला (Female)", "अन्य (Other)"],
            "supporting_documents": ["आधार कार्ड", "सरकारी फोटो पहचान पत्र"],
        },
        "hinglish": {
            "meaning": "Aapka legal gender identification.",
            "purpose": "Category rules, fee concessions aur records ke liye required hai.",
            "expected_format": "Choose karein: Male, Female, ya Other.",
            "examples": ["Male", "Female", "Other"],
            "supporting_documents": ["Aadhaar Card", "Official Photo ID"],
        },
    },
    "personal.category": {
        "en": {
            "meaning": "Your social or reservation category (e.g. General, OBC, SC, ST, EWS).",
            "purpose": "Determines eligibility for affirmative action reservations, age relaxation, and fee concessions.",
            "expected_format": "Choose your constitutional category: General, OBC, SC, ST, or EWS.",
            "examples": ["General", "OBC", "SC", "ST", "EWS"],
            "supporting_documents": ["Caste Certificate issued by competent authority", "Income & Asset Certificate for EWS"],
        },
        "hi": {
            "meaning": "आपकी सामाजिक या आरक्षण श्रेणी (जैसे सामान्य, ओबीसी, एससी, एसटी, ईडब्ल्यूएस)।",
            "purpose": "आरक्षण लाभ, आयु में छूट और आवेदन शुल्क में रियायत निर्धारित करने हेतु।",
            "expected_format": "अपनी श्रेणी चुनें: सामान्य (General), अन्य पिछड़ा वर्ग (OBC), अनुसूचित जाति (SC), अनुसूचित जनजाति (ST), या EWS।",
            "examples": ["General", "OBC", "SC", "ST", "EWS"],
            "supporting_documents": ["सक्षम प्राधिकारी द्वारा जारी जाति प्रमाण पत्र", "EWS आय प्रमाण पत्र"],
        },
        "hinglish": {
            "meaning": "Aapki social reservation category (General, OBC, SC, ST, ya EWS).",
            "purpose": "Reservation benefits, age relaxation aur application fee concession ke liye zaroori hai.",
            "expected_format": "Select karein: General, OBC, SC, ST, ya EWS.",
            "examples": ["General", "OBC", "SC", "ST", "EWS"],
            "supporting_documents": ["Competent authority dwara issued Caste Certificate", "EWS Income Certificate"],
        },
    },
    "personal.email": {
        "en": {
            "meaning": "Your active personal email address.",
            "purpose": "Used by the recruiting or issuing authority to send login credentials, examination updates, and results.",
            "expected_format": "Valid email address (e.g. name@example.com).",
            "examples": ["rahul.sharma@gmail.com", "priya.verma@outlook.com"],
            "supporting_documents": ["Active email inbox access"],
        },
        "hi": {
            "meaning": "आपका सक्रिय व्यक्तिगत ईमेल पता।",
            "purpose": "परीक्षा अपडेट, प्रवेश पत्र लिंक और महत्वपूर्ण सूचनाएं प्राप्त करने के लिए।",
            "expected_format": "मान्य ईमेल पता (जैसे name@example.com)।",
            "examples": ["rahul.sharma@gmail.com", "priya.verma@outlook.com"],
            "supporting_documents": ["सक्रिय ईमेल इनबॉक्स"],
        },
        "hinglish": {
            "meaning": "Aapka active personal email address.",
            "purpose": "Admit card updates aur exam notifications receive karne ke liye.",
            "expected_format": "Valid email format jaise name@example.com.",
            "examples": ["rahul.sharma@gmail.com", "priya.verma@outlook.com"],
            "supporting_documents": ["Active email inbox access"],
        },
    },
    "personal.phone": {
        "en": {
            "meaning": "Your active 10-digit mobile number.",
            "purpose": "Used to send SMS alerts, one-time passwords (OTP), and emergency test notifications.",
            "expected_format": "10-digit mobile number without country code (+91) or leading zero.",
            "examples": ["9876543210", "9123456789"],
            "supporting_documents": ["Active SIM card able to receive OTP SMS"],
        },
        "hi": {
            "meaning": "आपका सक्रिय 10 अंकों का मोबाइल नंबर।",
            "purpose": "एसएमएस अलर्ट, ओटीपी (OTP) और परीक्षा सूचनाएं भेजने के लिए।",
            "expected_format": "10 अंकों का वैध मोबाइल नंबर बिना देश कोड (+91) के।",
            "examples": ["9876543210", "9123456789"],
            "supporting_documents": ["सक्रिय सिम कार्ड"],
        },
        "hinglish": {
            "meaning": "Aapka active 10-digit mobile number.",
            "purpose": "OTP aur SMS notifications receive karne ke liye required hai.",
            "expected_format": "10 digit mobile number bina +91 lagaye.",
            "examples": ["9876543210", "9123456789"],
            "supporting_documents": ["Active SIM card"],
        },
    },
    "identity.aadhaar_number": {
        "en": {
            "meaning": "Your 12-digit Unique Identification Number (UID) issued by UIDAI.",
            "purpose": "Used for citizen identity verification and biometric authentication at test centers.",
            "expected_format": "12 numeric digits (client display will be masked as XXXX-XXXX-1234 for privacy).",
            "examples": ["1234 5678 9012"],
            "supporting_documents": ["Original Aadhaar Card or e-Aadhaar PDF"],
        },
        "hi": {
            "meaning": "यूआईडीएआई (UIDAI) द्वारा जारी आपकी 12 अंकों की विशिष्ट पहचान संख्या (आधार)।",
            "purpose": "परीक्षा केंद्र पर बायोमेट्रिक प्रमाणीकरण और नागरिक पहचान सत्यापन के लिए।",
            "expected_format": "12 अंकों की संख्या (गोपनीयता के लिए XXXX-XXXX-1234 के रूप में प्रदर्शित होगी)।",
            "examples": ["1234 5678 9012"],
            "supporting_documents": ["मूल आधार कार्ड या ई-आधार"],
        },
        "hinglish": {
            "meaning": "Aapka 12-digit UIDAI Aadhaar number.",
            "purpose": "Identity verification aur exam centre entry ke liye required hai.",
            "expected_format": "12 digits number (security ke liye XXXX-XXXX-1234 mask rahega).",
            "examples": ["1234 5678 9012"],
            "supporting_documents": ["Aadhaar Card ya e-Aadhaar PDF"],
        },
    },
    "address.state": {
        "en": {
            "meaning": "The Indian State or Union Territory of your residential address.",
            "purpose": "Used to determine local domicile quotas and allocate examination center zones.",
            "expected_format": "Full official name of Indian State or UT.",
            "examples": ["Rajasthan", "Maharashtra", "Uttar Pradesh", "Delhi"],
            "supporting_documents": ["Domicile Certificate", "Aadhaar Card", "Voter ID"],
        },
        "hi": {
            "meaning": "आपके आवासीय पते का राज्य या केंद्र शासित प्रदेश।",
            "purpose": "स्थानीय अधिवास (मूल निवास) कोटा और परीक्षा केंद्र क्षेत्र निर्धारित करने के लिए।",
            "expected_format": "भारतीय राज्य अथवा केंद्र शासित प्रदेश का नाम।",
            "examples": ["राजस्थान", "महाराष्ट्र", "उत्तर प्रदेश", "दिल्ली"],
            "supporting_documents": ["मूल निवास प्रमाण पत्र", "आधार कार्ड"],
        },
        "hinglish": {
            "meaning": "Aapke address ka Indian State ya Union Territory.",
            "purpose": "Domicile quota aur nearby exam centre allot karne ke liye zaroori hai.",
            "expected_format": "State ka naam (jaise Rajasthan, Uttar Pradesh).",
            "examples": ["Rajasthan", "Maharashtra", "Uttar Pradesh", "Delhi"],
            "supporting_documents": ["Domicile Certificate", "Aadhaar Card"],
        },
    },
    "address.pincode": {
        "en": {
            "meaning": "The 6-digit Postal Index Number (PIN Code) of your area.",
            "purpose": "Used for precise postal dispatch of physical admit cards or appointment letters.",
            "expected_format": "Exactly 6 numeric digits.",
            "examples": ["302001", "110001", "400001"],
            "supporting_documents": ["Aadhaar Card address section", "Postal address proof"],
        },
        "hi": {
            "meaning": "आपके क्षेत्र का 6 अंकों का पोस्टल पिन कोड (Postal PIN Code)।",
            "purpose": "डाक द्वारा प्रवेश पत्र अथवा नियुक्ति पत्र भेजने हेतु सटीक पते की पहचान।",
            "expected_format": "ठीक 6 अंकों की संख्या।",
            "examples": ["302001", "110001", "400001"],
            "supporting_documents": ["आधार कार्ड का पता पृष्ठ", "डाक पता प्रमाण पत्र"],
        },
        "hinglish": {
            "meaning": "Aapke residential area ka 6-digit Postal PIN code.",
            "purpose": "Postal communication aur dispatch ke liye zaroori hota hai.",
            "expected_format": "6 numeric digits (jaise 302001).",
            "examples": ["302001", "110001", "400001"],
            "supporting_documents": ["Aadhaar Card address section"],
        },
    },
    "academic.board_or_university": {
        "en": {
            "meaning": "The governing educational board or university from which you passed the qualifying examination.",
            "purpose": "Verifies that your academic qualification is from a recognized institution.",
            "expected_format": "Full official board name or standard abbreviation.",
            "examples": ["CBSE", "ICSE", "UP Board", "Rajasthan Board", "Delhi University"],
            "supporting_documents": ["Official Marksheet or Passing Certificate"],
        },
        "hi": {
            "meaning": "वह शैक्षिक बोर्ड या विश्वविद्यालय जिससे आपने योग्यता परीक्षा उत्तीर्ण की है।",
            "purpose": "यह सत्यापित करने के लिए कि आपकी योग्यता मान्यता प्राप्त संस्थान से है।",
            "expected_format": "बोर्ड का पूरा नाम अथवा मान्य संक्षिप्त नाम।",
            "examples": ["CBSE", "ICSE", "यूपी बोर्ड", "राजस्थान माध्यमिक शिक्षा बोर्ड"],
            "supporting_documents": ["मूल अंकतालिका या उत्तीर्ण प्रमाण पत्र"],
        },
        "hinglish": {
            "meaning": "Jis educational Board ya University se aapne exam pass kiya hai.",
            "purpose": "Institution recognition aur degree verification ke liye zaroori hai.",
            "expected_format": "Board ka standard name ya abbreviation (jaise CBSE, ICSE, State Board).",
            "examples": ["CBSE", "ICSE", "UP Board", "Rajasthan Board", "Delhi University"],
            "supporting_documents": ["Official Marksheet ya Passing Certificate"],
        },
    },
    "academic.roll_number": {
        "en": {
            "meaning": "The unique roll or registration number assigned to you by your examination board.",
            "purpose": "Used to cross-verify your marks against official board databases or DigiLocker.",
            "expected_format": "Roll number or registration alphanumeric string as printed on your marksheet.",
            "examples": ["2164589", "CBSE-2024-98765"],
            "supporting_documents": ["Admit Card or Marksheet of that examination"],
        },
        "hi": {
            "meaning": "परीक्षा बोर्ड द्वारा आपको आवंटित किया गया विशिष्ट अनुक्रमांक (Roll Number)।",
            "purpose": "बोर्ड डेटाबेस अथवा डिजिलॉकर के माध्यम से आपके अंकों का ऑनलाइन सत्यापन करने हेतु।",
            "expected_format": "मार्कशीट पर मुद्रित अनुक्रमांक।",
            "examples": ["2164589", "CBSE-2024-98765"],
            "supporting_documents": ["संबंधित परीक्षा का प्रवेश पत्र या अंकतालिका"],
        },
        "hinglish": {
            "meaning": "Aapki marksheet par printed examination Roll Number ya Registration Number.",
            "purpose": "Marksheet verification aur DigiLocker cross-check ke liye use hota hai.",
            "expected_format": "Roll number jaisa marksheet par likha hai.",
            "examples": ["2164589", "CBSE-2024-98765"],
            "supporting_documents": ["Marksheet ya Admit Card"],
        },
    },
    "academic.passing_year": {
        "en": {
            "meaning": "The calendar year in which you successfully passed the qualifying examination.",
            "purpose": "Verifies graduation timeline and attempts count.",
            "expected_format": "4-digit year (YYYY).",
            "examples": ["2024", "2023", "2022"],
            "supporting_documents": ["Passing Certificate or Final Marksheet"],
        },
        "hi": {
            "meaning": "वह वर्ष जिसमें आपने संबंधित परीक्षा सफलतापूर्वक उत्तीर्ण की थी।",
            "purpose": "शैक्षणिक समय-सीमा और प्रयासों की संख्या सत्यापित करने हेतु।",
            "expected_format": "4 अंकों का वर्ष (YYYY, जैसे 2024)।",
            "examples": ["2024", "2023", "2022"],
            "supporting_documents": ["उत्तीर्ण प्रमाण पत्र अथवा अंतिम अंकतालिका"],
        },
        "hinglish": {
            "meaning": "Jis calendar year me aapne qualifying exam pass kiya tha.",
            "purpose": "Passing year criteria aur graduation timeline check karne ke liye.",
            "expected_format": "4-digit year (jaise 2024).",
            "examples": ["2024", "2023", "2022"],
            "supporting_documents": ["Passing Certificate ya Final Marksheet"],
        },
    },
    "academic.percentage": {
        "en": {
            "meaning": "The aggregate marks percentage or CGPA obtained in the examination.",
            "purpose": "Verifies that you meet the minimum academic cutoff for the application.",
            "expected_format": "Numeric value (e.g. 78.5 or 85.0).",
            "examples": ["82.4", "75.0", "91.2"],
            "supporting_documents": ["Consolidated Marksheet with aggregate marks"],
        },
        "hi": {
            "meaning": "परीक्षा में प्राप्त कुल अंकों का प्रतिशत अथवा सीजीपीए (CGPA)।",
            "purpose": "यह सत्यापित करने के लिए कि आप न्यूनतम शैक्षणिक कटऑफ को पूरा करते हैं।",
            "expected_format": "अंकीय प्रतिशत मान (जैसे 78.5 या 85.0)।",
            "examples": ["82.4", "75.0", "91.2"],
            "supporting_documents": ["कुल अंकों वाली संचित अंकतालिका"],
        },
        "hinglish": {
            "meaning": "Exam me aggregate marks percentage ya CGPA.",
            "purpose": "Check karne ke liye ki aap minimum academic cutoff fulfill karte hain ya nahi.",
            "expected_format": "Numeric percentage (jaise 82.4 ya 75.0).",
            "examples": ["82.4", "75.0", "91.2"],
            "supporting_documents": ["Consolidated Marksheet"],
        },
    },
}

# Example disclaimers in all three supported languages
EXAMPLE_DISCLAIMERS = {
    "en": "EXAMPLE ONLY — NOT THE APPLICANT'S PERSONAL DATA",
    "hi": "केवल उदाहरण — आवेदक का व्यक्तिगत डेटा नहीं",
    "hinglish": "EXAMPLE ONLY — Ye sirf udaharan hai, aapka personal data nahi",
}


class FormGuidanceService:
    """
    Core service delivering multilingual pedagogical explanations,
    example guidance, and interactive confirmation navigation.
    """

    @classmethod
    def get_field_guidance(
        cls,
        draft: FormDraftState,
        field_id: str,
        language: str = "en",
    ) -> FieldGuidanceInfo:
        """
        Generate comprehensive, student-friendly multilingual guidance for an individual form field.

        Parameters:
        -----------
        draft: FormDraftState
            Active form draft.
        field_id: str
            Target field identifier.
        language: str
            Selected explanation language ("en", "hi", "hinglish"). Defaults to "en".

        Returns:
        --------
        FieldGuidanceInfo:
            Structured guidance model containing field meaning, purpose, expected format,
            requirement status, examples, and disclaimers.
        """
        target_field: Optional[FormDraftField] = None
        target_idx = 1

        for idx, fld in enumerate(draft.fields, start=1):
            if fld.field_id == field_id:
                target_field = fld
                target_idx = idx
                break

        if not target_field:
            raise KeyError(f"Field with ID '{field_id}' not found in current draft.")

        lang = language.lower() if language else "en"
        if lang not in ("en", "hi", "hinglish"):
            lang = "en"

        # Resolve canonical key
        canonical_key = None
        if target_field.provenance and target_field.provenance.profile_key:
            canonical_key = target_field.provenance.profile_key
        else:
            # Fallback search from field label
            clean_lbl = target_field.label.lower()
            if "name" in clean_lbl and "father" not in clean_lbl and "mother" not in clean_lbl:
                canonical_key = "personal.full_name"
            elif "father" in clean_lbl:
                canonical_key = "personal.father_name"
            elif "mother" in clean_lbl:
                canonical_key = "personal.mother_name"
            elif "birth" in clean_lbl or "dob" in clean_lbl or "जन्म" in clean_lbl:
                canonical_key = "personal.date_of_birth"
            elif "gender" in clean_lbl or "sex" in clean_lbl or "लिंग" in clean_lbl:
                canonical_key = "personal.gender"
            elif "category" in clean_lbl or "caste" in clean_lbl or "श्रेणी" in clean_lbl:
                canonical_key = "personal.category"
            elif "aadhaar" in clean_lbl or "आधार" in clean_lbl:
                canonical_key = "identity.aadhaar_number"
            elif "roll" in clean_lbl or "अनुक्रमांक" in clean_lbl:
                canonical_key = "academic.roll_number"
            elif "board" in clean_lbl or "university" in clean_lbl or "बोर्ड" in clean_lbl:
                canonical_key = "academic.board_or_university"
            elif "pincode" in clean_lbl or "पिन" in clean_lbl:
                canonical_key = "address.pincode"
            elif "state" in clean_lbl or "राज्य" in clean_lbl:
                canonical_key = "address.state"

        # Retrieve guidance content from dictionary or generate generic fallback
        dict_entry = GUIDANCE_DICTIONARY.get(canonical_key or "", {}).get(lang)
        if dict_entry:
            meaning = dict_entry["meaning"]
            purpose = dict_entry["purpose"]
            expected_format = dict_entry["expected_format"]
            examples = list(dict_entry["examples"])
            supporting_docs = list(dict_entry["supporting_documents"])
        else:
            # Generic safe pedagogical fallback
            meaning, purpose, expected_format, examples, supporting_docs = cls._generate_generic_guidance(
                target_field, lang
            )

        # ---------------------------------------------------------------------
        # Mandatory vs Optional vs Unknown Requirement Logic
        # ---------------------------------------------------------------------
        req_status, req_explanation = cls._evaluate_requirement_status(target_field, lang)

        # Aadhaar masking on client-facing guidance
        suggested_val = target_field.suggested_value
        final_val = target_field.final_value
        existing_val = target_field.existing_value

        if canonical_key == "identity.aadhaar_number" or "aadhaar" in target_field.label.lower():
            suggested_val = mask_aadhaar_value(suggested_val)
            final_val = mask_aadhaar_value(final_val)
            existing_val = mask_aadhaar_value(existing_val)

        return FieldGuidanceInfo(
            field_id=target_field.field_id,
            field_index=target_idx,
            total_fields=draft.total_fields,
            label=target_field.label,
            label_hi=target_field.label_hi,
            section_title=target_field.section_title,
            language=lang,
            meaning=meaning,
            purpose=purpose,
            expected_format=expected_format,
            requirement_status=req_status,
            requirement_explanation=req_explanation,
            examples=examples,
            example_disclaimer=EXAMPLE_DISCLAIMERS.get(lang, EXAMPLE_DISCLAIMERS["en"]),
            suggested_value=suggested_val,
            existing_value=existing_val,
            final_value=final_val,
            status=target_field.status,
            is_locked=target_field.is_locked,
            has_conflict=target_field.has_conflict,
            conflict_details=target_field.conflict_details,
            provenance=target_field.provenance,
            supporting_documents=supporting_docs,
            choices=target_field.choices,
            requires_review=target_field.requires_review,
            review_reason=target_field.review_reason,
        )

    @classmethod
    def get_current_step(cls, draft: FormDraftState, language: str = "en") -> FieldGuidanceInfo:
        """
        Locate the first unmapped, conflicting, or review-pending field in the draft,
        or default to the first field.
        """
        if not draft.fields:
            raise ValueError("The draft contains no fields.")

        # Prioritize fields with conflicts or unmapped status
        for fld in draft.fields:
            if fld.has_conflict or fld.status in (DraftFieldStatus.CONFLICT, DraftFieldStatus.NEEDS_REVIEW):
                return cls.get_field_guidance(draft, fld.field_id, language=language)

        for fld in draft.fields:
            if fld.status == DraftFieldStatus.UNMAPPED:
                return cls.get_field_guidance(draft, fld.field_id, language=language)

        # If all fields are mapped, return the first field
        return cls.get_field_guidance(draft, draft.fields[0].field_id, language=language)

    @classmethod
    def confirm_field_step(
        cls,
        draft: FormDraftState,
        request: ConfirmFieldStepRequest,
        session_verified_fields: Optional[Set[str]] = None,
    ) -> ConfirmFieldStepResponse:
        """
        Process applicant action (accept, edit, reject, skip, previous, next) on an individual step.
        Mutates the draft, advances the step cursor, and returns the next step.
        """
        current_field: Optional[FormDraftField] = None
        current_idx = -1

        for idx, f in enumerate(draft.fields):
            if f.field_id == request.field_id:
                current_field = f
                current_idx = idx
                break

        if not current_field:
            raise KeyError(f"Field with ID '{request.field_id}' not found in draft.")

        action = request.action.lower() if request.action else "accept"
        msg = "Step processed."

        # ---------------------------------------------------------------------
        # Actions Execution
        # ---------------------------------------------------------------------
        if action == "accept":
            # If there was a conflict, accept suggested or existing
            if current_field.has_conflict:
                update_req = UpdateDraftFieldRequest(
                    field_id=current_field.field_id, action="accept_suggested"
                )
                FormFillerService.update_draft_field(draft, update_req, session_verified_fields)
                msg = f"Accepted suggested value '{current_field.suggested_value}' for '{current_field.label}'."
            else:
                # If suggested value is available, ensure final_value is confirmed
                if current_field.suggested_value and not current_field.final_value:
                    current_field.final_value = current_field.suggested_value

                current_field.status = DraftFieldStatus.MAPPED
                current_field.requires_review = False
                current_field.review_reason = None
                current_field.provenance = FieldProvenance(
                    source_type="chat" if current_field.provenance is None else current_field.provenance.source_type,
                    source_document=current_field.provenance.source_document if current_field.provenance else None,
                    profile_key=current_field.provenance.profile_key if current_field.provenance else None,
                    confidence=1.0,
                    is_profile_verified=True,
                    timestamp=time.time(),
                )
                msg = f"Confirmed value for '{current_field.label}'."

        elif action == "edit":
            if current_field.is_locked:
                raise ValueError(
                    f"Field '{current_field.label}' is locked and verified. Unlock the field first to edit."
                )
            new_val = request.value
            update_req = UpdateDraftFieldRequest(
                field_id=current_field.field_id, value=new_val, action="update"
            )
            FormFillerService.update_draft_field(draft, update_req, session_verified_fields)
            msg = f"Updated '{current_field.label}' with confirmed response."

        elif action == "reject":
            if current_field.is_locked:
                raise ValueError(
                    f"Field '{current_field.label}' is locked and verified. Unlock the field first to reject."
                )
            current_field.final_value = None
            current_field.status = DraftFieldStatus.UNMAPPED
            current_field.has_conflict = False
            current_field.conflict_details = None
            current_field.requires_review = current_field.is_required
            current_field.review_reason = "Applicant rejected suggested value." if current_field.is_required else None
            msg = f"Rejected value for '{current_field.label}'."

        elif action == "skip":
            msg = f"Skipped '{current_field.label}' for later review."

        elif action in ("previous", "next"):
            msg = f"Navigated {action}."

        else:
            raise ValueError(f"Unknown guidance action '{action}'.")

        # Re-tally draft stats
        FormFillerService._recalculate_draft_stats(draft)

        # ---------------------------------------------------------------------
        # Step Navigation
        # ---------------------------------------------------------------------
        next_field_id: Optional[str] = None
        prev_field_id: Optional[str] = None

        if current_idx > 0:
            prev_field_id = draft.fields[current_idx - 1].field_id

        if action == "previous":
            target_step_field = draft.fields[current_idx - 1] if current_idx > 0 else current_field
        elif current_idx < len(draft.fields) - 1:
            next_field_id = draft.fields[current_idx + 1].field_id
            target_step_field = draft.fields[current_idx + 1]
        else:
            # Reached end of fields
            target_step_field = current_field

        # Determine completion state
        is_completed = (
            draft.conflict_fields_count == 0
            and all(f.final_value is not None for f in draft.fields if f.is_required)
        )

        current_step_info = cls.get_field_guidance(
            draft, target_step_field.field_id, language=request.language
        )

        return ConfirmFieldStepResponse(
            success=True,
            message=msg,
            action_taken=action,
            updated_field=current_field,
            current_step=current_step_info,
            next_field_id=next_field_id,
            previous_field_id=prev_field_id,
            is_completed=is_completed,
            progress_percentage=draft.completion_percentage,
            draft_summary={
                "total": draft.total_fields,
                "mapped": draft.mapped_fields_count,
                "unmapped": draft.unmapped_fields_count,
                "conflicts": draft.conflict_fields_count,
                "needs_review": draft.needs_review_count,
                "locked": draft.locked_fields_count,
                "completion_percentage": draft.completion_percentage,
            },
        )

    # -------------------------------------------------------------------------
    # Helper Methods
    # -------------------------------------------------------------------------

    @classmethod
    def _evaluate_requirement_status(
        cls, field: FormDraftField, lang: str
    ) -> Tuple[str, str]:
        """
        Classify requirement status into mandatory, optional, or unknown with pedagogical rationale.
        """
        if field.requirement_source in ("explicit_asterisk", "explicit_text") and field.is_required:
            status = "mandatory"
            if lang == "hi":
                expl = "यह फ़ील्ड आवेदन पत्र पर स्पष्ट रूप से अनिवार्य (*) चिह्नित है और इसे भरना आवश्यक है।"
            elif lang == "hinglish":
                expl = "Ye field form par explicitly mandatory (*) mark kiya gaya hai aur ise bharna zaroori hai."
            else:
                expl = "This field is explicitly marked mandatory (*) on the application form and must be completed."

        elif field.is_optional or field.requirement_source == "explicit_text":
            status = "optional"
            if lang == "hi":
                expl = "यह फ़ील्ड आवेदन पत्र पर स्पष्ट रूप से ऐच्छिक (वैकल्पिक) चिह्नित है और इसे खाली छोड़ा जा सकता है।"
            elif lang == "hinglish":
                expl = "Ye field form par explicitly optional mark kiya gaya hai, agar laagu nahi hai to chhod sakte hain."
            else:
                expl = "This field is explicitly marked optional on the application form and may be left blank if not applicable."

        else:
            status = "unknown"
            if lang == "hi":
                expl = "अपलोड किए गए फ़ॉर्म पर स्पष्ट रूप से यह अंकित नहीं है कि यह फ़ील्ड अनिवार्य है या ऐच्छिक। कृपया आधिकारिक दिशा-निर्देशों से पुष्टि करें।"
            elif lang == "hinglish":
                expl = "Uploaded form par explicitly mandatory ya optional nahi likha hai. Official guidelines se confirm karna recommended hai."
            else:
                expl = "The uploaded form does not explicitly indicate whether this field is mandatory or optional. Please verify with official guidelines."

        return status, expl

    @classmethod
    def _generate_generic_guidance(
        cls, field: FormDraftField, lang: str
    ) -> Tuple[str, str, str, List[str], List[str]]:
        """Fallback generic guidance generator for non-standard or custom fields."""
        lbl = field.label

        if lang == "hi":
            meaning = f"यह फ़ील्ड '{lbl}' के संबंध में विवरण मांगता है।"
            purpose = "आवेदन पत्र के संबंधित अनुभाग में सटीक रिकॉर्ड बनाए रखने के लिए आवश्यक।"
            expected_format = "मानक अक्षरों अथवा अंकों में प्रविष्टि करें।"
            examples = ["विवरण दर्ज करें"]
            supporting_docs = ["संबंधित आधिकारिक दस्तावेज़"]
        elif lang == "hinglish":
            meaning = f"Ye field '{lbl}' ke baare me information maang raha hai."
            purpose = "Application form ke specific section me accurate records ke liye zaroori hai."
            expected_format = "Clear text ya numbers me information enter karein."
            examples = ["Relevant details enter karein"]
            supporting_docs = ["Related official documents"]
        else:
            meaning = f"This field requests your information for '{lbl}'."
            purpose = "Required to maintain complete records in this section of the application."
            expected_format = "Enter standard text or numbers as requested."
            examples = ["Enter relevant detail"]
            supporting_docs = ["Relevant official supporting documents"]

        return meaning, purpose, expected_format, examples, supporting_docs
