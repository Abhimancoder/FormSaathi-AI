"""
Milestone 4.7c Automated Security, Privacy & Reliability Test Suite.

Covers:
  - External AI opt-in consent defaults (False) and header/body enforcement across /api/chat and /api/rag-query.
  - Centralized PII redaction (Aadhaar, phone, email, PAN) and fail-closed boundary before Groq.
  - Groq timeout configuration (GROQ_TIMEOUT_SECONDS), bounded retries, and safe failure fallback/logging.
  - Unified UIDAI Aadhaar masking in legacy /api/export-pdf (pdf_service.py) and Phase 4 PDFs.
"""

import logging
import sys
import types

from fastapi.testclient import TestClient
import pypdfium2 as pdfium
import pytest

from app.main import app
from app.models import ApplicantProfile
from app.services import ai_privacy, llm_service, rag_service
from app.services.pdf_service import generate_application_pdf
from app.services.profile_service import session_store


class _FakeGroqRecorder:
    """Mock Groq client recording init kwargs and chat.completions.create payloads."""

    def __init__(self, response_text: str = '{"personal": {"full_name": "Priya Verma"}}', raise_exc: Exception = None):
        self.init_calls = []
        self.create_calls = []
        self._response_text = response_text
        self._raise_exc = raise_exc

    def install(self, monkeypatch):
        recorder = self

        class _Completions:
            def create(self, **kwargs):
                recorder.create_calls.append(kwargs)
                if recorder._raise_exc is not None:
                    raise recorder._raise_exc
                msg = types.SimpleNamespace(content=recorder._response_text)
                return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

        class _Chat:
            def __init__(self):
                self.completions = _Completions()

        class _Groq:
            def __init__(self, **kwargs):
                recorder.init_calls.append(kwargs)
                self.chat = _Chat()

        fake_mod = types.SimpleNamespace(Groq=_Groq)
        monkeypatch.setitem(sys.modules, "groq", fake_mod)
        return recorder


# ---------------------------------------------------------------------------
# 1. External AI Consent Tests
# ---------------------------------------------------------------------------

def test_chat_and_rag_consent_default_to_false_and_block_groq(monkeypatch):
    rec = _FakeGroqRecorder().install(monkeypatch)
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "gsk_test_key_123456")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_123456")

    client = TestClient(app)

    # Missing consent_external_ai in /api/chat -> defaults to False -> Groq never called
    r1 = client.post("/api/chat", json={"message": "My name is Rahul Sharma"})
    assert r1.status_code == 200
    assert r1.json()["profile"]["personal"]["full_name"] == "Rahul Sharma"
    assert len(rec.create_calls) == 0

    # Explicit false cannot be overridden by X-Consent-External-AI: true header
    r2 = client.post(
        "/api/chat",
        json={"message": "My name is Priya Verma", "consent_external_ai": False},
        headers={"X-Consent-External-AI": "true"},
    )
    assert r2.status_code == 200
    assert len(rec.create_calls) == 0

    # Missing consent_external_ai in /api/rag-query -> defaults to False -> Groq never called
    r3 = client.post("/api/rag-query", json={"query": "What is EWS income limit?"})
    assert r3.status_code == 200
    assert len(rec.create_calls) == 0

    # Direct service calls default allow_cloud_ai=False
    llm_service.extract_entities_from_message("My name is Amit Kumar")
    rag_service.answer_rag_query("What is EWS income limit?")
    assert len(rec.create_calls) == 0


def test_malformed_or_false_consent_header_denies_groq(monkeypatch):
    rec = _FakeGroqRecorder().install(monkeypatch)
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "gsk_test_key_123456")
    client = TestClient(app)

    for bad_hdr in ("false", "maybe", "", "1"):
        r = client.post(
            "/api/chat",
            json={"message": "My name is Rahul Sharma", "consent_external_ai": True},
            headers={"X-Consent-External-AI": bad_hdr},
        )
        assert r.status_code == 200
    assert len(rec.create_calls) == 0


# ---------------------------------------------------------------------------
# 2. Privacy Redaction & Fail-Closed Tests
# ---------------------------------------------------------------------------

def test_pii_redaction_patterns_and_non_pii_preservation():
    raw = (
        "Name Priya Verma, Aadhaar 987654321098, spaced 1234 5678 9012, "
        "hyphen 4321-8765-2109, ocr 1111  2222 - 3333, "
        "phone +91 98765-43210 and 9123456789, email priya.verma@example.com, "
        "PAN ABCDE1234F, DOB 15-08-2004, Year 2024, AppID 12345678, Fee Rs 50000."
    )
    sanitized = ai_privacy.redact_pii_for_external_ai(raw)

    for secret in ("987654321098", "1234 5678 9012", "4321-8765-2109", "1111  2222 - 3333", "98765-43210", "9123456789", "priya.verma@example.com", "ABCDE1234F"):
        assert secret not in sanitized

    assert "XXXX-XXXX-1098" in sanitized
    assert "XXXX-XXXX-9012" in sanitized
    assert "XXXXXX3210" in sanitized
    assert "XXXXXX6789" in sanitized
    assert "p***@example.com" in sanitized
    assert "XXXXX1234X" in sanitized

    # Ordinary dates, years, short app IDs, and amounts preserved
    assert "15-08-2004" in sanitized
    assert "Year 2024" in sanitized
    assert "AppID 12345678" in sanitized
    assert "Rs 50000" in sanitized


def test_opt_in_chat_and_rag_redact_pii_before_groq_payload(monkeypatch):
    rec = _FakeGroqRecorder(response_text='{"personal": {"full_name": "Priya Verma"}}').install(monkeypatch)
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "gsk_test_key_123456")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_123456")
    client = TestClient(app)

    r = client.post(
        "/api/chat",
        json={
            "message": "My Aadhaar is 9876 5432 1098, phone 9876543210, email priya@example.com, what is EWS limit?",
            "consent_external_ai": True,
        },
        headers={"X-Consent-External-AI": "true"},
    )
    assert r.status_code == 200
    assert len(rec.create_calls) >= 1
    for call in rec.create_calls:
        payload_str = str(call["messages"])
        assert "9876 5432 1098" not in payload_str
        assert "9876543210" not in payload_str
        assert "priya@example.com" not in payload_str


def test_redaction_failure_fails_closed_without_calling_groq(monkeypatch):
    rec = _FakeGroqRecorder().install(monkeypatch)
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "gsk_test_key_123456")

    def _fail_redact(_text: str) -> str:
        raise ai_privacy.PrivacyRedactionError("forced redaction failure")

    monkeypatch.setattr(llm_service, "redact_pii_for_external_ai", _fail_redact)
    out = llm_service.extract_entities_from_message("My name is Rahul Sharma", allow_cloud_ai=True)
    assert out["personal"]["full_name"] == "Rahul Sharma"
    assert len(rec.create_calls) == 0


# ---------------------------------------------------------------------------
# 3. Groq Timeout & Safe Failure Handling Tests
# ---------------------------------------------------------------------------

def test_groq_timeout_configuration_and_bounds(monkeypatch):
    monkeypatch.delenv("GROQ_TIMEOUT_SECONDS", raising=False)
    assert ai_privacy.get_groq_timeout_seconds() == 20.0

    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "12.5")
    assert ai_privacy.get_groq_timeout_seconds() == 12.5

    for bad in ("abc", "", "0", "-5", "9999"):
        monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", bad)
        assert ai_privacy.get_groq_timeout_seconds() == 20.0

    rec = _FakeGroqRecorder().install(monkeypatch)
    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "15")
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "gsk_test_key_123456")
    llm_service.extract_entities_from_message("My name is Priya Verma", allow_cloud_ai=True)
    assert len(rec.init_calls) == 1
    assert rec.init_calls[0]["timeout"] == 15.0
    assert rec.init_calls[0]["max_retries"] == 1


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("read timeout with secret 987654321098"),
        ConnectionError("connect failed gsk_secret_key"),
        PermissionError("401 auth failed"),
        RuntimeError("429 rate limit exceeded"),
    ],
)
def test_groq_provider_failures_fall_back_safely_without_leaking_logs(monkeypatch, caplog, exc):
    _FakeGroqRecorder(raise_exc=exc).install(monkeypatch)
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "gsk_test_key_123456")

    with caplog.at_level(logging.WARNING):
        res = llm_service.extract_entities_from_message(
            "My name is Rahul Sharma and Aadhaar 987654321098", allow_cloud_ai=True
        )

    assert res["personal"]["full_name"] == "Rahul Sharma"
    assert "987654321098" not in caplog.text
    assert "gsk_secret_key" not in caplog.text
    assert "provider=groq" in caplog.text


# ---------------------------------------------------------------------------
# 4. Unified Legacy & Phase 4 PDF Aadhaar Masking Tests
# ---------------------------------------------------------------------------

def test_legacy_pdf_export_uses_shared_aadhaar_masking():
    profile = ApplicantProfile(
        personal={"full_name": "Priya Verma", "date_of_birth": "15-08-2004"},
        identity={"aadhaar_number": "987654321098"},
    )
    pdf_bytes = generate_application_pdf(profile)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"987654321098" not in pdf_bytes

    doc = pdfium.PdfDocument(pdf_bytes)
    extracted = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    assert "987654321098" not in extracted
    assert "XXXX-XXXX-1098" in extracted
    assert "Priya Verma" in extracted


def test_legacy_export_pdf_endpoint_masks_aadhaar():
    client = TestClient(app)
    r_prof = client.get("/api/profile")
    sid = r_prof.json()["session_id"]
    sess = session_store.get_session(sid)
    sess.profile.personal.full_name = "Rahul Sharma"
    sess.profile.identity.aadhaar_number = "123456789012"

    r_pdf = client.get("/api/export-pdf", headers={"X-Session-ID": sid})
    assert r_pdf.status_code == 200
    assert b"123456789012" not in r_pdf.content
    doc = pdfium.PdfDocument(r_pdf.content)
    extracted = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    assert "123456789012" not in extracted
    assert "XXXX-XXXX-9012" in extracted
    assert "Rahul Sharma" in extracted


def test_frontend_consent_checkbox_defaults_to_unchecked():
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="consent-external-ai"' in resp.text
    assert 'id="consent-external-ai" checked' not in resp.text
    assert "Disabled (100% Local)" in resp.text
