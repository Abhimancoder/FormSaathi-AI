# FormSaathi AI — Complete API Documentation
**FastAPI Backend Specification (Phases 1, 2, and 3)**  
**Base URL:** `http://localhost:8000`

---

## 1. System Endpoints

### `GET /api/health`
Checks backend services, OCR engine, LLM integration, and active session count.
- **Response**:
  ```json
  {
    "status": "healthy",
    "app": "FormSaathi",
    "version": "1.0.0",
    "groq_configured": true,
    "ocr_engine": "EasyOCR + PyTorch",
    "integrity_engine": "Pydantic v2",
    "pdf_engine": "ReportLab",
    "session_management": "Isolated Per-User Sessions",
    "active_sessions": 1
  }
  ```

---

## 2. Document Processing & Section Understanding

### `POST /api/upload`
Uploads a document (JPEG, PNG, or multi-page PDF up to 20 pages, max 10MB).
- **Multipart Form Field**: `file: UploadFile`
- **Response**:
  ```json
  {
    "success": true,
    "session_id": "string",
    "filename": "class10_marksheet.jpg",
    "total_pages": 1,
    "overall_confidence": 0.96,
    "low_confidence_count": 0,
    "requires_manual_review": false,
    "sections": {
      "total_sections_detected": 2,
      "sections": [
        {
          "section_type": "educational_qualifications",
          "title_en": "Educational Qualifications",
          "title_hi": "शैक्षणिक योग्यता",
          "confidence": 0.95
        }
      ]
    },
    "field_mappings": [
      {
        "target_field": "personal.full_name",
        "extracted_value": "Rahul Sharma",
        "suggested_action": "auto_apply",
        "mapping_confidence": 0.95
      }
    ],
    "profile": { ... },
    "completion_percentage": 50
  }
  ```

### `POST /api/sections`
Analyzes text lines and returns detected form sections.
- **Request Body**:
  ```json
  {
    "lines": ["PERSONAL INFORMATION", "Candidate Name: Aarti Singh", "DOB: 12/04/2003"]
  }
  ```
- **Response**: `FormUnderstandingResult`

---

## 3. Grounded RAG & Official Knowledge Base

### `POST /api/rag-query`
Direct query to the official government guidelines knowledge base.
- **Request Body**:
  ```json
  {
    "query": "What is the family income limit for EWS reservation?",
    "top_k": 3
  }
  ```
- **Response**:
  ```json
  {
    "answer": "According to official guidelines from Department of Personnel and Training (DoPT)...",
    "citations": [
      {
        "title": "DoPT Reservation, Creamy Layer & Domicile Guidelines",
        "issuing_authority": "Department of Personnel and Training, Govt of India",
        "page_number": 1,
        "source_url": "https://dopt.gov.in/notifications/oms-and-orders/reservation",
        "last_verified_date": "2024-03-15",
        "chunk_id": "dopt_caste_ews_domicile_guidelines_chk_002"
      }
    ],
    "similarity_score": 0.38,
    "is_grounded": true,
    "disclaimer": "Official guidelines are for informational assistance..."
  }
  ```

---

## 4. Field Mapping & Verification

### `GET /api/field-mappings`
Returns field mappings, conflicts, and verification statuses for calling session.
- **Headers**: `X-Session-ID` or session cookie

### `POST /api/field-mappings/confirm`
Confirms a mapping and marks it verified.
- **Request Body**:
  ```json
  {
    "target_field": "personal.full_name",
    "confirmed_value": "Rahul Sharma",
    "is_verified": true
  }
  ```

---

## 5. Conversational & Profile Endpoints

### `POST /api/chat`
Conversational chat. Routes guideline queries to RAG with citations, and personal details to profile gap-filling.

### `GET /api/profile`
Retrieves applicant profile for active session.

### `POST /api/profile`
Manual JSON profile update.

### `GET /api/export-pdf`
Generates and downloads ReportLab PDF dossier.

### `POST /api/reset`
Resets applicant profile for the calling session.
