# FormSaathi AI — Beginner Setup & Demonstration Guide
**Project:** FormSaathi AI (B.Tech 2nd-Year CSE AI & Data Science Project)

---

## 1. Quick Start in 3 Steps

### Step 1: Activate Virtual Environment
Open PowerShell in the project directory:
```powershell
.\.venv-local\Scripts\Activate.ps1
```

### Step 2: Start the FormSaathi Server
```powershell
.\.venv-local\Scripts\python.exe -m uvicorn app.main:app --app-dir formsaathi/backend --host 0.0.0.0 --port 8000
```
Your server will start at: `http://localhost:8000`

### Step 3: Open in Browser
Visit `http://localhost:8000` in Google Chrome or Edge.

---

## 2. Interactive Features to Demonstrate

### 1. Document OCR & Form Section Understanding (Left Panel)
1. Click **"📑 Scan Workspace Class 10 Marksheet"** or drag and drop any `.jpg`, `.png`, or `.pdf` document (up to 20 pages).
2. Watch the OpenCV image preprocessing deskew and enhance the image.
3. Observe the **"📑 Detected Form Sections"** card appear, classifying:
   - *Educational Qualifications / शैक्षणिक योग्यता [95%]*
   - *Personal Details / व्यक्तिगत विवरण [90%]*
4. Check the extracted confidence score.

### 2. Grounded Official Guidelines RAG (Center Panel)
Click any quick-chip or type a question in English, Hindi, or Hinglish:
- *"EWS certificate validity rules kya hai?"*
- *"OBC Non-Creamy Layer income ceiling kitna hai?"*
- *"CBSE Class 10 marksheet proof for DOB?"*
- *"NSP scholarship bank account requirements"*

Observe:
- The bot replies with an **authentic, grounded answer**.
- Directly cites the official Government Authority, Page Number, and official link!
- Try typing an unanswerable question like *"How to bake a chocolate cake?"* $\rightarrow$ The bot honestly states it cannot verify that information in official circulars.

### 3. Smart Field Mapping & Conflict Resolution (Right Panel)
1. After uploading a document, inspect the **"⚡ Field Review & Protection"** card.
2. Click **"Confirm & Protect"** next to any field (e.g. *Full Legal Name*).
3. Notice the green **🔒 Verified** lock badge appears.
4. If a conflicting document is uploaded, an amber **⚠️ Conflict** warning highlights the mismatch, allowing you to choose which value to retain!

### 4. Official PDF Dossier Download (Top Navbar or Right Panel)
Click **"📄 Download PDF"** to generate a ReportLab PDF compilation of your verified details.

---

## 3. Running Automated Tests
To run all 74 unit, security, and pipeline tests:
```powershell
.\.venv-local\Scripts\pytest.exe formsaathi/backend/tests/ -v
```
All 74 tests will execute and pass!
