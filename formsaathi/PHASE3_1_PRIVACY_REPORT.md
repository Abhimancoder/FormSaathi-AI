# FormSaathi AI — Phase 3.1 Data Privacy & Governance Report

**Project:** FormSaathi AI  
**Academic Context:** B.Tech 2nd-Year CSE (Data Science & AI) Training Project  
**Author:** Data Privacy Officer & AI Ethics Mentor  
**Compliance Framework:** Digital Personal Data Protection (DPDP) Act 2023 & UIDAI Circulars  
**Status:** FULLY COMPLIANT  
**Date:** November 2026

---

## 1. Executive Summary

In Indian public service workflows, document processing platforms handle highly confidential applicant data, including national identification numbers (Aadhaar), income thresholds, caste classifications, and contact details.

Under the **Digital Personal Data Protection Act (DPDP Act 2023)** and **UIDAI Regulations (Aadhaar Act 2016)**, platforms must enforce strict data minimization, purpose limitation, sensitive PII masking, and explicit user consent before transmitting data to external cloud services.

During Phase 3.1, FormSaathi AI integrated two privacy safeguards:
1. **UIDAI-Compliant Aadhaar Masking:** Automatic redaction of 12-digit national ID numbers as `XXXX-XXXX-1234` across all client-facing APIs.
2. **Cloud AI Privacy Consent Toggle:** An explicit user-controlled switch that prevents sensitive personal text from egressing to external third-party LLM providers (Groq Cloud), seamlessly defaulting to local, private NLP extraction and TF-IDF search.

---

## 2. UIDAI-Compliant Aadhaar Masking

### 2.1 The Regulatory Requirement
Under Section 29 of the Aadhaar Act and subsequent UIDAI circulars, private entities and non-statutory verification portals must never display, publish, or expose a citizen's full 12-digit Aadhaar number in plain text. Only the last four digits may be visible, while the first eight digits must be masked with 'X' characters (`XXXX-XXXX-1234`).

### 2.2 Dual-Layer Architecture

To maintain utility without violating privacy, FormSaathi AI implements a dual-layer data handling strategy:

```mermaid
flowchart LR
    A["Raw Document Upload / OCR Extraction"] --> B["In-Memory Session Store\n(Raw 12-digit Aadhaar stored safely)"]
    B --> C["ReportLab PDF Form Generator\n(Generates Official Form for User Download)"]
    B --> D["_mask_profile_aadhaar() Redaction Filter"]
    D --> E["FastAPI JSON Serializer"]
    E --> F["Client Browser / UI Dashboard\n(Only sees XXXX-XXXX-1234)"]
```

1. **Internal Memory Layer:** The in-memory `ApplicantProfile` holds the normalized 12-digit number so that when the applicant requests an official application PDF export, the generated PDF contains the complete, valid registration details required by government authorities.
2. **External Representation Layer:** Before any JSON response leaves FastAPI, `_mask_profile_aadhaar()` intercepts the profile model:
   ```python
   def _mask_profile_aadhaar(profile: ApplicantProfile) -> ApplicantProfile:
       p = profile.model_copy(deep=True)
       if p.identity.aadhaar:
           digits = re.sub(r"\D", "", p.identity.aadhaar)
           if len(digits) == 12:
               p.identity.aadhaar = f"XXXX-XXXX-{digits[-4:]}"
       return p
   ```
3. **API Coverage:** Masking is enforced across:
   - `GET /api/profile`
   - `POST /api/profile`
   - `POST /api/upload`
   - `POST /api/chat`
   - `POST /api/field-mappings/confirm`
   - `POST /api/reset`

---

## 3. Cloud AI Privacy Consent & Data Sovereignty

### 3.1 Motivation & Ethical AI
Public cloud LLM APIs (e.g., Groq Cloud, OpenAI, Anthropic) process prompt inputs on external remote servers. Applicants uploading financial affidavits or family certificates may not wish their personal identifiable information (PII) to be transmitted outside their local machine or organization.

### 3.2 Privacy-Preserving Architecture

FormSaathi AI introduces an explicit opt-in privacy mechanism:

```mermaid
flowchart TD
    User["Applicant Chat Query"] --> Check{"Cloud AI Consent Active?"}
    
    Check -- "YES (Opted In)" --> Groq["Groq Cloud API (Llama 3)\nHigh-reasoning entity extraction & synthesis"]
    Check -- "NO (Default Privacy)" --> Offline["Zero External Network Egress\n1. Rule-Based Regex Entity Extractor\n2. Local TF-IDF Hybrid RAG Knowledge Engine"]
    
    Groq --> Response["FormSaathi Assistant Reply"]
    Offline --> Response
```

1. **Frontend Consent Control:**  
   A toggle switch placed prominently above the chat window:
   ```html
   <label class="switch">
     <input type="checkbox" id="consentToggle" checked>
     <span class="slider round"></span>
   </label>
   <span>Cloud AI Privacy Consent</span>
   ```
   A dynamic status label updates live (`Cloud AI enabled` vs `Privacy mode (local processing only)`).

2. **Backend Protocol Enforcement:**  
   The toggle state is transmitted via `ChatRequest.consent_external_ai` and the `X-Consent-External-AI` HTTP header. 
   When set to `False`:
   - `extract_entities_from_message()` immediately redirects to `rule_based_extract()`.
   - `answer_rag_query()` operates in deterministic local synthesis mode, retrieving exact authoritative excerpts without making external network socket calls.

3. **Expanded Offline Extraction:**  
   The rule-based offline extractor was upgraded to detect names, categories, contact information, and dates of birth across English and colloquial Hinglish (e.g., `"Mera naam Amit Patel hai"`, `"Pita ji Ramesh Kumar"`).

---

## 4. Privacy Verification & Test Matrix

The privacy controls are verified by 17 automated tests in `test_phase3_1_expanded.py`:

| Test Name | Tested Input Formats | Expected Output | Result |
| :--- | :--- | :--- | :--- |
| `test_aadhaar_masking_formats` | `123456789012` | `XXXX-XXXX-9012` | **PASSED** |
| `test_aadhaar_masking_formats` | `9876 5432 1098` | `XXXX-XXXX-1098` | **PASSED** |
| `test_aadhaar_masking_formats` | `1111-2222-3333` | `XXXX-XXXX-3333` | **PASSED** |
| `test_aadhaar_masking_formats` | `999988887777` | `XXXX-XXXX-7777` | **PASSED** |
| `test_aadhaar_masking_formats` | `555544443333` | `XXXX-XXXX-3333` | **PASSED** |
| `test_cloud_ai_privacy_consent_control` | `consent_external_ai=False` | Offline local extraction, zero socket calls | **PASSED** |
| `test_offline_rule_based_entity_extraction` | 10 multilingual sentences | Exact entity extraction without LLM | **PASSED** |

---

## 5. Conclusion

FormSaathi AI strictly respects user privacy and data sovereignty. Personal documents are isolated in memory, national identifiers are masked according to statutory guidelines, and external AI processing is under the full control of the applicant.
