# FormSaathi AI (फ़ॉर्म साथी) 🇮🇳
### Intelligent Multilingual Document Understanding & Guided Form-Filling Assistant

[![Python 3.12](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-1.0.0-009688.svg)](https://fastapi.tiangolo.com/)
[![EasyOCR](https://img.shields.io/badge/EasyOCR-PyTorch-red.svg)](https://github.com/JaidedAI/EasyOCR)
[![OpenCV](https://img.shields.io/badge/OpenCV-Computer%20Vision-5C3EE8.svg)](https://opencv.org/)
[![OWASP Hardened](https://img.shields.io/badge/Security-OWASP%20Hardened-green.svg)](https://owasp.org/)
[![Tests: 326 Passed](https://img.shields.io/badge/Tests-326%20Passed%20(100%25)-brightgreen.svg)](https://pytest.org/)

FormSaathi AI is an intelligent, privacy-preserving document understanding and guided application assistant engineered for Indian public services, educational portals, and recruitment examinations (e.g. CBSE, UPSC, NSP scholarships, state recruitment).

---

## 🌟 Key Features

1. **Computer Vision & OCR Pipeline (OpenCV + EasyOCR):**
   - Grayscale conversion, CLAHE contrast enhancement for low-light camera photos.
   - Contour-based deskewing (`cv2.minAreaRect`) and Gaussian denoising.
   - Deep learning multilingual character recognition in English and Hindi.
   - Bounding box provenance tracking and low-confidence flagging.

2. **Grounded RAG Knowledge Base (TF-IDF + Cosine Similarity):**
   - Grounded in official statutory circulars from CBSE, DoPT, NSP, and UPSC.
   - Calibrated cosine similarity threshold (`0.20`) with strict keyword boost gating.
   - Authoritative domain-gap defense for trick cross-jurisdiction questions.
   - Honest refusal (`is_grounded=False`) preventing hallucination.

3. **Multilingual Prompt Injection & Jailbreak Defense:**
   - Pre-execution zero-latency regular expression guardrails.
   - Blocks adversarial prompt injection and DAN modes across English, Devanagari Hindi, and Hinglish.

4. **Session Isolation & Enterprise Security (OWASP Top 10):**
   - Isolated in-memory `SessionStore` with thread locks.
   - Cryptographically secure 256-bit entropy session tokens (`secrets.token_urlsafe(32)`).
   - HttpOnly, SameSite=Lax cookies with automatic periodic session cleanup sweeps.
   - Strict DOM XSS escaping (`escapeHTML`) and URL protocol sanitization.

5. **Citizen Privacy & Compliance (UIDAI & DPDP Act 2023):**
   - UIDAI-compliant Aadhaar masking (`XXXX-XXXX-1234`) on all public JSON APIs.
   - Interactive Cloud AI Privacy Consent toggle switch with offline local NLP fallback.

6. **Smart Field Mapping & PDF Dossier:**
   - Intelligent normalization comparing phone numbers and Aadhaar digits without false conflicts.
   - Verified field locking protecting validated data from accidental overwrites.
   - High-resolution application PDF generation via ReportLab.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    Client["Client Browser (Web UI)"] --> API["FastAPI Backend (app.main)"]
    API --> Security["Security & Session Middleware (CSPRNG Tokens + HttpOnly Cookies)"]
    
    Security --> CV["OpenCV Preprocessing (CLAHE, Deskew, Denoise)"]
    CV --> OCR["EasyOCR Engine (Word Confidence & Bounding Boxes)"]
    OCR --> Profile["Pydantic v2 Canonical Profile Models"]
    
    API --> RAG["Hybrid TF-IDF RAG Engine"]
    RAG --> KB["Official Knowledge Base (CBSE, DoPT, NSP, UPSC)"]
    
    API --> AI["Saathi Conversational Engine (Groq LLaMA-3 / Offline Regex)"]
    Profile --> PDF["ReportLab PDF Dossier Generator"]
```

---

## 🚀 Quick Start & Local Setup

### 1. Prerequisites
- Python 3.12+
- Git

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/<YOUR_USERNAME>/FormSaathi-AI.git
cd FormSaathi-AI

# Create virtual environment
python -m venv .venv
# On Windows:
.venv\Scripts\activate
# On Linux/macOS:
source .venv/bin/activate

# Install dependencies
pip install -r formsaathi/backend/requirements.txt
```

### 3. Run the Development Server
```bash
uvicorn app.main:app --app-dir formsaathi/backend --host 0.0.0.0 --port 8000 --reload
```
Open your browser at **http://localhost:8000** or visit **http://localhost:8000/docs** for OpenAPI Swagger specs.

---

## 🧪 Running Automated Tests

FormSaathi AI includes an automated test suite with **326 passing tests**:

```bash
# Set PYTHONPATH and execute pytest
pytest formsaathi/backend/tests/ -v
```

---

## 🌐 Cloud Deployment Options

### Deploy to Render (Web Service)
1. Fork or push this repository to GitHub.
2. Sign in to [Render](https://render.com/) and create a **New Web Service**.
3. Select your repository.
4. Set Build Command: `pip install -r formsaathi/backend/requirements.txt`
5. Set Start Command: `uvicorn app.main:app --app-dir formsaathi/backend --host 0.0.0.0 --port $PORT`
6. Click **Deploy**.

### Deploy with Docker
```bash
docker build -t formsaathi-ai .
docker run -p 8000:8000 formsaathi-ai
```

---

## 📄 License & Academic Attribution
Developed as an individual B.Tech 2nd-Year Computer Science and Engineering (Data Science & Artificial Intelligence) training project.
All rights reserved © 2026.
