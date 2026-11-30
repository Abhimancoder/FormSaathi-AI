# FormSaathi AI — Smart Field Mapping & Conflict Resolution Guide

---

## 1. Overview
The **Smart Field Mapping Engine** bridges extracted OCR entities with the canonical `ApplicantProfile`. It eliminates silent overwrites, flags conflicting records, and gives applicants total control to review and confirm their details.

---

## 2. Field Lifecycle & Actions

| Status / Action | Condition | UI Indication | Action Required |
| :--- | :--- | :--- | :--- |
| `auto_apply` | Target field in profile is empty, and OCR confidence $\ge 0.85$ | Blue pill | Applied to profile automatically; user can review. |
| `review` | Low OCR confidence or partial text alignment | Yellow pill | Manual confirmation recommended. |
| `conflict_resolution` | Profile already contains a value differing from document extraction | Amber warning box | User prompted: Choose existing value or accept document value. |
| `protected` | Field has been previously confirmed/verified by user (`is_verified=True`) | Green lock badge | Protected from all future automatic overwrites. |

---

## 3. Conflict Detection Algorithm

```python
# Pseudocode of Conflict Detection in field_mapping.py
if target_field in verified_fields:
    suggested_action = "protected"
    explanation = "Field is already verified by applicant. Protected against overwrite."
elif current_profile_value is not None and current_profile_value != extracted_value:
    has_conflict = True
    conflicting_values = [current_profile_value, extracted_value]
    suggested_action = "conflict_resolution"
    explanation = f"Conflict: Profile has '{current_profile_value}', document has '{extracted_value}'."
else:
    suggested_action = "auto_apply"
```

---

## 4. API Operations
- **Inspect Mappings**: `GET /api/field-mappings` returns all mapped items and conflict counts for the active session.
- **Confirm / Protect Field**: `POST /api/field-mappings/confirm` with:
  ```json
  {
    "target_field": "personal.category",
    "confirmed_value": "OBC",
    "is_verified": true
  }
  ```
  Updates the profile atomically and adds `personal.category` to `session.verified_fields`.
