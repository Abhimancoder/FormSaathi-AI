# FormSaathi AI — Phase 4 Master Architecture Plan

**Project:** FormSaathi AI  
**Academic Context:** B.Tech 2nd-Year CSE (Data Science & Artificial Intelligence) Training Project  
**Milestone:** Phase 4 — Intelligent Form Filling, Guided Application Assistance & Smart Document Mapping  
**Author:** AI Technical Mentor, Principal AI Engineer & Software Architect  
**Status:** ARCHITECTURE PROPOSAL (Strict Read-Only Mode — Awaiting User Approval)  
**Date:** November 2026

---

## 1. Executive Summary & Project Vision

### 1.1 The Shift: From Document Assistant to Intelligent Form Companion
Through Phases 1, 2, 3, and 3.1, FormSaathi AI mastered **document understanding**:
- Digitizing marksheets and certificates with OpenCV CLAHE and EasyOCR.
- Classifying document text into 10 semantic sections in English and Hindi.
- Answering complex regulatory eligibility queries via TF-IDF grounded RAG.
- Isolating applicant sessions with 256-bit entropy tokens and UIDAI-compliant Aadhaar masking.
- Achieving **326 passing automated tests (100% pass rate)**.

**Phase 4 transforms FormSaathi into an active form-filling assistant.**  
Instead of only extracting data from documents an applicant already has, FormSaathi AI will now:
1. Ingest a blank or partially completed government/academic application form (PDF or scanned image).
2. Detect its field labels, expected data types, and required/optional indicators in English and Hindi.
3. Automatically map verified data from the applicant's profile to the target form with full provenance (e.g., *"Name sourced from Class 10 Marksheet, verified by applicant"*).
4. Guide the applicant field-by-field with simple, conversational explanations in **Hindi, English, and Hinglish**, accompanied by realistic, clearly labeled examples.
5. Identify missing fields and automatically generate a **Required Supporting Documents Checklist**.
6. Render an interactive, editable **Draft Form Preview** in the browser.
7. Export a clean, watermarked **Reviewed Draft Application PDF** with strict legal disclaimers (*"DRAFT APPLICATION - REVIEWED BY APPLICANT - NOT AN OFFICIAL SUBMISSION"*).

---

## 2. Phase 4 Architecture Overview

```mermaid
flowchart TD
    subgraph "1. Ingestion Layer"
        BlankForm["Target Application Form (PDF / Image)\n(e.g., Scholarship Form, UPSC Prelims, College Admission)"]
        UserDocs["Applicant Supporting Documents\n(Marksheet, Aadhaar, Caste Certificate)"]
    end

    subgraph "2. Processing & Understanding Engines"
        FormDetector["Form Structure Detector\n(app/services/form_structure_detector.py)\n- Layout & Label Parsing\n- Mandatory Indicator Detection (* / अनिवार्य)\n- English & Hindi Grid Analysis"]
        DocOCR["Existing OCR & Profile Extraction Pipeline\n(OpenCV + EasyOCR + Pydantic v2)"]
    end

    subgraph "3. State & Mapping Layer"
        SessionStore["Thread-Safe Session Store (SessionData)\n- ApplicantProfile (Verified & Masked)\n- TargetFormStructure (Detected Fields)\n- FormDraftState (Draft Values + Provenance)"]
        MappingEngine["Smart Profile-to-Form Mapping Engine\n(app/services/form_filler_service.py)\n- Provenance Tracking (Which doc provided which field?)\n- Conflict Detection & Lock Protection"]
    end

    subgraph "4. Assistance & Guidance Layer"
        GuidanceEngine["Multilingual Guided Assistant\n- Field Explanations (EN / HI / Hinglish)\n- Clearly Labeled Examples\n- Missing Information & Document Checklist"]
        RAGEngine["Existing Official Knowledge Base RAG\n- Grounded Rules (DoPT / CBSE / NSP / UPSC)"]
    end

    subgraph "5. Presentation & Export Layer"
        UIPreview["Interactive Form Draft Preview & Editor\n- Inline Manual Value Corrections\n- Visual Conflict & Unverified Highlights"]
        DraftPDF["Watermarked Draft Application PDF\n(ReportLab Engine)\n- Explicit Non-Submission Disclaimer\n- Safe Printable Dossier"]
    end

    BlankForm --> FormDetector
    UserDocs --> DocOCR
    DocOCR --> SessionStore
    FormDetector --> SessionStore
    SessionStore --> MappingEngine
    MappingEngine --> GuidanceEngine
    GuidanceEngine --> UIPreview
    RAGEngine --> GuidanceEngine
    UIPreview --> DraftPDF
```

---

## 3. Detailed Component Specifications

### 3.1 Component 1: Form Structure Detector (`form_structure_detector.py`)
- **Purpose:** Analyze an uploaded blank or partially completed form and build an organized schema of fields to be filled.
- **Key Capabilities:**
  - **Label & Input Recognition:** Detect common Indian application labels (`"Candidate's Name"`, `"आवेदक का नाम"`, `"Father's Name"`, `"Roll No"`, `"Category / Caste"`, `"Aadhaar No"`, `"Annual Family Income"`, `"Permanent Address"`).
  - **Mandatory vs. Optional Detection:** Inspect trailing characters and surrounding text for explicit indicators:
    - Asterisks: `*`
    - Text qualifiers: `(Mandatory)`, `(Compulsory)`, `(Optional)`
    - Hindi qualifiers: `(अनिवार्य)`, `(ऐच्छिक)`, `(वैकल्पिक)`
  - **Section Grouping:** Group fields into semantic sections using our existing `classify_form_sections` logic (`Personal`, `Contact`, `Academic`, `Category/Reservation`, `Income`, `Declaration`).
  - **Data Schema:**
    ```python
    class DetectedFormField(BaseModel):
        field_id: str                          # e.g., "form_fld_001"
        target_path: Optional[str] = None      # e.g., "personal.full_name"
        label_en: str                          # "Full Name of Candidate"
        label_hi: Optional[str] = None         # "उम्मीदवार का पूरा नाम"
        field_type: str = "text"               # "text", "date", "number", "choice", "address"
        is_required: bool = True
        section_category: str                  # "personal", "academic", etc.
        raw_context_line: str                  # Line from form OCR
    ```

---

### 3.2 Component 2: Smart Data Mapping & Provenance Engine (`form_filler_service.py`)
- **Purpose:** Map fields from the applicant's active `ApplicantProfile` into the detected form structure, tracking where each value came from.
- **Key Capabilities:**
  - **Provenance Transparency:** Every mapped field records its origin:
    - `source_type`: `"document"` | `"user_chat"` | `"manual_entry"`
    - `source_name`: `"Class 10 Marksheet (CBSE)"` | `"Aadhaar Card"` | `"Chat Conversation"`
    - `confidence`: Calculated from OCR confidence and semantic alignment.
  - **Verified Field Protection:** If a field was previously confirmed by the applicant, it is locked (`is_locked=True`) and cannot be silently overwritten by a new form upload.
  - **Conflict Identification:** If an uploaded form contains an existing partial value that contradicts the verified profile (e.g., form has `"Rahul Verma"`, profile has `"Rahul Sharma"`), a high-visibility conflict alert is generated.
  - **Data Schema:**
    ```python
    class DraftFieldValue(BaseModel):
        field_id: str
        target_path: Optional[str]
        label: str
        value: Optional[str] = None
        source_type: str                       # "document", "chat", "manual"
        source_document: Optional[str] = None  # e.g., "marksheet.jpg"
        confidence: float = 1.0
        is_verified: bool = False
        is_required: bool = True
        has_conflict: bool = False
        conflict_details: Optional[str] = None
        user_notes: Optional[str] = None
    ```

---

### 3.3 Component 3: Multilingual Guided Assistant & Explainer
- **Purpose:** Provide step-by-step guidance, simple explanations, and realistic examples for every field without making unauthorized legal determinations.
- **Key Capabilities:**
  - **Trilingual Explanations:** Every field provides human-friendly explanations in **English**, **Hindi (Devanagari)**, and **Hinglish**:
    - *Example (DOB):*
      - **English:** *"Enter your exact Date of Birth as recorded in your Class 10 Matriculation Certificate."*
      - **Hindi:** *"अपनी जन्म तिथि वही दर्ज करें जो आपकी 10वीं कक्षा के अंकपत्र में दर्ज है।"*
      - **Hinglish:** *"Apni Date of Birth wahi daalein jo Class 10 marksheet me likhi hai."*
  - **Clear Examples Marked as Examples:**
    - *"Example: 15/08/2003 (DD/MM/YYYY format)"*
    - Clearly marked with an `[EXAMPLE ONLY]` badge so applicants never mistake sample text for their own data.
  - **Ethical AI Boundaries:**
    - Never invents missing personal data.
    - Never makes statutory legal determinations (e.g., *"You are eligible for 27% quota"*). Instead, it states: *"According to DoPT circulars, OBC-NCL requires family gross annual income below Rs. 8 Lakh for 3 consecutive years. Please verify your income certificate with your local Tehsildar."*

---

### 3.4 Component 4: Missing Information & Supporting Documents Checklist Engine
- **Purpose:** Inform the applicant exactly what information and physical documents they still need before they can complete and submit their form.
- **Key Capabilities:**
  - **Missing Fields Checklist:** Categorized by urgency (`Mandatory / Required` vs `Optional`).
  - **Required Documents Generator:** Maps detected missing fields to the official documents that prove them:
    - Missing `personal.date_of_birth` $\rightarrow$ *"CBSE / State Board Class 10 Matriculation Marksheet or Certificate"*
    - Missing `personal.category` (if OBC/SC/ST/EWS) $\rightarrow$ *"Competent Revenue Authority Caste / EWS Certificate (issued by Tehsildar/SDM)"*
    - Missing `identity.aadhaar_number` $\rightarrow$ *"Aadhaar Card or DigiLocker Verified Digital Extract"*
    - Missing `income.annual_income` $\rightarrow$ *"Annual Household Income Certificate for the preceding financial year"*
  - **Actionable Next Steps:** Directs user to upload the specific missing document or enter the value manually.

---

### 3.5 Component 5: Interactive Form Draft Preview & Editor (Frontend)
- **Purpose:** Give the applicant full visual visibility and editing control over their filled form draft.
- **Key Capabilities:**
  - **Interactive 2-Panel Form Layout:**
    - **Left:** Form Draft View displaying section cards with editable input fields.
    - **Right:** Live Saathi Guidance Drawer explaining the currently active field, showing its source provenance, and displaying the missing documents checklist.
  - **Visual Badges:**
    - 🟢 *Verified from Document* (Green border)
    - 🟡 *Requires Review / Unverified* (Amber border)
    - 🔴 *Conflict Detected* (Red border with comparison tooltip)
  - **Manual Edit Support:** Applicant can click into any field, modify the value, and save it directly to the session.
  - **Mandatory Final Review Checkbox:** Applicant must check *"I have verified all filled draft values against my original certificates"* before enabling the final PDF export.

---

### 3.6 Component 6: Watermarked Draft PDF Generator (`draft_pdf_generator.py`)
- **Purpose:** Render a downloadable, structured, high-resolution application draft.
- **Key Capabilities:**
  - **ReportLab Flowables & Table Layout:** Clean tabular presentation formatted like standard Indian public service forms.
  - **Diagonal Prominent Watermark:** Every page bears a semi-transparent gray watermark:  
    `"DRAFT APPLICATION — REVIEWED BY APPLICANT — NOT AN OFFICIAL SUBMISSION"`
  - **Header Notice:**
    > *"DISCLAIMER: This document is an applicant-reviewed preliminary draft generated by FormSaathi AI for personal verification and preparation. It has NOT been submitted to any government authority or examination board. The applicant must submit their official application through the designated government portal."*
  - **Audit Metadata:** Includes session timestamp, document provenance summary, and verified fields count.

---

## 4. REST API Endpoint Design for Phase 4

All Phase 4 endpoints integrate with existing session middleware (`resolve_session`) and support both cookie and `X-Session-ID` authentication:

| HTTP Method | Endpoint Path | Request Body | Response Payload | Description |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/forms/upload-template` | Multipart File (`.pdf`, `.jpg`, `.png`) | `DetectedFormStructure` | Upload a blank or partially completed form to detect fields and labels. |
| `GET` | `/api/forms/draft` | None (Session resolved) | `FormDraftState` | Retrieve the active form draft populated with mapped profile values and provenance. |
| `POST` | `/api/forms/draft/update-field` | `{ field_id, value, is_verified }` | `UpdatedDraftResponse` | Manually edit or confirm an individual field in the draft form. |
| `POST` | `/api/forms/explain-field` | `{ field_id, language: "en"|"hi"|"hinglish" }` | `FieldExplanation` | Get plain-language guidance, rules, and examples for a specific form field. |
| `GET` | `/api/forms/missing-checklist` | None (Session resolved) | `MissingChecklistResponse` | Get categorized list of missing fields and required supporting documents. |
| `GET` | `/api/forms/export-draft-pdf` | None (Session resolved) | Binary Stream (`application/pdf`) | Download the official watermarked draft PDF application. |

---

## 5. Technology Stack Preservation Guarantee

The entire Phase 4 implementation will run strictly on our existing verified environment:

| Technology Component | FormSaathi Implementation | Modification in Phase 4? |
| :--- | :--- | :--- |
| **Runtime** | Python 3.12 | **Preserved (No Change)** |
| **API Framework** | FastAPI + Uvicorn | **Preserved (Extended with Phase 4 routes)** |
| **Frontend** | HTML5, CSS3, Vanilla Modern JavaScript | **Preserved (Extended with Form Assistant view)** |
| **OCR Engine** | EasyOCR + PyTorch | **Preserved (Used for form template scanning)** |
| **Computer Vision** | OpenCV (CLAHE, Deskew, Denoise) | **Preserved (Applied to form template images)** |
| **PDF Ingestion** | `pypdfium2` streaming | **Preserved (Used for multi-page form templates)** |
| **PDF Generation** | ReportLab | **Preserved (Extended with Draft Watermark Engine)** |
| **RAG Knowledge Base**| TF-IDF Vectorizer + Scikit-Learn | **Preserved (Integrated for field legal context)** |
| **LLM Provider** | Groq Cloud (Llama-3) + Rule Extractor | **Preserved (Used for conversational field guidance)** |
| **Session Isolation** | In-Memory `SessionStore` (Thread Locks) | **Preserved (Extended with `FormDraftState`)** |
| **Security & Privacy** | UIDAI Aadhaar Masking & CSPRNG Tokens | **Preserved (Fully Enforced on Form Drafts)** |

**Zero external databases (MySQL, MongoDB, PostgreSQL) and zero heavy vector frameworks (LangChain, LlamaIndex, ChromaDB) will be added.**

---

## 6. Implementation Milestones (Step-by-Step Roadmap)

Following user approval, implementation will proceed through six modular, test-driven milestones:

```mermaid
flowchart LR
    M1["Milestone 4.1\nForm Structure Detector & Field Models"]
    M2["Milestone 4.2\nSmart Profile-to-Form Mapping & Provenance"]
    M3["Milestone 4.3\nMultilingual Field Explainer & Checklist Engine"]
    M4["Milestone 4.4\nWatermarked Draft PDF Generator"]
    M5["Milestone 4.5\nFrontend Interactive Form Assistant UI"]
    M6["Milestone 4.6\nMaster Test Suite & Verification (375+ Tests)"]

    M1 --> M2 --> M3 --> M4 --> M5 --> M6
```

### Milestone 4.1: Form Structure Detector & Schema (`form_structure_detector.py`)
- Define `DetectedFormField`, `FormTemplateStructure`, and `FormDraftState` in `models.py`.
- Implement regex and layout heuristics to detect form labels, field boundaries, and mandatory indicators (`*`, `mandatory`, `अनिवार्य`) in English and Hindi.
- Add unit tests verifying form detection across synthetic English and Hindi form templates.

### Milestone 4.2: Smart Profile-to-Form Data Mapping & Provenance Tracking (`form_filler_service.py`)
- Map canonical `ApplicantProfile` fields into detected form schema.
- Attach provenance metadata (`source_type`, `source_document`, `confidence`).
- Enforce verified field locking (`is_locked=True`) so pre-verified data is protected against accidental overwrites.
- Implement conflict flagging for contradictory values.

### Milestone 4.3: Multilingual Field Explainer & Missing Document Checklist Engine
- Implement `explain_form_field(field_id, lang)` generating simple explanations in English, Devanagari Hindi, and Hinglish.
- Curate realistic example strings clearly stamped with `[EXAMPLE ONLY]`.
- Implement `generate_missing_checklist()` generating categorized missing fields and mapping them to required physical documents.

### Milestone 4.4: Watermarked Draft Application PDF Generator (`draft_pdf_generator.py`)
- Build a ReportLab canvas drawing class with diagonal semi-transparent watermark text:  
  `"DRAFT APPLICATION — REVIEWED BY APPLICANT — NOT AN OFFICIAL SUBMISSION"`.
- Format field values, provenance notes, and applicant verification signatures in a clean tabular grid.
- Prominently feature the non-submission disclaimer at the top and bottom of every page.

### Milestone 4.5: Frontend Interactive Form Assistant UI
- Add a new "Form Assistant" navigation tab / panel in `frontend/index.html`.
- Build the Form Template Upload Dropzone.
- Build the Interactive Draft Form Preview with inline editing and conflict indicators.
- Build the Field Guidance Drawer with language toggle (English / Hindi / Hinglish).
- Add the mandatory verification checkbox before unlocking the Draft PDF Download button.

### Milestone 4.6: Comprehensive Verification & Master Testing Suite
- Author `backend/tests/test_phase4_form_filling.py` containing 50+ new automated test cases.
- Verify:
  - English and Hindi form template parsing.
  - Required vs. optional field detection.
  - Profile-to-form data mapping accuracy.
  - Source document provenance preservation.
  - Conflict detection and verified field locking.
  - Trilingual field explanations and example rendering.
  - Missing field checklist and supporting document mapping.
  - PDF watermark generation and non-submission disclaimer.
  - Zero regression across all 326 existing Phase 1–3.1 tests (Targeting **375+ total passing tests**).

---

## 7. Security, Privacy & Ethical Guardrails

Phase 4 strictly upholds all Phase 3.1 security achievements:
1. **No Hallucination of Personal Identifiers:** If an applicant has not provided a phone number or PAN, the form draft leaves the field blank (`None`). FormSaathi will never invent or guess personal information.
2. **Explicit Non-Submission Disclaimer:** FormSaathi will never claim that an application has been submitted to a government agency. The output is strictly labeled as a user-verified preparatory draft.
3. **No Automatic Government Portal Interception:** FormSaathi does not attempt automated bot submissions, CAPTCHA bypasses, or unauthorized logins to external government websites.
4. **UIDAI Aadhaar Masking Preserved:** In all draft preview JSON responses, Aadhaar numbers are masked (`XXXX-XXXX-1234`). Only the final applicant-generated PDF contains the full number for printing.
5. **Session Isolation Maintained:** Form drafts, uploaded templates, and field edits are isolated within the caller's session thread lock.

---

## 8. Viva Presentation Defense Strategy for Examiners

When presenting Phase 4 during your B.Tech project defense:
1. **The Core Innovation Question:**  
   *Examiner: "There are already PDF form fillers like Adobe Acrobat. Why is FormSaathi different?"*  
   *Your Answer:*  
   > *"Sir/Ma'am, standard PDF tools like Adobe only provide blank text boxes—they possess zero semantic understanding of government regulations.
   > 
   > FormSaathi AI is an **intelligent application companion**. It doesn't just fill boxes; it:
   > 1. Extracts data from original documents (marksheets, caste certificates) and tracks exact source provenance.
   > 2. Explains complex requirements in simple Hindi and Hinglish.
   > 3. Identifies missing supporting certificates before submission, preventing costly application rejections.
   > 4. Protects verified citizen data with UIDAI masking and session encryption."*
2. **The Live Demo Flow:**
   - Step 1: Upload a blank scholarship application form.
   - Step 2: Show FormSaathi automatically identifying fields (*"Name, Category, Income, Bank Account"*).
   - Step 3: Show verified data from the earlier uploaded Class 10 marksheet seamlessly populating the form with green verification badges.
   - Step 4: Show a missing field (*"Annual Family Income"*) triggering a checklist prompt: *"Please upload your Tehsildar Income Certificate"*.
   - Step 5: Export the watermarked Draft PDF and highlight the legal non-submission disclaimer.

---

## 9. Conclusion & Approval Request

This plan provides an airtight, modular, and academically rigorous blueprint to transform FormSaathi AI into an intelligent form-filling assistant while strictly maintaining our existing software stack and zero-regression test record.

**In accordance with your instructions, I have paused execution and will not write or modify any backend or frontend code until you have reviewed this plan and given your explicit approval to proceed.**
