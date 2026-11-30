"""
Comprehensive unit tests for FormSaathi Pydantic v2 data models,
normalizers, and fault-tolerant profile builder.
"""

from datetime import date
import pytest
from app.models import (
    Address,
    AcademicDetails,
    ApplicantProfile,
    IdentityNumbers,
    PersonalDetails,
    build_profile_leniently,
    merge_profiles,
    normalize_aadhaar,
    normalize_date,
    normalize_pan,
    normalize_percentage,
    normalize_phone,
    normalize_pincode,
    normalize_text,
)


class TestNormalizers:
    def test_normalize_date_valid_formats(self):
        assert normalize_date("2003-08-15") == "2003-08-15"
        assert normalize_date("15/08/2003") == "2003-08-15"
        assert normalize_date("15-08-03") == "2003-08-15"
        assert normalize_date("15.08.2003") == "2003-08-15"
        assert normalize_date("15 August 2003") == "2003-08-15"
        assert normalize_date("15th Aug, 2003") == "2003-08-15"
        assert normalize_date("Aug 15 2003") == "2003-08-15"

    def test_normalize_date_empty_and_invalid(self):
        assert normalize_date(None) is None
        assert normalize_date("") is None
        assert normalize_date("N/A") is None
        assert normalize_date("null") is None

        with pytest.raises(ValueError):
            normalize_date("31/02/2003")  # Impossible calendar date

        with pytest.raises(ValueError):
            normalize_date("not a date")

    def test_normalize_aadhaar(self):
        assert normalize_aadhaar("1234 5678 9012") == "123456789012"
        assert normalize_aadhaar("1234-5678-9012") == "123456789012"
        assert normalize_aadhaar("123456789012") == "123456789012"
        assert normalize_aadhaar(None) is None
        assert normalize_aadhaar("") is None

        with pytest.raises(ValueError):
            normalize_aadhaar("12345")  # Too short

        with pytest.raises(ValueError):
            normalize_aadhaar("1234567890123")  # Too long

        with pytest.raises(ValueError):
            normalize_aadhaar("1234abcd9012")  # Non-numeric

    def test_normalize_phone(self):
        assert normalize_phone("9876543210") == "9876543210"
        assert normalize_phone("+91 98765 43210") == "9876543210"
        assert normalize_phone("919876543210") == "9876543210"
        assert normalize_phone("09876543210") == "9876543210"
        assert normalize_phone(None) is None

        with pytest.raises(ValueError):
            normalize_phone("5876543210")  # Invalid starting digit (must be 6-9)

        with pytest.raises(ValueError):
            normalize_phone("98765")  # Too short

    def test_normalize_pan(self):
        assert normalize_pan("abcde1234f") == "ABCDE1234F"
        assert normalize_pan("ABCDE1234F") == "ABCDE1234F"
        assert normalize_pan(None) is None

        with pytest.raises(ValueError):
            normalize_pan("ABCD12345F")  # Incorrect pattern

    def test_normalize_pincode(self):
        assert normalize_pincode("110001") == "110001"
        assert normalize_pincode("302001") == "302001"
        assert normalize_pincode(None) is None

        with pytest.raises(ValueError):
            normalize_pincode("011001")  # Cannot start with 0

        with pytest.raises(ValueError):
            normalize_pincode("11001")  # Too short

    def test_normalize_percentage(self):
        assert normalize_percentage(85) == 85.0
        assert normalize_percentage("89.4%") == 89.4
        assert normalize_percentage("92.5") == 92.5
        assert normalize_percentage(None) is None

        with pytest.raises(ValueError):
            normalize_percentage(105)  # > 100

        with pytest.raises(ValueError):
            normalize_percentage(-5)  # < 0


class TestModelsAndMerging:
    def test_personal_details_gender_and_category(self):
        p = PersonalDetails(gender="purush", category="obc")
        assert p.gender == "Male"
        assert p.category == "OBC"

        p2 = PersonalDetails(gender="mahila", category="gen")
        assert p2.gender == "Female"
        assert p2.category == "General"

    def test_lenient_profile_building(self):
        raw_data = {
            "personal": {
                "full_name": "Aryan Sharma",
                "gender": "Male",
                "phone": "9876543210"
            },
            "identity": {
                "aadhaar_number": "invalid-aadhaar-123",  # Intentionally bad
                "pan_number": "ABCDE1234F"
            },
            "academic": {
                "roll_number": "21643912",
                "passing_year": "2021",
                "percentage": "89.4%"
            }
        }
        profile, errors = build_profile_leniently(raw_data)

        # Valid fields preserved
        assert profile.personal.full_name == "Aryan Sharma"
        assert profile.personal.gender == "Male"
        assert profile.personal.phone == "9876543210"
        assert profile.identity.pan_number == "ABCDE1234F"
        assert profile.academic.roll_number == "21643912"
        assert profile.academic.passing_year == 2021
        assert profile.academic.percentage == 89.4

        # Bad field set to None and reported in errors
        assert profile.identity.aadhaar_number is None
        assert "identity.aadhaar_number" in errors

    def test_profile_merging(self):
        base = ApplicantProfile(
            personal=PersonalDetails(full_name="Aryan Sharma", gender="Male"),
            academic=AcademicDetails(roll_number="21643912")
        )
        update = ApplicantProfile(
            personal=PersonalDetails(mother_name="Sunita Sharma", category="OBC"),
            identity=IdentityNumbers(aadhaar_number="123456789012")
        )
        merged = merge_profiles(base, update)

        # Existing values kept
        assert merged.personal.full_name == "Aryan Sharma"
        assert merged.personal.gender == "Male"
        assert merged.academic.roll_number == "21643912"

        # New values merged
        assert merged.personal.mother_name == "Sunita Sharma"
        assert merged.personal.category == "OBC"
        assert merged.identity.aadhaar_number == "123456789012"

    def test_missing_fields_and_completion(self):
        profile = ApplicantProfile()
        missing = profile.missing_fields()
        assert len(missing) > 10
        assert profile.completion_percentage() == 0

        profile.personal.full_name = "Aryan"
        profile.personal.gender = "Male"
        assert profile.completion_percentage() > 0
