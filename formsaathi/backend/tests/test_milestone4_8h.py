"""
Milestone 4.8h Automated Tests:
  - Change 1: Staging CSP & HSTS environment classification (dev, staging, prod, edge cases).
  - Change 2: .gitignore staging-secret protection.
  - Change 3: FastAPI lifespan Redis cleanup & unique OpenAPI operation IDs.
  - Change 4: Cloud OCR guardrail (OCR_ENABLED=false -> 503, zero EasyOCR initialization).
"""

import io
from pathlib import Path
import warnings

from fastapi.testclient import TestClient
from PIL import Image

from app import main as app_main
from app.main import app
from app.services import ocr_service
from app.services.ocr_service import OCRDisabledError, get_ocr_reader, is_ocr_enabled, process_document_ocr
from app.services.security import STRICT_PRODUCTION_CSP, get_security_headers, get_security_settings


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 32), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Change 1: Staging CSP & HSTS Tests
# ---------------------------------------------------------------------------

def test_security_settings_and_headers_across_environments(monkeypatch):
    # Development
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("SECURE_COOKIES", raising=False)
    dev_cfg = get_security_settings()
    dev_hdr = get_security_headers(dev_cfg)
    assert dev_cfg.secure_cookies is False
    assert dev_cfg.hsts_enabled is False
    assert dev_hdr["Content-Security-Policy"] == "frame-ancestors 'none'"
    assert "Strict-Transport-Security" not in dev_hdr

    # Staging (default HTTPS/secure cookies -> strict CSP; HSTS only on verified HTTPS requests)
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.delenv("SECURE_COOKIES", raising=False)
    stg_cfg = get_security_settings()
    stg_hdr = get_security_headers(stg_cfg)
    assert stg_cfg.secure_cookies is True
    assert stg_cfg.hsts_enabled is True
    assert stg_cfg.docs_enabled is False
    assert stg_cfg.demo_routes_enabled is False
    assert stg_hdr["Content-Security-Policy"] == STRICT_PRODUCTION_CSP
    assert "Strict-Transport-Security" not in stg_hdr

    # Staging with SECURE_COOKIES=false (local HTTP test) -> strict CSP, no HSTS
    monkeypatch.setenv("SECURE_COOKIES", "false")
    stg_http_cfg = get_security_settings()
    stg_http_hdr = get_security_headers(stg_http_cfg)
    assert stg_http_cfg.secure_cookies is False
    assert stg_http_cfg.hsts_enabled is False
    assert stg_http_hdr["Content-Security-Policy"] == STRICT_PRODUCTION_CSP
    assert "Strict-Transport-Security" not in stg_http_hdr

    # Production -> always strict CSP + Secure cookies + HSTS even if SECURE_COOKIES=false
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("SECURE_COOKIES", "false")
    prod_cfg = get_security_settings()
    prod_hdr = get_security_headers(prod_cfg)
    assert prod_cfg.secure_cookies is True
    assert prod_cfg.hsts_enabled is True
    assert prod_hdr["Content-Security-Policy"] == STRICT_PRODUCTION_CSP
    assert "Strict-Transport-Security" in prod_hdr

    # Unknown environment edge case -> fail-safe docs disabled, non-strict CSP
    monkeypatch.setenv("ENV", "qa-custom")
    monkeypatch.delenv("SECURE_COOKIES", raising=False)
    unk_cfg = get_security_settings()
    assert unk_cfg.docs_enabled is False
    assert unk_cfg.demo_routes_enabled is False
    assert get_security_headers(unk_cfg)["Content-Security-Policy"] == "frame-ancestors 'none'"


# ---------------------------------------------------------------------------
# Change 2: .gitignore Protection
# ---------------------------------------------------------------------------

def test_gitignore_protects_staging_env_files():
    repo_root = Path(__file__).resolve().parents[3]
    gitignore_text = (repo_root / ".gitignore").read_text(encoding="utf-8")
    lines = {line.strip() for line in gitignore_text.splitlines() if line.strip()}
    assert ".env" in lines
    assert ".env.local" in lines
    assert ".env.staging" in lines
    assert ".env.*.local" in lines


# ---------------------------------------------------------------------------
# Change 3: Lifespan Cleanup & Unique OpenAPI Operation IDs
# ---------------------------------------------------------------------------

def test_lifespan_closes_redis_on_shutdown(monkeypatch):
    called = {"count": 0}
    monkeypatch.setattr(app_main, "close_redis_client", lambda: called.__setitem__("count", called["count"] + 1))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert called["count"] == 1


def test_openapi_operation_ids_are_unique_without_warnings():
    app.openapi_schema = None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        schema = app.openapi()
    dup_warnings = [w for w in caught if "Duplicate Operation ID" in str(w.message)]
    assert dup_warnings == []

    op_ids = []
    for path_item in schema.get("paths", {}).values():
        for method_item in path_item.values():
            if isinstance(method_item, dict) and "operationId" in method_item:
                op_ids.append(method_item["operationId"])
    assert len(op_ids) == len(set(op_ids))


# ---------------------------------------------------------------------------
# Change 4: Cloud OCR Guardrail
# ---------------------------------------------------------------------------

def test_ocr_guardrail_enabled_and_disabled_states(monkeypatch):
    monkeypatch.delenv("OCR_ENABLED", raising=False)
    assert is_ocr_enabled() is True

    for val in ("false", "0", "no", "off", "FALSE"):
        monkeypatch.setenv("OCR_ENABLED", val)
        assert is_ocr_enabled() is False

    monkeypatch.setenv("OCR_ENABLED", "true")
    assert is_ocr_enabled() is True


def test_ocr_disabled_prevents_easyocr_init_and_returns_503(monkeypatch):
    monkeypatch.setenv("OCR_ENABLED", "false")
    monkeypatch.setattr(ocr_service, "_reader", None)

    def _forbid_reader():
        raise AssertionError("EasyOCR reader must never initialize when OCR_ENABLED=false")

    # Service layer fails closed before touching EasyOCR
    try:
        get_ocr_reader()
        assert False, "Expected OCRDisabledError"
    except OCRDisabledError:
        pass

    try:
        process_document_ocr(_make_png_bytes(), "sample.png")
        assert False, "Expected OCRDisabledError"
    except OCRDisabledError:
        pass

    assert ocr_service._reader is None

    # API endpoints return structured 503 without fabricating OCR output
    client = TestClient(app)
    r_up = client.post(
        "/api/upload",
        files={"file": ("doc.png", _make_png_bytes(), "image/png")},
    )
    assert r_up.status_code == 503
    assert "OCR_ENABLED=false" in r_up.json()["detail"]

    r_an = client.post(
        "/api/forms/analyze",
        files={"file": ("form.png", _make_png_bytes(), "image/png")},
    )
    assert r_an.status_code == 503
    assert "OCR_ENABLED=false" in r_an.json()["detail"]
    assert ocr_service._reader is None
