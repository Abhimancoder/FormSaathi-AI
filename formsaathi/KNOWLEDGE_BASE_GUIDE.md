# FormSaathi AI — Official Knowledge Base Guide
**Curated Public Service Documents & Provenance Standard**

---

## 1. Provenance Schema
Every official guideline in FormSaathi AI is stored as a Markdown file with structured YAML frontmatter:

```yaml
---
title: Official Document Title
issuing_authority: Government Ministry or Statutory Board
source_url: https://official.gov.in/path/to/notice
publication_date: YYYY-MM-DD
last_verified_date: YYYY-MM-DD
version_status: Active
page_number: 1
---
```

---

## 2. Included Official Documents

### 1. National Scholarship Portal (NSP) Guidelines
- **Path**: `app/knowledge_base/documents/nsp_scholarship_guidelines.md`
- **Authority**: Ministry of Electronics and Information Technology (MeitY) & Ministry of Minority Affairs
- **Key Rules**:
  - Annual family income ceiling: Rs. 2,50,000 for post-matric / merit-cum-means; Rs. 1,00,000 for pre-matric.
  - Mandatory Aadhaar-Based Payment System (ABPS) via PFMS.
  - Bank account must be active, operative, and seeded with Aadhaar.
  - L1 (Institute Nodal Officer) and L2 (District/State Nodal Officer) two-stage verification workflow.

### 2. UPSC Examination Document Guidelines
- **Path**: `app/knowledge_base/documents/upsc_civil_services_guidelines.md`
- **Authority**: Union Public Service Commission (UPSC)
- **Key Rules**:
  - Matriculation / Secondary Examination Certificate is conclusive legal proof of Name and DOB.
  - EWS Certificate must be issued based on preceding financial year gross income and valid for current exam year.
  - Crucial Date Rule: Certificates must be issued on or before the closing date of the application.
  - PwBD candidates require UDID card or 40%+ disability certificate from authorized Medical Board.

### 3. DoPT Reservation, Creamy Layer & Domicile Guidelines
- **Path**: `app/knowledge_base/documents/dopt_caste_ews_domicile_guidelines.md`
- **Authority**: Department of Personnel and Training (DoPT), Govt of India
- **Key Rules**:
  - OBC Non-Creamy Layer ceiling: Rs. 8,00,000 gross annual family income for 3 consecutive years.
  - EWS asset exclusions: 5 acres agricultural land, 1000 sq ft flat, 100 sq yd plot in notified municipalities.
  - Domicile / Permanent Residence Certificate requirements for state quotas.

### 4. CBSE Marksheet Verification & Regulations
- **Path**: `app/knowledge_base/documents/cbse_marksheet_verification_guidelines.md`
- **Authority**: Central Board of Secondary Education (CBSE)
- **Key Rules**:
  - 8-digit Roll Number, 5-digit School Code, Center Code, and Admit Card ID formats.
  - Class 10/12 passing criteria (minimum 33% marks).
  - Legal validity of DigiLocker digital marksheets with QR codes under Section 4 of IT Act 2000.

---

## 3. How to Add a New Official Circular
1. Create a new `.md` file inside `formsaathi/backend/app/knowledge_base/documents/`.
2. Populate the required frontmatter (`title`, `issuing_authority`, `source_url`, `publication_date`, `last_verified_date`).
3. Add structured content using `##` markdown headings for sections.
4. Restart the backend or re-instantiate `VectorRetriever`. The ingestion pipeline automatically chunks and indexes the new document!
