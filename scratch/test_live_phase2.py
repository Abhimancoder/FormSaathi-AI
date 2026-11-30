import urllib.request
import json
import io
from reportlab.pdfgen import canvas

def run():
    # 1. Health
    h_res = urllib.request.urlopen("http://127.0.0.1:8000/api/health")
    print("Health response:", h_res.read().decode())

    # 2. Multi-Page PDF
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 700, "Candidate Name: Sunita Devi")
    c.showPage()
    c.drawString(100, 700, "Roll Number: 88776655, Category: OBC")
    c.showPage()
    c.save()
    pdf_bytes = buf.getvalue()

    boundary = "----WebKitFormBoundaryPhase2Live"
    body = (
        b"--" + boundary.encode() + b"\r\n"
        b'Content-Disposition: form-data; name="file"; filename="live_marksheet.pdf"\r\n'
        b"Content-Type: application/pdf\r\n\r\n" +
        pdf_bytes +
        b"\r\n--" + boundary.encode() + b"--\r\n"
    )

    req = urllib.request.Request(
        "http://127.0.0.1:8000/api/upload",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    res = urllib.request.urlopen(req)
    d = json.loads(res.read().decode())
    print("Live PDF Upload Status:", res.status)
    print("Total Pages:", d.get("total_pages"))
    print("Confidence:", d.get("overall_confidence"))
    print("Candidate Name:", d["profile"]["personal"]["full_name"])
    print("Category:", d["profile"]["personal"]["category"])
    print("Roll Number:", d["profile"]["academic"]["roll_number"])
    print("Requires Review:", d.get("requires_manual_review"))

if __name__ == "__main__":
    run()
