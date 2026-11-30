"""
API Integration tests for FormSaathi FastAPI endpoints.
"""

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services import profile_manager

client = TestClient(app)

@pytest.fixture(autouse=True)
def reset_state():
    """Reset the profile before each test."""
    profile_manager.reset_profile()
    yield
    profile_manager.reset_profile()


def test_health_endpoint():
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["app"] == "FormSaathi"
    assert data["ocr_engine"] == "EasyOCR + PyTorch"


def test_get_profile():
    response = client.get("/api/profile")
    assert response.status_code == 200
    data = response.json()
    assert "profile" in data
    assert "missing_fields" in data
    assert data["completion_percentage"] == 0


def test_chat_endpoint():
    payload = {"message": "My name is Aryan Sharma, mother is Sunita Sharma and category is OBC"}
    response = client.post("/api/chat", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert "reply" in data
    profile = data["profile"]
    assert profile["personal"]["full_name"] == "Aryan Sharma"
    assert profile["personal"]["mother_name"] == "Sunita Sharma"
    assert profile["personal"]["category"] == "OBC"
    assert data["completion_percentage"] > 0


def test_update_profile_endpoint():
    payload = {
        "personal": {
            "date_of_birth": "15/08/2004",
            "gender": "Male",
            "phone": "9876543210"
        },
        "identity": {
            "pan_number": "ABCDE1234F"
        }
    }
    response = client.post("/api/profile", json=payload)
    assert response.status_code == 200
    data = response.json()
    profile = data["profile"]
    assert profile["personal"]["date_of_birth"] == "2004-08-15"
    assert profile["personal"]["gender"] == "Male"
    assert profile["personal"]["phone"] == "9876543210"
    assert profile["identity"]["pan_number"] == "ABCDE1234F"


def test_export_pdf_endpoint():
    # Populate some details
    client.post("/api/chat", json={"message": "Name: Aryan Sharma, Mother: Sunita Sharma, Category: OBC, Roll No: 21643912"})
    response = client.get("/api/export-pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")


def test_reset_endpoint():
    client.post("/api/chat", json={"message": "My name is Aryan"})
    assert client.get("/api/profile").json()["completion_percentage"] > 0

    reset_res = client.post("/api/reset")
    assert reset_res.status_code == 200
    assert reset_res.json()["completion_percentage"] == 0
    assert client.get("/api/profile").json()["profile"]["personal"]["full_name"] is None


def test_upload_endpoint():
    import os
    workspace_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    sample_img_path = os.path.join(workspace_root, "class10_marksheet.jpg")
    if os.path.exists(sample_img_path):
        with open(sample_img_path, "rb") as f:
            files = {"file": ("class10_marksheet.jpg", f, "image/jpeg")}
            response = client.post("/api/upload", files=files)
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert data["extracted_lines_count"] > 0
            assert "profile" in data
