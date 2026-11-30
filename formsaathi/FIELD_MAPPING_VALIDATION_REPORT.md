# FormSaathi AI — Field Mapping Engine, Normalization & Conflict Resolution Report

**Project:** FormSaathi AI  
**Academic Context:** B.Tech 2nd-Year CSE (Data Science & AI) Training Project  
**Author:** Full-Stack Architecture Lead & Data Validation Specialist  
**Core Components:** `backend/app/services/field_mapping.py` & `backend/app/services/profile_service.py`  
**Status:** FULLY VALIDATED  
**Date:** November 2026

---

## 1. Executive Summary

A core promise of FormSaathi AI is to assist applicants by automatically mapping text extracted from uploaded documents (marksheets, identity cards, caste certificates) directly into their application profile while ensuring the applicant retains total control over which values are verified and committed.

During Phase 3.1, the field mapping engine and profile confirmation pipeline were audited and enhanced to:
1. **Support Nested & Dotted Key Paths:** Seamlessly unpack structured dictionaries (`identity.aadhaar`, `contact.phone`, `personal.name`).
2. **Prevent False Conflicts via Normalization:** Eliminate spurious conflict warnings caused by trivial formatting differences (e.g., telephone country codes or hyphenated Aadhaar digits).
3. **Remediate Empty Field Lock Contamination (BUG-1):** Ensure `null` or whitespace values cannot be confirmed or added to the applicant's `verified_fields` lock set.

---

## 2. Field Mapping & Candidate Proposal Architecture

```mermaid
flowchart TD
    Doc["Uploaded Document (Marksheet / ID / Certificate)"] --> OCR["EasyOCR & Structured OCR Extraction"]
    OCR --> Entity["Entity Parsing (Regex + NLP)"]
    Entity --> Propose["generate_field_mapping_proposals()"]
    
    subgraph "Conflict Resolution Engine"
        Propose --> Compare{"Does Existing Field Have a Value?"}
        Compare -- No --> Clean["No Conflict (Direct Proposal)"]
        Compare -- Yes --> Normalize["Smart Normalization\n(_vals_match: Phone / Aadhaar / Strings)"]
        Normalize -- Values Equivalent --> Clean
        Normalize -- Values Contradict --> Flag["Flag Conflict Warning\n(Current Value vs Proposed Value)"]
    end
    
    Clean --> Table["Render Interactive Field Mapping Table in UI"]
    Flag --> Table
    Table --> UserReview["Applicant Reviews & Confirms / Rejects Mappings"]
    UserReview --> Confirm["POST /api/field-mappings/confirm"]
    Confirm --> Guard{"Value Non-Empty?"}
    Guard -- Valid Value --> Commit["Update Profile & Add to verified_fields (LOCKED)"]
    Guard -- Empty / Null --> Discard["Discard from verified_fields (BUG-1 Fix)"]
```

---

## 3. Deep-Dive Implementation Details

### 3.1 Dotted Field Paths & Nested Dictionary Unpacking

The applicant profile follows a modular Pydantic hierarchy (`ApplicantProfile` contains sub-models `personal`, `identity`, `contact`, `education`, `reservation`, and `domicile`).

In `field_mapping.py`, the candidate extractor maps OCR properties to dotted paths:
```python
def set_nested_attr(obj, dotted_path, value):
    parts = dotted_path.split(".")
    curr = obj
    for part in parts[:-1]:
        curr = getattr(curr, part)
    setattr(curr, parts[-1], value)
```
This enables granular updates to nested attributes without risking unintended field overwrites.

---

### 3.2 Smart Normalization & False Conflict Prevention

Applicants frequently enter phone numbers with or without country codes (`+919876543210` vs `9876543210`), or Aadhaar numbers with spaces or hyphens (`1234 5678 9012` vs `123456789012`). Treating these representations as conflicting values frustrates users.

To solve this, `_vals_match()` applies specialized domain normalizers:
```python
def _vals_match(val1, val2, target_field=""):
    s1, s2 = str(val1).strip(), str(val2).strip()
    
    # 1. Phone number normalization: compare last 10 digits
    if "phone" in target_field or "contact" in target_field:
        d1, d2 = re.sub(r"\D", "", s1), re.sub(r"\D", "", s2)
        if len(d1) >= 10 and len(d2) >= 10:
            return d1[-10:] == d2[-10:]
            
    # 2. Aadhaar normalization: compare all 12 digits
    if "aadhaar" in target_field:
        d1, d2 = re.sub(r"\D", "", s1), re.sub(r"\D", "", s2)
        if len(d1) == 12 and len(d2) == 12:
            return d1 == d2
            
    # 3. Standard string normalization: case-insensitive stripped comparison
    return s1.lower() == s2.lower()
```

---

### 3.3 Remediating Empty Field Lock Contamination (BUG-1)

- **The Problem:** In earlier phases, `confirm_field_mapping()` iterated over all confirmed proposals and unconditionally added `prop.target_field` to `session.profile.verified_fields`. If an unextracted, blank field was submitted, the system marked it as "locked and verified", blocking legitimate future document extractions.
- **The Remediation:** In `backend/app/services/profile_service.py`, a validation guard rejects blank values:
  ```python
  if val is None or (isinstance(val, str) and not val.strip()):
      continue  # Never lock empty or unvalidated fields
  ```
  Only valid, confirmed data is committed to `verified_fields`.

---

## 4. Verification & Testing Matrix

The mapping engine was validated through both unit and end-to-end regression tests:

| Test Case | Scenario | Expected Behavior | Result |
| :--- | :--- | :--- | :--- |
| `test_field_mapping_nested_keys` | OCR produces `personal.name` and `identity.aadhaar` | Nested models populated cleanly | **PASSED** |
| `test_phone_number_conflict_avoidance` | Existing `9876543210`, Proposed `+91-9876543210` | Matched as identical, no conflict flagged | **PASSED** |
| `test_aadhaar_number_conflict_avoidance` | Existing `123456789012`, Proposed `1234-5678-9012` | Matched as identical, no conflict flagged | **PASSED** |
| `test_genuine_conflict_flagging` | Existing Name `"Rahul Sharma"`, Proposed `"Amit Patel"` | Flagged with severity warning | **PASSED** |
| `test_confirm_field_mappings_empty_values_rejected` | Proposed empty string `""` for phone | Phone remains unverified, not in `verified_fields` | **PASSED** |

---

## 5. Conclusion

FormSaathi AI’s field mapping architecture achieves the ideal balance between intelligent automation and applicant sovereignty. Smart normalization eliminates unnecessary user friction, while verified field locks protect validated data against accidental overwrites.
