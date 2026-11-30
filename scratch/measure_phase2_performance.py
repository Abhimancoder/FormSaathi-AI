import io
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "formsaathi", "backend"))

import cv2
import numpy as np
import pypdfium2 as pdfium
from reportlab.pdfgen import canvas

from app.services.image_preprocessing import preprocess_image
from app.services.pdf_processing import render_pdf_to_page_images
from app.services.ocr_service import process_document_ocr, get_ocr_reader

def benchmark():
    # 1. Warm up EasyOCR
    reader = get_ocr_reader()

    # 2. Benchmark OpenCV Preprocessing on a synthetic tilted image
    img = np.ones((600, 800, 3), dtype=np.uint8) * 240
    cv2.putText(img, "Central Board of Secondary Education", (50, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (10, 10, 10), 2)
    cv2.putText(img, "Candidate Name: Aryan Sharma", (50, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (10, 10, 10), 2)
    cv2.putText(img, "Roll No: 21643912, Year: 2021", (50, 400), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (10, 10, 10), 2)

    M = cv2.getRotationMatrix2D((400, 300), 3.5, 1.0)
    rotated = cv2.warpAffine(img, M, (800, 600), borderValue=(255, 255, 255))
    _, raw_bytes = cv2.imencode(".png", rotated)
    raw_img_bytes = raw_bytes.tobytes()

    prep_times = []
    for _ in range(5):
        t0 = time.perf_counter()
        prep_res = preprocess_image(raw_img_bytes)
        prep_times.append(time.perf_counter() - t0)
    avg_prep_ms = (sum(prep_times) / len(prep_times)) * 1000

    # 3. Benchmark PDF page rendering time (3-page PDF)
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for p in range(3):
        c.drawString(100, 700, f"Page {p+1}: FormSaathi Test Document")
        c.drawString(100, 650, f"Candidate Name: Aryan Sharma, Page {p+1}")
        c.showPage()
    c.save()
    pdf_bytes = buf.getvalue()

    pdf_render_times = []
    for _ in range(5):
        t0 = time.perf_counter()
        pages = render_pdf_to_page_images(pdf_bytes)
        pdf_render_times.append(time.perf_counter() - t0)
    avg_pdf_render_ms = (sum(pdf_render_times) / len(pdf_render_times)) * 1000
    per_page_render_ms = avg_pdf_render_ms / 3

    # 4. Benchmark Single-Image OCR time (with OpenCV preprocessing)
    t0 = time.perf_counter()
    img_ocr_res = process_document_ocr(raw_img_bytes, filename="marksheet.png")
    img_ocr_sec = time.perf_counter() - t0

    # 5. Benchmark 2-page PDF OCR time
    buf2 = io.BytesIO()
    c2 = canvas.Canvas(buf2)
    c2.drawString(100, 700, "Candidate Name: Aryan Sharma, Roll No: 21643912")
    c2.showPage()
    c2.drawString(100, 700, "Category: OBC, Passing Year: 2021")
    c2.showPage()
    c2.save()
    pdf2_bytes = buf2.getvalue()

    t0 = time.perf_counter()
    pdf_ocr_res = process_document_ocr(pdf2_bytes, filename="dossier.pdf")
    pdf_ocr_sec = time.perf_counter() - t0

    print("=== BENCHMARK RESULTS ===")
    print(f"OpenCV Preprocessing Average Time: {avg_prep_ms:.2f} ms")
    print(f"Detected Skew Angle: {prep_res.skew_angle_deg} degrees")
    print(f"Steps Applied: {prep_res.steps_applied}")
    print(f"PDF Rendering Time (3 pages total): {avg_pdf_render_ms:.2f} ms ({per_page_render_ms:.2f} ms/page)")
    print(f"Single Image Full OCR Pipeline Time: {img_ocr_sec:.2f} s (Confidence: {img_ocr_res.overall_confidence*100:.1f}%)")
    print(f"2-Page PDF Full OCR Pipeline Time: {pdf_ocr_sec:.2f} s (Confidence: {pdf_ocr_res.overall_confidence*100:.1f}%)")
    print("=========================")

if __name__ == "__main__":
    benchmark()
