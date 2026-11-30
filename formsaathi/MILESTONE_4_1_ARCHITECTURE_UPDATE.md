# FormSaathi AI — Milestone 4.1 Architecture Update

**Project:** FormSaathi AI  
**Academic Context:** B.Tech 2nd-Year CSE (Data Science & AI) Training Project  
**Author:** Software Architect & Principal AI Engineer  
**Milestone:** Phase 4 — Milestone 4.1: Form Structure Detector & Field Models  
**Status:** ARCHITECTURAL UPDATE  
**Date:** November 2026

---

## 1. System Integration Overview

Milestone 4.1 introduces the **Form Structure Detection Pipeline**, establishing the foundation for intelligent form-filling assistance in FormSaathi AI:

```mermaid
flowchart TD
    subgraph "Ingestion & Computer Vision"
        Input["Uploaded Form Template (PDF / Image)"] --> StreamGuard["validate_and_read_upload() (10MB Ceiling)"]
        StreamGuard --> Preprocess["OpenCV Preprocessing (CLAHE, Deskew, Denoise)"]
        Preprocess --> OCR["EasyOCR Engine (Word Confidence & Bounding Boxes)"]
    end

    subgraph "Milestone 4.1: Structure Detection Engine"
        OCR --> Lines["Flat Text Lines + Page Numbers + OCRItems"]
        Lines --> TableCheck["Educational Table Detector (_detect_table_structure)"]
        Lines --> ChoiceCheck["Checkbox & Radio Detector (_detect_checkboxes_and_choices)"]
        Lines --> LabelMatcher["Bilingual Label Matcher (English & Hindi Patterns)"]
        Lines --> ReqDetector["Mandatory / Optional Detector (*, compulsory, अनिवार्य)"]
        Lines --> ValDetector["Existing Value Detector (Blank vs Partially Filled)"]
        
        TableCheck --> FormStructure["DetectedFormStructure"]
        ChoiceCheck --> FormStructure
        LabelMatcher --> FormStructure
        ReqDetector --> FormStructure
        ValDetector --> FormStructure
    end

    subgraph "Session State & Isolation"
        FormStructure --> Session["SessionData.detected_form (Thread-Safe Lock)"]
    end

    subgraph "Upcoming: Milestone 4.2 Pipeline"
        Session -.-> MappingEngine["Milestone 4.2: Smart Profile-to-Form Mapping Engine"]
        Profile["ApplicantProfile (Verified & Masked)"] -.-> MappingEngine
    end
```

---

## 2. Core Model Schemas

```mermaid
classDiagram
    class FormFieldType {
        <<enumeration>>
        TEXT
        NUMBER
        DATE
        CHECKBOX
        RADIO
        TABLE_CELL
        SIGNATURE
        ADDRESS
        UNKNOWN
    }

    class DetectedFormField {
        +str field_id
        +str label_raw
        +str label_clean
        +Optional[str] label_en
        +Optional[str] label_hi
        +FormFieldType field_type
        +str section_type
        +str section_title
        +bool is_required
        +bool is_optional
        +str requirement_source
        +Optional[str] existing_value
        +Optional[str] suggested_profile_key
        +int page_number
        +Optional[OCRBoundingBox] bbox
        +float ocr_confidence
        +float detection_confidence
        +bool is_inferred
        +bool requires_review
        +Optional[str] review_reason
        +list[str] choices
        +Optional[dict] table_metadata
    }

    class DetectedFormSection {
        +str section_id
        +str section_type
        +str title_en
        +str title_hi
        +int page_number
        +list[DetectedFormField] fields
        +float confidence
    }

    class DetectedFormStructure {
        +str form_id
        +str filename
        +int total_pages
        +str language_detected
        +bool is_blank_form
        +int total_fields_detected
        +int required_fields_count
        +int optional_fields_count
        +int uncertain_fields_count
        +list[DetectedFormSection] sections
        +list[DetectedFormField] flat_fields
        +int tables_detected
        +int checkboxes_detected
        +str summary
        +float created_at
    }

    DetectedFormStructure "1" *-- "many" DetectedFormSection
    DetectedFormSection "1" *-- "many" DetectedFormField
    DetectedFormField --> FormFieldType
```

---

## 3. Data Flow from Milestone 4.1 to Milestone 4.2

1. **Output of Milestone 4.1:**  
   `DetectedFormStructure` represents the detected target form, including:
   - Target form fields with their canonical profile target paths (`personal.full_name`, `personal.date_of_birth`, `academic.roll_number`, etc.).
   - Mandatory indicators (`is_required=True`).
   - Blank vs partially completed status.
   - Bounding boxes and page numbers.
2. **Input to Milestone 4.2:**  
   In Milestone 4.2, the `form_filler_service.py` will take:
   - The applicant's existing verified `ApplicantProfile`.
   - The `DetectedFormStructure` from Milestone 4.1.
   - It will map the values, attach provenance notes (which document provided the value), detect conflicts, and lock verified fields.

---

## 4. Architectural Sign-Off

Milestone 4.1 provides a clean, decoupled foundation that strictly preserves all existing Phase 1, 2, 3, and 3.1 features while enabling high-accuracy form structure detection.
