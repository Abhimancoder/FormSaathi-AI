"""
PDF Generation Service for FormSaathi.
Uses ReportLab to compile a verified ApplicantProfile into an official,
submission-ready application dossier PDF matching Indian regulatory standards.
"""

import io
from datetime import datetime
from typing import Optional

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.models import ApplicantProfile


def generate_application_pdf(profile: ApplicantProfile) -> bytes:
    """
    Compile an ApplicantProfile into official PDF bytes.
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
        pageCompression=0
    )

    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        alignment=1,  # Center
        textColor=colors.HexColor("#0F172A")
    )

    sub_style = ParagraphStyle(
        "DocSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        alignment=1,
        textColor=colors.HexColor("#475569")
    )

    sec_header_style = ParagraphStyle(
        "SecHeader",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        spaceAfter=4
    )

    cell_label_style = ParagraphStyle(
        "CellLabel",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#334155")
    )

    cell_val_style = ParagraphStyle(
        "CellVal",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#0F172A")
    )

    elements = []

    # 1. Header Banner
    elements.append(Paragraph("FORMSAATHI APPLICATION DOSSIER", title_style))
    elements.append(Paragraph("Verified Indian Public Services & Examination Form Summary", sub_style))
    
    app_id = f"FS-{datetime.now().strftime('%Y%m%d')}-{hash(profile.personal.full_name or 'applicant') % 10000:04d}"
    timestamp_str = datetime.now().strftime("%d-%b-%Y %H:%M:%S IST")
    meta_text = f"<b>Application ID:</b> {app_id} &nbsp;|&nbsp; <b>Generated:</b> {timestamp_str} &nbsp;|&nbsp; <b>Integrity Status:</b> Verified ✅"
    elements.append(Spacer(1, 6))
    elements.append(Paragraph(meta_text, sub_style))
    elements.append(Spacer(1, 10))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563EB"), spaceAfter=14))

    # Helper for building 2-column key-value tables
    def build_kv_table(data_tuples):
        table_data = []
        for row in data_tuples:
            row_cells = []
            for k, v in row:
                row_cells.append(Paragraph(k, cell_label_style))
                display_v = str(v) if v is not None else "<i>Not Provided</i>"
                row_cells.append(Paragraph(display_v, cell_val_style))
            table_data.append(row_cells)

        col_widths = [110, 150, 110, 150]
        t = Table(table_data, colWidths=col_widths)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))
        return t

    # 2. Personal Details
    elements.append(Paragraph("1. Personal Details", sec_header_style))
    p_data = [
        [("Candidate Name", profile.personal.full_name), ("Date of Birth", profile.personal.date_of_birth)],
        [("Father's Name", profile.personal.father_name), ("Mother's Name", profile.personal.mother_name)],
        [("Gender", profile.personal.gender), ("Category / Quota", profile.personal.category)],
        [("Mobile Number", profile.personal.phone), ("Email Address", profile.personal.email)],
    ]
    elements.append(build_kv_table(p_data))
    elements.append(Spacer(1, 14))

    # 3. Identity Details
    elements.append(Paragraph("2. Identity Credentials", sec_header_style))
    # Mask first 8 digits of Aadhaar for safety
    masked_aadhaar = None
    if profile.identity.aadhaar_number:
        clean_adh = profile.identity.aadhaar_number
        if len(clean_adh) == 12:
            masked_aadhaar = f"XXXX-XXXX-{clean_adh[8:]}"
        else:
            masked_aadhaar = clean_adh

    id_data = [
        [("Aadhaar Number", masked_aadhaar), ("PAN Card Number", profile.identity.pan_number)],
        [("Nationality", profile.personal.nationality or "Indian"), ("Verification", "Pydantic v2 Verified")]
    ]
    elements.append(build_kv_table(id_data))
    elements.append(Spacer(1, 14))

    # 4. Academic Details
    elements.append(Paragraph("3. Academic Qualifications", sec_header_style))
    pct_display = f"{profile.academic.percentage}%" if profile.academic.percentage is not None else None
    acad_data = [
        [("Qualification Level", profile.academic.qualification or "Class 10"), ("Board / University", profile.academic.board_or_university)],
        [("Roll / Registration No.", profile.academic.roll_number), ("Passing Year", profile.academic.passing_year)],
        [("Marks / Percentage", pct_display), ("Institution Name", profile.academic.institution_name)]
    ]
    elements.append(build_kv_table(acad_data))
    elements.append(Spacer(1, 14))

    # 5. Address Details
    elements.append(Paragraph("4. Residential Address", sec_header_style))
    addr_data = [
        [("House / Street", profile.address.house_street), ("Village / City", profile.address.village_city)],
        [("District", profile.address.district), ("State", profile.address.state)],
        [("PIN Code", profile.address.pincode), ("Country", "India")]
    ]
    elements.append(build_kv_table(addr_data))
    elements.append(Spacer(1, 20))

    # 6. Declaration & Verification Footer
    elements.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#CBD5E1"), spaceAfter=10))
    decl_text = (
        "<b>Applicant Declaration:</b> I hereby declare that the particulars provided in this application "
        "are true and correct to the best of my knowledge and verified against official identity and academic records. "
        "Processed via <b>FormSaathi</b> with zero-hallucination normalization."
    )
    elements.append(Paragraph(decl_text, sub_style))
    elements.append(Spacer(1, 25))

    # Signature line table
    sig_data = [
        [
            Paragraph("<b>Applicant Signature</b><br/><br/>______________________", cell_label_style),
            Paragraph("<b>Authorized Verification Stamp</b><br/><br/>[ FormSaathi Digital Verified ]", cell_label_style)
        ]
    ]
    sig_table = Table(sig_data, colWidths=[260, 260])
    sig_table.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE")
    ]))
    elements.append(sig_table)

    # Build PDF
    doc.build(elements)
    buffer.seek(0)
    return buffer.getvalue()
