"""
Milestone 4.8a Automated Event-Loop Responsiveness & Concurrency Test Suite.

Verifies:
  - Synchronous OCR/form-analysis calls run off the asyncio event loop via run_in_threadpool.
  - Lightweight async endpoints (/api/health, /api/ready) remain responsive while OCR blocks a worker thread.
  - HeavyOperationGuard limits concurrent heavy calls and releases cleanly on worker exceptions.
  - Concurrent uploads remain session-isolated and preserve Hindi/Devanagari text.
  - get_ocr_reader() initializes thread-safely once under concurrent calls.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import io
import sys
import threading
import types

import httpx
from PIL import Image
import pytest

from app import main as main_mod
from app.main import app
from app.models import DetectedFormField, DetectedFormStructure, DocumentOCRResult
from app.services import ocr_service


def _make_valid_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _fake_ocr_result(name: str = "प्रिया वर्मा") -> DocumentOCRResult:
    return DocumentOCRResult(
        filename="doc.png",
        total_pages=1,
        overall_confidence=0.95,
        low_confidence_count=0,
        requires_manual_review=False,
        pages=[],
        combined_lines=[f"Name: {name}"],
        parsed_fields={"personal": {"full_name": name}},
        assistant_message="Extracted successfully",
    )


def _fake_detected_form() -> DetectedFormStructure:
    return DetectedFormStructure(
        form_id="frm_48a",
        filename="form.png",
        page_count=1,
        fields=[DetectedFormField(field_id="f1", label_raw="Full Name", label_clean="Full Name")],
    )


@pytest.mark.anyio
async def test_upload_and_analyze_offload_to_worker_thread_without_blocking_event_loop(monkeypatch):
    loop_tid = threading.get_ident()
    worker_tids = []
    ocr_entered = threading.Event()
    release_ocr = threading.Event()

    def _blocking_ocr(contents: bytes, filename: str) -> DocumentOCRResult:
        worker_tids.append(threading.get_ident())
        ocr_entered.set()
        assert release_ocr.wait(timeout=5.0), "Timed out waiting to release simulated OCR"
        return _fake_ocr_result("प्रिया वर्मा")

    monkeypatch.setattr(main_mod, "process_document_ocr", _blocking_ocr)
    png_bytes = _make_valid_png_bytes()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        upload_task = asyncio.create_task(
            client.post("/api/upload", files={"file": ("doc.png", png_bytes, "image/png")})
        )

        # Wait deterministically until worker thread is inside _blocking_ocr
        for _ in range(100):
            if ocr_entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert ocr_entered.is_set(), "OCR worker did not start"

        # Independent lightweight async requests must complete while OCR is blocked
        r_health = await client.get("/api/health")
        r_ready = await client.get("/api/ready")
        assert r_health.status_code == 200
        assert r_ready.status_code == 200

        release_ocr.set()
        r_upload = await upload_task
        assert r_upload.status_code == 200
        assert r_upload.json()["profile"]["personal"]["full_name"] == "प्रिया वर्मा"

    assert len(worker_tids) == 1
    assert worker_tids[0] != loop_tid


@pytest.mark.anyio
async def test_analyze_form_offloads_to_worker_thread(monkeypatch):
    loop_tid = threading.get_ident()
    analyze_tids = []

    def _fake_analyze(contents: bytes, filename: str) -> DetectedFormStructure:
        analyze_tids.append(threading.get_ident())
        return _fake_detected_form()

    monkeypatch.setattr(main_mod, "analyze_form_document", _fake_analyze)
    png_bytes = _make_valid_png_bytes()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r = await client.post("/api/forms/analyze", files={"file": ("form.png", png_bytes, "image/png")})
        assert r.status_code == 200
        assert r.json()["form"]["form_id"] == "frm_48a"

    assert len(analyze_tids) == 1
    assert analyze_tids[0] != loop_tid


@pytest.mark.anyio
async def test_heavy_operation_guard_saturation_and_exception_release(monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_HEAVY_REQUESTS", "1")
    entered = threading.Event()
    release = threading.Event()

    def _slow_ocr(contents: bytes, filename: str) -> DocumentOCRResult:
        entered.set()
        release.wait(timeout=5.0)
        return _fake_ocr_result("Rahul Sharma")

    monkeypatch.setattr(main_mod, "process_document_ocr", _slow_ocr)
    png_bytes = _make_valid_png_bytes()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        t1 = asyncio.create_task(
            client.post("/api/upload", files={"file": ("a.png", png_bytes, "image/png")})
        )
        for _ in range(100):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()

        # Second concurrent upload exceeds MAX_CONCURRENT_HEAVY_REQUESTS=1 -> 429
        r2 = await client.post("/api/upload", files={"file": ("b.png", png_bytes, "image/png")})
        assert r2.status_code == 429
        assert r2.headers.get("Retry-After") == "5"

        release.set()
        r1 = await t1
        assert r1.status_code == 200

    # Worker exception propagates as 500 and still releases guard cleanly
    def _boom_ocr(contents: bytes, filename: str) -> DocumentOCRResult:
        raise RuntimeError("worker ocr crash")

    monkeypatch.setattr(main_mod, "process_document_ocr", _boom_ocr)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_err = await client.post("/api/upload", files={"file": ("c.png", png_bytes, "image/png")})
        assert r_err.status_code == 500

    # Guard must be released -> subsequent request succeeds
    monkeypatch.setattr(main_mod, "process_document_ocr", lambda c, f: _fake_ocr_result("Amit"))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_ok = await client.post("/api/upload", files={"file": ("d.png", png_bytes, "image/png")})
        assert r_ok.status_code == 200


@pytest.mark.anyio
async def test_concurrent_uploads_preserve_session_isolation(monkeypatch):
    def _per_file_ocr(contents: bytes, filename: str) -> DocumentOCRResult:
        name = "Priya Verma" if "priya" in filename else "Rahul Sharma"
        return _fake_ocr_result(name)

    monkeypatch.setattr(main_mod, "process_document_ocr", _per_file_ocr)
    png_bytes = _make_valid_png_bytes()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_a, r_b = await asyncio.gather(
            client.post("/api/upload", files={"file": ("priya.png", png_bytes, "image/png")}),
            client.post("/api/upload", files={"file": ("rahul.png", png_bytes, "image/png")}),
        )
        assert r_a.status_code == 200 and r_b.status_code == 200
        assert r_a.json()["session_id"] != r_b.json()["session_id"]
        assert r_a.json()["profile"]["personal"]["full_name"] == "Priya Verma"
        assert r_b.json()["profile"]["personal"]["full_name"] == "Rahul Sharma"


def test_get_ocr_reader_double_checked_locking_initializes_once(monkeypatch):
    init_calls = []

    class _FakeReader:
        def __init__(self, *args, **kwargs):
            init_calls.append(1)

    monkeypatch.setattr(ocr_service, "_reader", None)
    monkeypatch.setitem(sys.modules, "easyocr", types.SimpleNamespace(Reader=_FakeReader))

    with ThreadPoolExecutor(max_workers=8) as pool:
        readers = list(pool.map(lambda _: ocr_service.get_ocr_reader(), range(8)))

    assert len(init_calls) == 1
    assert len({id(r) for r in readers}) == 1
