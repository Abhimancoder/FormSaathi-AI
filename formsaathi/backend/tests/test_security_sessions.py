"""
Comprehensive Security and Session Isolation Tests for FormSaathi.
Verifies multi-user session isolation, PDF isolation, upload size ceilings,
magic byte validation, malformed file rejections, and safe expiration.
"""

import io
import time
from PIL import Image
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import session_store
from app.services.upload_security import MAX_FILE_SIZE

client = TestClient(app)

SESSION_A = "session_user_alpha_1234567890_abcdef"
SESSION_B = "session_user_beta_9876543210_zyxwvu"


@pytest.fixture(autouse=True)
def clean_sessions():
    """Ensure clean session state before and after each test."""
    session_store._sessions.clear()
    yield
    session_store._sessions.clear()


class TestSessionIsolation:
    def test_two_independent_sessions_profile_isolation(self):
        """Verify User A and User B maintain completely isolated applicant profiles."""
        client_a = TestClient(app)
        client_b = TestClient(app)

        # User A enters their details
        res_a = client_a.post(
            "/api/chat",
            json={"message": "My name is Alice Wonderland and category is General"}
        )
        assert res_a.status_code == 200
        data_a = res_a.json()
        assert data_a["profile"]["personal"]["full_name"] == "Alice Wonderland"
        assert data_a["profile"]["personal"]["category"] == "General"
        sid_a = data_a["session_id"]
        assert sid_a is not None

        # User B queries their profile without providing any data
        res_b_init = client_b.get("/api/profile")
        assert res_b_init.status_code == 200
        data_b_init = res_b_init.json()
        sid_b = data_b_init["session_id"]
        assert sid_b != sid_a

        # User B must NOT see User A's data!
        assert data_b_init["profile"]["personal"]["full_name"] is None
        assert data_b_init["profile"]["personal"]["category"] is None
        assert data_b_init["completion_percentage"] == 0

        # User B enters their own details
        res_b = client_b.post(
            "/api/chat",
            json={"message": "My name is Bob Builder and category is OBC"}
        )
        assert res_b.status_code == 200
        data_b = res_b.json()
        assert data_b["profile"]["personal"]["full_name"] == "Bob Builder"
        assert data_b["profile"]["personal"]["category"] == "OBC"

        # Re-verify User A's profile has NOT been overwritten by User B
        res_a_check = client_a.get("/api/profile")
        assert res_a_check.status_code == 200
        assert res_a_check.json()["profile"]["personal"]["full_name"] == "Alice Wonderland"
        assert res_a_check.json()["profile"]["personal"]["category"] == "General"

        # Also verify explicit X-Session-ID header on a third neutral client
        client_neutral = TestClient(app)
        res_neutral_a = client_neutral.get("/api/profile", headers={"X-Session-ID": sid_a})
        assert res_neutral_a.json()["profile"]["personal"]["full_name"] == "Alice Wonderland"

        res_neutral_b = client_neutral.get("/api/profile", headers={"X-Session-ID": sid_b})
        assert res_neutral_b.json()["profile"]["personal"]["full_name"] == "Bob Builder"

    def test_session_pdf_export_isolation(self):
        """Verify User A cannot download a PDF containing User B's personal data."""
        client_a = TestClient(app)
        client_b = TestClient(app)

        client_a.post(
            "/api/chat",
            json={"message": "My name is Alice Wonderland and category is General"}
        )
        client_b.post(
            "/api/chat",
            json={"message": "My name is Bob Builder and category is OBC"}
        )

        pdf_a = client_a.get("/api/export-pdf")
        assert pdf_a.status_code == 200
        assert pdf_a.headers["content-type"] == "application/pdf"
        assert b"Alice" in pdf_a.content
        assert b"Bob" not in pdf_a.content

        pdf_b = client_b.get("/api/export-pdf")
        assert pdf_b.status_code == 200
        assert b"Bob" in pdf_b.content
        assert b"Alice" not in pdf_b.content

    def test_session_reset_isolation(self):
        """Verify resetting Session A leaves Session B completely unaffected."""
        client_a = TestClient(app)
        client_b = TestClient(app)

        client_a.post("/api/chat", json={"message": "My name is Alice Wonderland"})
        client_b.post("/api/chat", json={"message": "My name is Bob Builder"})

        # Reset Session A
        reset_res = client_a.post("/api/reset")
        assert reset_res.status_code == 200
        assert reset_res.json()["completion_percentage"] == 0

        # Session A is reset
        prof_a = client_a.get("/api/profile").json()
        assert prof_a["profile"]["personal"]["full_name"] is None

        # Session B is still intact!
        prof_b = client_b.get("/api/profile").json()
        assert prof_b["profile"]["personal"]["full_name"] == "Bob Builder"

    def test_invalid_session_id_handling(self):
        """Verify arbitrary or malformed session IDs are safely rejected and re-generated."""
        malicious_ids = [
            "../../../etc/passwd",
            "<script>alert(1)</script>",
            "short",
            "has spaces in session id",
            "special!@#$%^&*()_+="
        ]
        for bad_id in malicious_ids:
            res = client.get("/api/profile", headers={"X-Session-ID": bad_id})
            assert res.status_code == 200
            new_sid = res.json()["session_id"]
            # Must generate a clean, safe session ID
            assert new_sid != bad_id
            assert session_store.is_valid_session_id(new_sid)

    def test_session_expiration(self):
        """Verify sessions expire and are purged after their TTL."""
        # Create session with 0.1 second TTL
        custom_store = session_store
        session = custom_store.create_session()
        sid = session.session_id

        # Verify active
        assert custom_store.get_session(sid) is not None

        # Simulate expiration by rolling back last_accessed_at
        session.last_accessed_at = time.time() - 8000
        assert session.is_expired(ttl=7200)

        # get_session should evict it and return None
        assert custom_store.get_session(sid) is None


class TestSecureUpload:
    def _create_test_image(self, fmt="JPEG", size=(100, 100), color="white") -> bytes:
        img = Image.new("RGB", size, color=color)
        buf = io.BytesIO()
        img.save(buf, format=fmt)
        return buf.getvalue()

    def test_valid_jpeg_upload(self):
        """Verify authentic JPEG uploads pass validation."""
        jpeg_bytes = self._create_test_image("JPEG")
        files = {"file": ("test_doc.jpg", io.BytesIO(jpeg_bytes), "image/jpeg")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 200
        assert res.json()["success"] is True

    def test_valid_png_upload(self):
        """Verify authentic PNG uploads pass validation."""
        png_bytes = self._create_test_image("PNG")
        files = {"file": ("test_doc.png", io.BytesIO(png_bytes), "image/png")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 200
        assert res.json()["success"] is True

    def test_fake_extension_rejection(self):
        """Reject non-image text content disguised as a .jpg file."""
        fake_content = b"This is a malicious script or text masquerading as a JPEG image."
        files = {"file": ("document.jpg", io.BytesIO(fake_content), "image/jpeg")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 400
        assert "signature mismatch" in res.json()["detail"].lower()

    def test_pdf_upload_helpful_rejection(self):
        """Verify PDF uploads are explicitly rejected with guidance."""
        fake_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
        files = {"file": ("marksheet.pdf", io.BytesIO(fake_pdf), "application/pdf")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 400
        assert "pdf format is not supported yet" in res.json()["detail"].lower()

    def test_oversized_upload_rejection(self):
        """Verify uploads exceeding 10 MB are rejected with HTTP 413."""
        # 10.5 MB payload
        oversized = b"\xff\xd8\xff\xe0" + b"\x00" * (10 * 1024 * 1024 + 500 * 1024)
        files = {"file": ("huge_photo.jpg", io.BytesIO(oversized), "image/jpeg")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 413
        assert "exceeds the maximum allowed limit of 10 mb" in res.json()["detail"].lower()

    def test_malformed_image_rejection(self):
        """Verify corrupt images with valid magic headers fail Pillow structural verification."""
        # JPEG header followed by junk
        corrupted = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00" + b"CorruptedJunkBytes12345"
        files = {"file": ("broken.jpg", io.BytesIO(corrupted), "image/jpeg")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 400
        assert "corrupted" in res.json()["detail"].lower() or "verification failed" in res.json()["detail"].lower()

    def test_empty_file_rejection(self):
        """Verify empty files are rejected."""
        files = {"file": ("empty.jpg", io.BytesIO(b""), "image/jpeg")}
        res = client.post("/api/upload", files=files, headers={"X-Session-ID": SESSION_A})
        assert res.status_code == 400
        assert "empty" in res.json()["detail"].lower()
