# FormSaathi AI — Phase 3 Technical Architecture
**Milestone:** Smart Form Section Understanding, Official Knowledge Base & RAG Assistant  
**Author:** FormSaathi Engineering Team  
**Status:** Completed & Validated (74/74 Automated Tests Passing)

---

## 1. System Overview

Phase 3 transforms FormSaathi from an OCR document extractor into an **intelligent, explainable public service assistant**. It introduces three core AI/ML systems:
1. **Smart Form Section Understanding Engine**: Automatically segments unstructured OCR document lines into 10 standard Indian government form sections with bilingual (English & Hindi) explainability.
2. **Official Knowledge Base & Vector RAG Pipeline**: Provides strict, factually grounded answers to eligibility and document questions with complete provenance citations (title, ministry, URL, page number, verified date) and zero hallucination.
3. **Smart Field Mapping & Verification Engine**: Connects OCR entity extractions to canonical `ApplicantProfile` fields with confidence scores, conflict alerts, and protection for user-verified fields.

```mermaid
flowchart TD
    UserUpload[User Upload: Image or Multi-page PDF] --> SecFilter[Upload Security & Pillow Validation]
    SecFilter --> ImgProc[OpenCV Preprocessing: Deskew, CLAHE, Denoise]
    ImgProc --> EasyOCR[EasyOCR Engine: Word Bounding Boxes & Confidence]
    EasyOCR --> Lines[Structured Text Lines & Parsed Entities]
    
    Lines --> SecEngine[Form Section Understanding Engine]
    SecEngine --> ClassSections[10 Standard Form Sections: English + Hindi]
    
    Lines --> MapEngine[Smart Field Mapping Engine]
    MapEngine --> ProfileStore[(Isolated SessionData Store)]
    ProfileStore --> ConfDetect{Conflict or Verified?}
    ConfDetect -->|Verified| ProtAction[Protect Field from Overwrite]
    ConfDetect -->|Conflict| WarnAction[Flag Amber Conflict Pill]
    ConfDetect -->|Clean Match| AutoAction[Auto-Apply Field]
    
    UserChat[User Query: English / Hindi / Hinglish] --> RAGRouter{Is Guideline Question?}
    RAGRouter -->|Yes| VectorRetriever[Hybrid Vector Store: TF-IDF + Keyword Boost]
    VectorRetriever --> GroundCheck{Similarity >= 0.15?}
    GroundCheck -->|No| Reject[Honest Refusal: 'Could not verify from official circulars']
    GroundCheck -->|Yes| PromptDefense[Prompt Injection Defense & Citation Builder]
    PromptDefense --> AnswerGen[Grounded Answer + Clickable Provenance Citations]
    RAGRouter -->|No| ProfileUpdate[Conversational Profile Gap-Filling]
```

---

## 2. Core Architecture Modules

### A. Section Understanding (`app/services/section_understanding.py`)
- **Enumeration**: 10 canonical form section types:
  - `PERSONAL_INFO` (`व्यक्तिगत विवरण`)
  - `CONTACT_INFO` (`संपर्क विवरण`)
  - `EDUCATIONAL_QUALIFICATIONS` (`शैक्षणिक योग्यता`)
  - `RESERVATION_CATEGORY` (`आरक्षण एवं श्रेणी`)
  - `DOMICILE_RESIDENCE` (`मूल निवास एवं अधिवास`)
  - `FAMILY_INFO` (`पारिवारिक विवरण`)
  - `INCOME_INFO` (`आय विवरण`)
  - `DECLARATION_CONSENT` (`घोषणा एवं सहमति`)
  - `SUPPORTING_DOCS` (`संलग्न दस्तावेज`)
  - `UNKNOWN` (`अवर्गीकृत भाग`)
- **Multi-pass Segmentation**:
  1. *Sliding Window Analysis*: Scans windows of 4 lines with a step of 2 to identify headers and field groupings.
  2. *Bilingual Lexicon Matching*: Scans both English legal terms (e.g., `matriculation`, `roll number`, `creamy layer`) and Hindi terms (e.g., `अनुक्रमांक`, `शैक्षणिक योग्यता`, `जाति प्रमाण पत्र`).
  3. *Bucket Merging*: Combines contiguous line ranges of identical section types and calculates aggregate confidence.
  4. *Whole-Document Fallback*: If sliding windows produce no matches, evaluates whole-document text to prevent false negatives.

### B. Official Knowledge Base & RAG Pipeline (`app/services/rag_service.py`)
- **Curated Authentic Sources**:
  - `nsp_scholarship_guidelines.md` (MeitY & Ministry of Minority Affairs)
  - `upsc_civil_services_guidelines.md` (Union Public Service Commission)
  - `dopt_caste_ews_domicile_guidelines.md` (Department of Personnel & Training)
  - `cbse_marksheet_verification_guidelines.md` (Central Board of Secondary Education)
- **Ingestion & Provenance**:
  - Each chunk preserves `chunk_id`, `document_slug`, `section_heading`, and full `provenance` metadata.
- **Hybrid Retrieval**:
  - In-memory TF-IDF n-gram vectorization ($n \in [1, 2]$) with sublinear TF scaling.
  - Domain-specific keyword salience boosting for critical legal terms (`EWS`, `OBC`, `UPSC`, `CBSE`, `NSP`, `DoPT`, `8,00,000`, `2,50,000`, `PFMS`, `DigiLocker`).
  - Hinglish query expansion (e.g., `aamdani` $\rightarrow$ `income`, `kitne saal` $\rightarrow$ `validity`).
- **Prompt Injection Defense**:
  - Strips HTML tags, XML markers, and adversarial override strings (`ignore previous instructions`, `developer mode`, `system prompt`).
  - Strict grounding prompt preventing LLM hallucination.
  - Honest rejection with `is_grounded: False` when evidence is insufficient.

### C. Smart Field Mapping Engine (`app/services/field_mapping.py`)
- **Field Alignment**: Maps raw extracted keys (`name`, `dob`, `category`, `roll_number`, `aadhaar`) to canonical dotted paths (`personal.full_name`, `personal.date_of_birth`, etc.).
- **Verified Protection**: When a field is verified by the applicant, `session_data.verified_fields` stores the target path. Future document uploads or conversational updates cannot overwrite it without explicit confirmation.
- **Conflict Detection**: When an extracted value differs from an existing unverified profile value, flags `has_conflict=True` with `suggested_action="conflict_resolution"` and exposes both candidates in the UI.

---

## 3. Security & Concurrency Verification
- Thread-safe mutations across isolated `SessionData` instances using `threading.Lock`.
- Private caching headers (`Cache-Control: no-store, no-cache, must-revalidate, private`) across profile and PDF endpoints.
- Total zero cross-talk between user sessions.
