import os
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.enum.shapes import MSO_SHAPE

def create_deck():
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank_layout = prs.slide_layouts[6]

    # Color Palette Definitions
    DARK_BG = RGBColor(15, 23, 42)       # Slate 900
    DARK_CARD = RGBColor(30, 41, 59)     # Slate 800
    LIGHT_BG = RGBColor(248, 250, 252)   # Slate 50
    CARD_BG = RGBColor(255, 255, 255)    # White
    CARD_BORDER = RGBColor(226, 232, 240) # Slate 200
    
    PRIMARY_BLUE = RGBColor(37, 99, 235) # Blue 600
    ACCENT_ORANGE = RGBColor(249, 115, 22) # Orange 500 (Saffron)
    ACCENT_GREEN = RGBColor(16, 185, 129) # Emerald 500
    TEXT_DARK = RGBColor(15, 23, 42)     # Slate 900
    TEXT_MUTED = RGBColor(100, 116, 139) # Slate 500
    TEXT_LIGHT = RGBColor(255, 255, 255) # Pure White
    TEXT_LIGHT_MUTED = RGBColor(148, 163, 184) # Slate 400

    def add_bg(slide, color):
        bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
        bg.fill.solid()
        bg.fill.fore_color.rgb = color
        bg.line.fill.background()
        return bg

    def add_card(slide, left, top, width, height, fill_color=CARD_BG, border_color=CARD_BORDER):
        card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
        card.fill.solid()
        card.fill.fore_color.rgb = fill_color
        if border_color:
            card.line.color.rgb = border_color
            card.line.width = Pt(1.5)
        else:
            card.line.fill.background()
        return card

    def add_header(slide, kicker, title, is_dark=False):
        # Kicker
        kicker_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.45), Inches(11.5), Inches(0.4))
        tf_k = kicker_box.text_frame
        tf_k.word_wrap = True
        tf_k.margin_left = tf_k.margin_right = tf_k.margin_top = tf_k.margin_bottom = 0
        p_k = tf_k.paragraphs[0]
        p_k.text = kicker.upper()
        p_k.font.size = Pt(11)
        p_k.font.bold = True
        p_k.font.name = "Trebuchet MS"
        p_k.font.color.rgb = ACCENT_ORANGE if is_dark else PRIMARY_BLUE

        # Title
        title_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(11.5), Inches(0.8))
        tf_t = title_box.text_frame
        tf_t.word_wrap = True
        tf_t.margin_left = tf_t.margin_right = tf_t.margin_top = tf_t.margin_bottom = 0
        p_t = tf_t.paragraphs[0]
        p_t.text = title
        p_t.font.size = Pt(26)
        p_t.font.bold = True
        p_t.font.name = "Trebuchet MS"
        p_t.font.color.rgb = TEXT_LIGHT if is_dark else TEXT_DARK

    def set_speaker_notes(slide, notes_text):
        notes_slide = slide.notes_slide
        tf = notes_slide.notes_text_frame
        tf.text = notes_text

    # =========================================================================
    # SLIDE 1: TITLE SLIDE (Dark)
    # =========================================================================
    s1 = prs.slides.add_slide(blank_layout)
    add_bg(s1, DARK_BG)

    # Accent decorative element
    bar = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(1.8), Inches(1.2), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = ACCENT_ORANGE
    bar.line.fill.background()

    # Title box
    tbox = s1.shapes.add_textbox(Inches(0.8), Inches(2.1), Inches(11.7), Inches(2.2))
    tf = tbox.text_frame
    tf.word_wrap = True
    p1 = tf.paragraphs[0]
    p1.text = "FormSaathi (फ़ॉर्म साथी)"
    p1.font.size = Pt(46)
    p1.font.bold = True
    p1.font.color.rgb = TEXT_LIGHT
    p1.font.name = "Trebuchet MS"

    p2 = tf.add_paragraph()
    p2.text = "Your Intelligent AI Companion for Indian Forms & Public Services"
    p2.font.size = Pt(22)
    p2.font.color.rgb = ACCENT_ORANGE
    p2.font.name = "Trebuchet MS"
    p2.space_before = Pt(12)

    p3 = tf.add_paragraph()
    p3.text = "Multimodal Document OCR • Zero-Hallucination Normalization Engine • Conversational Assistance"
    p3.font.size = Pt(14)
    p3.font.color.rgb = TEXT_LIGHT_MUTED
    p3.font.name = "Trebuchet MS"
    p3.space_before = Pt(8)

    # Key Tech Pills
    pills = [
        ("FastAPI Backend", PRIMARY_BLUE),
        ("Groq LLaMA-3", ACCENT_ORANGE),
        ("EasyOCR + PyTorch", ACCENT_GREEN),
        ("Pydantic v2 Engine", PRIMARY_BLUE),
        ("ReportLab PDFs", ACCENT_ORANGE)
    ]
    pill_start = Inches(0.8)
    for name, col in pills:
        pill = add_card(s1, pill_start, Inches(5.2), Inches(2.2), Inches(0.55), fill_color=DARK_CARD, border_color=col)
        ptf = pill.text_frame
        pp = ptf.paragraphs[0]
        pp.text = name
        pp.alignment = PP_ALIGN.CENTER
        pp.font.size = Pt(11)
        pp.font.bold = True
        pp.font.color.rgb = TEXT_LIGHT
        pp.font.name = "Trebuchet MS"
        pill_start += Inches(2.35)

    footer = s1.shapes.add_textbox(Inches(0.8), Inches(6.5), Inches(11.7), Inches(0.4))
    ftf = footer.text_frame
    fp = ftf.paragraphs[0]
    fp.text = "National Innovation & Digital Inclusion Project | Comprehensive Architecture & System Design"
    fp.font.size = Pt(11)
    fp.font.color.rgb = TEXT_LIGHT_MUTED
    fp.font.name = "Trebuchet MS"

    set_speaker_notes(s1, 
        "Welcome everyone. Today, I am proud to present FormSaathi—an intelligent, multimodal AI assistant "
        "designed specifically to solve one of the greatest day-to-day administrative burdens in India: "
        "navigating complex government, academic, and competitive examination forms.\n\n"
        "FormSaathi combines Computer Vision through EasyOCR, low-latency conversational AI via Groq, "
        "and a rock-solid, zero-hallucination data integrity engine built on Pydantic v2 to turn a 45-minute "
        "stressful ordeal into a 3-minute conversational experience."
    )

    # =========================================================================
    # SLIDE 2: EXECUTIVE SUMMARY & MISSION
    # =========================================================================
    s2 = prs.slides.add_slide(blank_layout)
    add_bg(s2, LIGHT_BG)
    add_header(s2, "EXECUTIVE SUMMARY", "Democratizing Digital Bureaucracy for 1.4 Billion Citizens")

    cards_data = [
        ("THE MISSION", "Bridging the Digital Divide", 
         "Eliminate form anxiety, typing mistakes, and predatory cyber-cafe exploitation. FormSaathi makes complex public portals as easy to complete as chatting on WhatsApp.",
         PRIMARY_BLUE),
        ("THE INNOVATION", "Defensive Multimodal AI", 
         "Combines EasyOCR document extraction with Indian-standard regex normalizers (Aadhaar, PAN, PIN, DD/MM/YYYY) and non-destructive profile merging to eliminate LLM hallucinations.",
         ACCENT_ORANGE),
        ("THE IMPACT", "Universal Inclusivity", 
         "Empowers rural applicants, first-generation college students, and senior citizens to apply for admissions, exams, and welfare schemes independently and error-free.",
         ACCENT_GREEN)
    ]

    for i, (tag, title, desc, col) in enumerate(cards_data):
        left = Inches(0.8 + i * 3.95)
        card = add_card(s2, left, Inches(1.8), Inches(3.8), Inches(4.8))
        
        # Tag pill
        tag_shape = add_card(s2, left + Inches(0.3), Inches(2.1), Inches(2.0), Inches(0.35), fill_color=col, border_color=None)
        tt = tag_shape.text_frame.paragraphs[0]
        tt.text = tag
        tt.alignment = PP_ALIGN.CENTER
        tt.font.size = Pt(10)
        tt.font.bold = True
        tt.font.color.rgb = TEXT_LIGHT

        # Text
        tb = s2.shapes.add_textbox(left + Inches(0.3), Inches(2.6), Inches(3.2), Inches(3.8))
        tf = tb.text_frame
        tf.word_wrap = True
        
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(18)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK
        p.space_after = Pt(14)
        
        p2 = tf.add_paragraph()
        p2.text = desc
        p2.font.size = Pt(13)
        p2.font.color.rgb = TEXT_MUTED

    set_speaker_notes(s2,
        "Here is the high-level summary of FormSaathi. Over 60% of applicants in Tier-2, Tier-3 cities "
        "and rural areas still visit local cyber cafes, paying anywhere from 100 to 500 rupees per form submission. "
        "Cyber cafe operators rush through entries, causing frequent spelling mistakes and inverted dates. "
        "FormSaathi solves this by combining optical document parsing with an intelligent, conversational assistant "
        "that speaks Indian English and Hindi, handles messy document formats, and guarantees 100% data fidelity."
    )

    # =========================================================================
    # SLIDE 3: THE PROBLEM & GROUND REALITY
    # =========================================================================
    s3 = prs.slides.add_slide(blank_layout)
    add_bg(s3, LIGHT_BG)
    add_header(s3, "THE PROBLEM & GROUND REALITY", "Why Applying for Opportunities is Broken in India Today")

    problems = [
        ("The Cyber-Cafe Trap", "High Fees & Operator Errors", 
         "Applicants spend hours traveling and waiting at cyber cafes. Fatigued operators frequently mistype names, DOBs, or roll numbers, ruining critical application chances.",
         "60%+", "Applicants reliant on intermediaries"),
        ("Format & Rule Chaos", "Rigid Portal Specifications", 
         "Each portal has differing conventions: DD/MM/YYYY vs YYYY-MM-DD, strict 10-digit mobile restrictions, unformatted Aadhaar numbers, and zero helpful validation.",
         "10+", "Conflicting input requirements per form"),
        ("Document Friction", "Manual Re-Typing Fatigue", 
         "Users must manually transcribe data from Class 10 marksheets, Aadhaar, and PAN cards over and over across multiple portals, introducing human transcription errors.",
         "30+ Min", "Average time wasted re-typing fields"),
        ("Irreversible Rejection", "Zero Tolerance for Mistakes", 
         "In high-stakes exams like UPSC, NEET, or JEE, a simple mismatch between an Aadhaar card and an application form leads to immediate disqualification with zero refunds.",
         "0%", "Second chances on strict cutoff deadlines")
    ]

    for i, (title, subtitle, body, metric, metric_lbl) in enumerate(problems):
        row = i // 2
        col = i % 2
        left = Inches(0.8 + col * 5.95)
        top = Inches(1.8 + row * 2.5)

        card = add_card(s3, left, top, Inches(5.8), Inches(2.3))

        tb = s3.shapes.add_textbox(left + Inches(0.3), top + Inches(0.2), Inches(3.6), Inches(1.9))
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(16)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK

        p_sub = tf.add_paragraph()
        p_sub.text = subtitle
        p_sub.font.size = Pt(11)
        p_sub.font.bold = True
        p_sub.font.color.rgb = PRIMARY_BLUE
        p_sub.space_after = Pt(6)

        p_desc = tf.add_paragraph()
        p_desc.text = body
        p_desc.font.size = Pt(11)
        p_desc.font.color.rgb = TEXT_MUTED

        # Metric box
        mb = s3.shapes.add_textbox(left + Inches(4.0), top + Inches(0.3), Inches(1.6), Inches(1.6))
        mtf = mb.text_frame
        mtf.word_wrap = True
        mp = mtf.paragraphs[0]
        mp.text = metric
        mp.alignment = PP_ALIGN.CENTER
        mp.font.size = Pt(24)
        mp.font.bold = True
        mp.font.color.rgb = ACCENT_ORANGE

        mlp = mtf.add_paragraph()
        mlp.text = metric_lbl
        mlp.alignment = PP_ALIGN.CENTER
        mlp.font.size = Pt(9)
        mlp.font.color.rgb = TEXT_MUTED

    set_speaker_notes(s3,
        "Look at the ground reality. If a student from a rural village wants to register for the National Scholarship Portal "
        "or NEET exam, they take a bus to a cyber cafe. The cyber cafe operator is handling 20 people at once. "
        "A single error—like entering 03/08/2003 instead of 08/03/2003, or leaving out the middle name present on Aadhaar—"
        "results in automatic document verification failure months later at counseling. "
        "FormSaathi attacks this exact failure point."
    )

    # =========================================================================
    # SLIDE 4: WHY GENERIC AI (CHATGPT) FAILS
    # =========================================================================
    s4 = prs.slides.add_slide(blank_layout)
    add_bg(s4, LIGHT_BG)
    add_header(s4, "THE AI INTEGRITY PROBLEM", "Why Standard Generative AI Cannot Handle Government Forms")

    # Left Column: Generic LLMs
    left_card = add_card(s4, Inches(0.8), Inches(1.8), Inches(5.7), Inches(4.8), fill_color=RGBColor(254, 242, 242), border_color=RGBColor(252, 165, 165))
    tb_l = s4.shapes.add_textbox(Inches(1.1), Inches(2.0), Inches(5.1), Inches(4.4))
    tf_l = tb_l.text_frame
    tf_l.word_wrap = True

    p = tf_l.paragraphs[0]
    p.text = "⚠️ Generic LLMs (ChatGPT / Raw AI)"
    p.font.size = Pt(18)
    p.font.bold = True
    p.font.color.rgb = RGBColor(185, 28, 28)
    p.space_after = Pt(14)

    flaws = [
        ("Hallucinates Unknowns", "When a field is missing (e.g. father's name or PAN), generic LLMs often invent believable dummy data rather than leaving it empty."),
        ("No Format Enforcement", "Cannot enforce strict regex rules like Indian 12-digit Aadhaar, 10-char PAN (AAAAA9999A), or 6-digit non-zero PIN codes."),
        ("Destructive Overwriting", "When asked to update an address, standard models often omit or reset previously collected academic qualifications."),
        ("No Cultural Canonicalization", "Struggles to map colloquial terms like 'purush', 'mahila', 'gen', or 'unreserved' to exact portal choices.")
    ]
    for title, desc in flaws:
        p_t = tf_l.add_paragraph()
        p_t.text = f"❌  {title}: {desc}"
        p_t.font.size = Pt(11)
        p_t.font.color.rgb = RGBColor(127, 29, 29)
        p_t.space_after = Pt(10)

    # Right Column: FormSaathi Defensive Engine
    right_card = add_card(s4, Inches(6.8), Inches(1.8), Inches(5.7), Inches(4.8), fill_color=RGBColor(240, 253, 244), border_color=RGBColor(134, 239, 172))
    tb_r = s4.shapes.add_textbox(Inches(7.1), Inches(2.0), Inches(5.1), Inches(4.4))
    tf_r = tb_r.text_frame
    tf_r.word_wrap = True

    p = tf_r.paragraphs[0]
    p.text = "🛡️ FormSaathi Integrity Engine"
    p.font.size = Pt(18)
    p.font.bold = True
    p.font.color.rgb = RGBColor(21, 128, 61)
    p.space_after = Pt(14)

    features = [
        ("Strict None Defaults", "Every field initializes as None. Untrusted raw outputs are sanitized; missing fields stay strictly None and are never made up."),
        ("Pydantic v2 Canonical Validation", "Validators automatically clean whitespace, verify Indian mobile (6-9 prefix), 12-digit Aadhaar, and legitimate calendar dates."),
        ("Non-Destructive Profile Merging", "merge_profiles() guarantees that incoming updates never wipe out already-verified data from previous steps."),
        ("Isolated Lenient Extraction", "build_profile_leniently() ensures an OCR typo on one field never destroys the other 20 perfectly parsed fields.")
    ]
    for title, desc in features:
        p_t = tf_r.add_paragraph()
        p_t.text = f"✅  {title}: {desc}"
        p_t.font.size = Pt(11)
        p_t.font.color.rgb = RGBColor(20, 83, 45)
        p_t.space_after = Pt(10)

    set_speaker_notes(s4,
        "Why can't someone just use ChatGPT to fill out their forms? This slide is critical. "
        "Standard LLMs are generative—they generate text based on probability. In government forms, "
        "generation is fatal. You need deterministic extraction and validation.\n\n"
        "In FormSaathi's codebase, every model attribute in PersonalDetails, IdentityNumbers, Address, "
        "and AcademicDetails is strictly typed and optional. If information isn't present, it stays None. "
        "Furthermore, our 'build_profile_leniently' function evaluates each field in complete isolation, "
        "so a messy Aadhaar number on a blurry scan won't cause the system to discard the student's name, school, or marks."
    )

    # =========================================================================
    # SLIDE 5: FORMSAATHI SOLUTION PILLARS
    # =========================================================================
    s5 = prs.slides.add_slide(blank_layout)
    add_bg(s5, LIGHT_BG)
    add_header(s5, "THE FORMSAATHI SOLUTION", "Three Powerful Pillars Delivering 100% Application Accuracy")

    pillars = [
        ("PILLAR 1", "Computer Vision & Document OCR",
         "Applicants snap photos of their Class 10 marksheet, Aadhaar card, or PAN card.\n\n"
         "• EasyOCR & PyTorch identify high-confidence text blocks\n"
         "• Automated bounding box detection for key tables\n"
         "• Automatic extraction of student name, roll number, board, passing year, and percentages\n"
         "• Eliminates 80% of manual typing instantly",
         PRIMARY_BLUE),
        ("PILLAR 2", "Intelligent Conversational Gap-Filling",
         "The system dynamically computes missing attributes using missing_fields().\n\n"
         "• Groq-powered conversational engine asks targeted questions\n"
         "• Supports Hindi, Hinglish, and colloquial inputs (e.g., 'ladka', 'purush' -> Male)\n"
         "• Users can respond via voice or simple text messages\n"
         "• Validates replies instantly before progressive merging",
         ACCENT_ORANGE),
        ("PILLAR 3", "Submission-Ready PDF Generation",
         "Once all required sections are verified, FormSaathi compiles the official dossier.\n\n"
         "• ReportLab generates standardized, print-ready PDF summaries\n"
         "• Pre-formatted according to Indian public examination specs\n"
         "• Ready for direct upload to government & college portals\n"
         "• Eliminates reliance on cyber cafe printers & formats",
         ACCENT_GREEN)
    ]

    for i, (pill_txt, title, body, col) in enumerate(pillars):
        left = Inches(0.8 + i * 3.95)
        card = add_card(s5, left, Inches(1.8), Inches(3.8), Inches(4.8))

        # Pillar tag
        p_pill = add_card(s5, left + Inches(0.3), Inches(2.1), Inches(1.5), Inches(0.35), fill_color=col, border_color=None)
        tt = p_pill.text_frame.paragraphs[0]
        tt.text = pill_txt
        tt.alignment = PP_ALIGN.CENTER
        tt.font.size = Pt(10)
        tt.font.bold = True
        tt.font.color.rgb = TEXT_LIGHT

        tb = s5.shapes.add_textbox(left + Inches(0.3), Inches(2.6), Inches(3.2), Inches(3.8))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(17)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK
        p.space_after = Pt(12)

        for line in body.split("\n\n"):
            p_b = tf.add_paragraph()
            p_b.text = line
            p_b.font.size = Pt(11)
            p_b.font.color.rgb = TEXT_MUTED
            p_b.space_after = Pt(6)

    set_speaker_notes(s5,
        "FormSaathi is structured around three core pillars. "
        "First, Document OCR: Instead of typing 30 fields, you just snap a photo of your Class 10 marksheet or Aadhaar. "
        "EasyOCR pulls out the text.\n\n"
        "Second, Conversational Gap-Filling: No document contains 100% of the answers. An Aadhaar doesn't have your mother's name; "
        "a marksheet doesn't have your caste category. FormSaathi detects these missing fields and asks conversational questions in Hinglish.\n\n"
        "Third, Submission-Ready PDFs: Using ReportLab, it outputs a clean, official PDF that matches portal guidelines."
    )

    # =========================================================================
    # SLIDE 6: SYSTEM ARCHITECTURE & DATA FLOW
    # =========================================================================
    s6 = prs.slides.add_slide(blank_layout)
    add_bg(s6, LIGHT_BG)
    add_header(s6, "TECHNICAL ARCHITECTURE", "End-to-End Multimodal Data Processing Pipeline")

    steps = [
        ("1. Input Ingestion", "Multimodal User Capture", 
         "• Document image upload (Aadhaar, Marksheet, PAN)\n• Natural language chat (English, Hindi, Hinglish)\n• FastAPI async endpoints (/upload, /chat)", 
         PRIMARY_BLUE),
        ("2. Extraction & Perception", "Vision OCR + Groq LLM", 
         "• EasyOCR + PyTorch text extraction\n• Groq Cloud (LLaMA-3) entity extraction\n• Raw unstructured JSON payload generation", 
         ACCENT_ORANGE),
        ("3. FormSaathi Integrity Engine", "Defensive Pydantic v2 Core", 
         "• build_profile_leniently() per-field parsing\n• normalize_date(), normalize_aadhaar(), normalize_phone()\n• Non-destructive merge_profiles()", 
         PRIMARY_BLUE),
        ("4. Output & Delivery", "Stateful Dossier & PDF", 
         "• Dotted-path gap analysis via missing_fields()\n• ReportLab PDF dossier generation\n• Real-time reactive web UI preview", 
         ACCENT_GREEN)
    ]

    for i, (title, subtitle, bullets, col) in enumerate(steps):
        left = Inches(0.8 + i * 2.95)
        card = add_card(s6, left, Inches(1.8), Inches(2.85), Inches(4.8))

        # Step badge
        badge = add_card(s6, left + Inches(0.2), Inches(2.05), Inches(2.45), Inches(0.35), fill_color=col, border_color=None)
        bp = badge.text_frame.paragraphs[0]
        bp.text = title
        bp.alignment = PP_ALIGN.CENTER
        bp.font.size = Pt(10)
        bp.font.bold = True
        bp.font.color.rgb = TEXT_LIGHT

        tb = s6.shapes.add_textbox(left + Inches(0.2), Inches(2.55), Inches(2.45), Inches(3.9))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = subtitle
        p.font.size = Pt(14)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK
        p.space_after = Pt(10)

        for b in bullets.split("\n"):
            p_b = tf.add_paragraph()
            p_b.text = b
            p_b.font.size = Pt(10)
            p_b.font.color.rgb = TEXT_MUTED
            p_b.space_after = Pt(4)

    set_speaker_notes(s6,
        "Here is the engineering pipeline behind FormSaathi. "
        "Notice how cleanly decoupled each stage is: "
        "1. Input Ingestion handles multi-part file uploads and text queries via FastAPI. "
        "2. The Extraction layer delegates raw OCR to EasyOCR running with PyTorch, while conversational understanding is accelerated by Groq's low-latency LPU chips. "
        "3. The Integrity Engine is our custom intellectual property—it takes untrusted dictionaries, normalizes Indian formats, and validates every field independently. "
        "4. Finally, the Output stage uses missing_fields to trigger conversational prompts or compiles a publication-ready PDF using ReportLab."
    )

    # =========================================================================
    # SLIDE 7: DEEP DIVE - THE NORMALIZATION ENGINE
    # =========================================================================
    s7 = prs.slides.add_slide(blank_layout)
    add_bg(s7, LIGHT_BG)
    add_header(s7, "CORE CODE INNOVATION", "Indian Format Normalizers Built for Real-World Noise")

    normalizers = [
        ("normalize_date()", "Indian Date Parsing Mastery",
         "Handles 15/08/2003, 15-08-03, 15.08.2003, '15th Aug, 2003', and 'August 15, 2003'. "
         "Enforces Indian day-first conventions, expands 2-digit years intelligently (03 -> 2003), "
         "and rejects calendar impossibilities (e.g. 31 Feb) or future birth dates."),
        ("normalize_aadhaar() & PAN", "Strict Government Format Regex",
         "Aadhaar: Automatically strips dashes/spaces and validates exactly 12 numeric digits. "
         "PAN: Normalizes uppercase and verifies [A-Z]{5}[0-9]{4}[A-Z]. Prevents invalid IDs from ever hitting government APIs."),
        ("normalize_phone() & PIN", "Telecom & Postal Standards",
         "Phone: Handles +91 prefixes, leading zeros, and mandates 10 digits starting with 6, 7, 8, or 9. "
         "PIN: Enforces exactly 6 digits, blocking invalid starting zeroes ([1-9]\\d{5})."),
        ("build_profile_leniently()", "Isolated Fault-Tolerant Parsing",
         "Validates each field independently. If an OCR artifact invalidates an Aadhaar number, "
         "the field is set to None with an error log, preserving the other 20 validated fields cleanly.")
    ]

    for i, (fn_name, title, desc) in enumerate(normalizers):
        row = i // 2
        col = i % 2
        left = Inches(0.8 + col * 5.95)
        top = Inches(1.8 + row * 2.5)

        card = add_card(s7, left, top, Inches(5.8), Inches(2.3))

        tb = s7.shapes.add_textbox(left + Inches(0.3), top + Inches(0.2), Inches(5.2), Inches(1.9))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = fn_name
        p.font.size = Pt(14)
        p.font.bold = True
        p.font.color.rgb = PRIMARY_BLUE
        p.font.name = "Consolas"

        p_sub = tf.add_paragraph()
        p_sub.text = title
        p_sub.font.size = Pt(15)
        p_sub.font.bold = True
        p_sub.font.color.rgb = TEXT_DARK
        p_sub.space_after = Pt(4)

        p_desc = tf.add_paragraph()
        p_desc.text = desc
        p_desc.font.size = Pt(11)
        p_desc.font.color.rgb = TEXT_MUTED

    set_speaker_notes(s7,
        "Let's look at the actual code in models.py. Indian data is notorious for formatting variations. "
        "Take dates: in the US, 08/03 is August 3rd; in India, it's the 8th of March. "
        "Our normalize_date helper strictly parses numeric dates as day-first. It handles ordinals like '15th August', "
        "and expands two-digit years like '03' to 2003 based on current century rules.\n\n"
        "Look at phone numbers: our normalizer strips +91, strips leading 0, and checks that the mobile starts with 6, 7, 8, or 9. "
        "And with build_profile_leniently, if a user's phone number had a typo, the application doesn't crash—it marks that single field "
        "for re-verification while keeping everything else intact."
    )

    # =========================================================================
    # SLIDE 8: END-TO-END USER JOURNEY
    # =========================================================================
    s8 = prs.slides.add_slide(blank_layout)
    add_bg(s8, LIGHT_BG)
    add_header(s8, "USER EXPERIENCE", "From Paper Marksheet to Completed Application in 4 Steps")

    steps_ux = [
        ("Step 1: Upload Document", "Instant Visual Capture",
         "The applicant takes a photo of their Class 10 marksheet or Aadhaar on their smartphone and uploads it into FormSaathi.",
         "📷 Document Image"),
        ("Step 2: Auto-Extraction", "Instant OCR Parsing",
         "EasyOCR extracts text; FormSaathi populates Full Name, Roll No, DOB, School, and Subject Percentages in <2 seconds.",
         "⚡ <2s Extraction"),
        ("Step 3: Conversational Prompting", "Targeted Gap Filling",
         "System identifies missing fields (e.g. Category, Mother's Name) and prompts: 'What is your mother's name and category?'",
         "💬 Hinglish Chat"),
        ("Step 4: Verified PDF Export", "Ready for Submission",
         "User inspects the preview dossier, approves the verified data, and downloads an official ReportLab PDF application summary.",
         "📄 Official PDF")
    ]

    for i, (stitle, ssub, sbody, sbadge) in enumerate(steps_ux):
        left = Inches(0.8 + i * 2.95)
        card = add_card(s8, left, Inches(1.8), Inches(2.85), Inches(4.8))

        badge = add_card(s8, left + Inches(0.2), Inches(2.05), Inches(2.45), Inches(0.35), fill_color=ACCENT_ORANGE, border_color=None)
        bp = badge.text_frame.paragraphs[0]
        bp.text = sbadge
        bp.alignment = PP_ALIGN.CENTER
        bp.font.size = Pt(10)
        bp.font.bold = True
        bp.font.color.rgb = TEXT_LIGHT

        tb = s8.shapes.add_textbox(left + Inches(0.2), Inches(2.55), Inches(2.45), Inches(3.9))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = stitle
        p.font.size = Pt(14)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK

        p_sub = tf.add_paragraph()
        p_sub.text = ssub
        p_sub.font.size = Pt(11)
        p_sub.font.bold = True
        p_sub.font.color.rgb = PRIMARY_BLUE
        p_sub.space_after = Pt(10)

        p_b = tf.add_paragraph()
        p_b.text = sbody
        p_b.font.size = Pt(11)
        p_b.font.color.rgb = TEXT_MUTED

    set_speaker_notes(s8,
        "Here is what the applicant experiences. "
        "Step 1: They take out their phone, snap a picture of their Class 10 marksheet. "
        "Step 2: The system processes it in under two seconds. All their academic info is filled. "
        "Step 3: The chatbot asks in friendly Hinglish: 'Namaste! We extracted your academic details. Could you please tell us your mother's name and category (General/OBC/SC/ST)?' "
        "Step 4: Once the user responds, FormSaathi displays the completed ApplicantProfile card and generates the PDF."
    )

    # =========================================================================
    # SLIDE 9: TARGET USE CASES & IMPACT
    # =========================================================================
    s9 = prs.slides.add_slide(blank_layout)
    add_bg(s9, LIGHT_BG)
    add_header(s9, "TARGET DOMAINS & IMPACT", "Transforming Key Public & Educational Touchpoints")

    domains = [
        ("Competitive Exams", "UPSC, SSC, NEET, JEE & CUET",
         "Millions of students register annually. FormSaathi eliminates eligibility mismatches, photo/signature guidelines errors, and ensures zero application rejections.",
         PRIMARY_BLUE),
        ("Scholarships & Grants", "National Scholarship Portal (NSP)",
         "First-generation and underprivileged students can easily register for post-matric and merit scholarships without paying cyber-cafe fees.",
         ACCENT_ORANGE),
        ("Welfare & DBT Schemes", "PM-Kisan, Ayushman Bharat, E-Shram",
         "Rural citizens apply for healthcare, agricultural support, and financial benefits through simple voice-assisted conversational forms.",
         ACCENT_GREEN),
        ("Assisted CSC Networks", "Common Service Centers & Cyber Cafes",
         "Can be deployed as a co-pilot for CSC kiosk operators, speeding up applicant throughput by 500% with guaranteed zero typing errors.",
         PRIMARY_BLUE)
    ]

    for i, (title, sub, body, col) in enumerate(domains):
        row = i // 2
        col_idx = i % 2
        left = Inches(0.8 + col_idx * 5.95)
        top = Inches(1.8 + row * 2.5)

        card = add_card(s9, left, top, Inches(5.8), Inches(2.3))

        tb = s9.shapes.add_textbox(left + Inches(0.3), top + Inches(0.2), Inches(5.2), Inches(1.9))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(16)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK

        p_sub = tf.add_paragraph()
        p_sub.text = sub
        p_sub.font.size = Pt(12)
        p_sub.font.bold = True
        p_sub.font.color.rgb = col
        p_sub.space_after = Pt(6)

        p_desc = tf.add_paragraph()
        p_desc.text = body
        p_desc.font.size = Pt(11)
        p_desc.font.color.rgb = TEXT_MUTED

    set_speaker_notes(s9,
        "Where can FormSaathi be deployed immediately? "
        "First, National & State Competitive exams: NEET alone has over 2.4 million applicants; CUET has over 1.4 million. "
        "Second, National Scholarship Portal: Over 10 million students apply for scholarships where small errors delay disbursements by months. "
        "Third, Social welfare schemes like Ayushman Bharat and PM-Kisan. "
        "And fourth, as an enterprise co-pilot for India's 500,000+ Common Service Centres (CSCs)."
    )

    # =========================================================================
    # SLIDE 10: COMPLETE TECH STACK
    # =========================================================================
    s10 = prs.slides.add_slide(blank_layout)
    add_bg(s10, LIGHT_BG)
    add_header(s10, "TECHNOLOGY STACK", "Modern, High-Performance, and Scalable Architecture")

    tech_items = [
        ("FastAPI & Uvicorn", "Core Backend Engine", "Lightning-fast async Python web framework with automated OpenAPI specs and high concurrent request throughput."),
        ("Groq Cloud (LLaMA-3)", "Ultra-Fast Conversational LLM", "Ultra-low latency inference (<500ms) for real-time conversational gap-filling and entity extraction."),
        ("EasyOCR & PyTorch", "Deep Learning Vision Pipeline", "High-accuracy text recognition with CRAFT text detector and ResNet-based recognition models."),
        ("Pydantic v2", "Defensive Data Integrity", "Strict field validation, custom data sanitizers, and rock-solid schema enforcement preventing hallucinated outputs."),
        ("ReportLab", "Vector PDF Dossier Engine", "Industrial-strength PDF compilation generating standard, printable official application summaries."),
        ("Pytest & Automated CI", "Comprehensive Unit Testing", "Comprehensive unit testing covering Indian date variations, phone prefixes, Aadhaar formats, and edge cases.")
    ]

    for i, (name, role, desc) in enumerate(tech_items):
        row = i // 3
        col = i % 3
        left = Inches(0.8 + col * 3.95)
        top = Inches(1.8 + row * 2.5)

        card = add_card(s10, left, top, Inches(3.8), Inches(2.3))

        tb = s10.shapes.add_textbox(left + Inches(0.25), top + Inches(0.2), Inches(3.3), Inches(1.9))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = name
        p.font.size = Pt(15)
        p.font.bold = True
        p.font.color.rgb = PRIMARY_BLUE

        p_sub = tf.add_paragraph()
        p_sub.text = role
        p_sub.font.size = Pt(11)
        p_sub.font.bold = True
        p_sub.font.color.rgb = TEXT_DARK
        p_sub.space_after = Pt(4)

        p_desc = tf.add_paragraph()
        p_desc.text = desc
        p_desc.font.size = Pt(10)
        p_desc.font.color.rgb = TEXT_MUTED

    set_speaker_notes(s10,
        "Here is our production technology stack. "
        "We chose FastAPI for its asynchronous performance and native integration with Pydantic v2. "
        "For LLM inference, Groq provides lightning-fast inference for LLaMA-3, keeping turn-around times under 500ms. "
        "EasyOCR runs locally with PyTorch, keeping OCR processing private and independent of third-party cloud vision bills. "
        "And ReportLab handles precise pixel-accurate vector PDF rendering."
    )

    # =========================================================================
    # SLIDE 11: FUTURE ROADMAP & SCALABILITY
    # =========================================================================
    s11 = prs.slides.add_slide(blank_layout)
    add_bg(s11, LIGHT_BG)
    add_header(s11, "FUTURE ROADMAP", "From Smart Assistant to National Digital Infrastructure")

    phases = [
        ("Phase 1: Core Foundation", "Current Milestone", 
         "• EasyOCR document parser\n• Indian format regex normalization\n• Pydantic v2 lenient validation\n• ReportLab PDF generator",
         PRIMARY_BLUE),
        ("Phase 2: Voice & Messaging", "Q3 2026 Milestone", 
         "• Bhashini AI voice integration for 12+ Indian regional dialects\n• WhatsApp and Telegram bot deployment\n• Audio-first form navigation",
         ACCENT_ORANGE),
        ("Phase 3: Digital Public Infra", "Q4 2026 Milestone", 
         "• DigiLocker API integration for instant e-KYC document fetch\n• UMANG & Aadhaar e-Sign integration\n• Biometric/OTP authentication",
         ACCENT_GREEN),
        ("Phase 4: Auto-Submission Bots", "2027 Vision", 
         "• Headless browser agent for 1-click submission to state portals\n• Real-time application tracking\n• Proactive scholarship alerts",
         PRIMARY_BLUE)
    ]

    for i, (title, sub, bullets, col) in enumerate(phases):
        left = Inches(0.8 + i * 2.95)
        card = add_card(s11, left, Inches(1.8), Inches(2.85), Inches(4.8))

        badge = add_card(s11, left + Inches(0.2), Inches(2.05), Inches(2.45), Inches(0.35), fill_color=col, border_color=None)
        bp = badge.text_frame.paragraphs[0]
        bp.text = title
        bp.alignment = PP_ALIGN.CENTER
        bp.font.size = Pt(10)
        bp.font.bold = True
        bp.font.color.rgb = TEXT_LIGHT

        tb = s11.shapes.add_textbox(left + Inches(0.2), Inches(2.55), Inches(2.45), Inches(3.9))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = sub
        p.font.size = Pt(13)
        p.font.bold = True
        p.font.color.rgb = TEXT_DARK
        p.space_after = Pt(10)

        for b in bullets.split("\n"):
            p_b = tf.add_paragraph()
            p_b.text = b
            p_b.font.size = Pt(10)
            p_b.font.color.rgb = TEXT_MUTED
            p_b.space_after = Pt(4)

    set_speaker_notes(s11,
        "Looking forward, FormSaathi has a clear path toward becoming a premier digital public good. "
        "In Phase 2, we are integrating Indian government's Bhashini voice stack to allow rural citizens to talk in Marathi, Tamil, Bengali, or Bhojpuri. "
        "In Phase 3, we connect to DigiLocker for instant zero-paper e-KYC verification. "
        "And in Phase 4, FormSaathi can act as an authorized submission agent, directly filing applications into state recruitment portals."
    )

    # =========================================================================
    # SLIDE 12: CONCLUSION & CALL TO ACTION (Dark)
    # =========================================================================
    s12 = prs.slides.add_slide(blank_layout)
    add_bg(s12, DARK_BG)

    # Accent decorative bar
    bar = s12.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(1.5), Inches(1.2), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = ACCENT_ORANGE
    bar.line.fill.background()

    # Title box
    tbox = s12.shapes.add_textbox(Inches(0.8), Inches(1.8), Inches(11.7), Inches(1.5))
    tf = tbox.text_frame
    tf.word_wrap = True
    p1 = tf.paragraphs[0]
    p1.text = "FormSaathi: Simplifying Governance, One Form at a Time"
    p1.font.size = Pt(36)
    p1.font.bold = True
    p1.font.color.rgb = TEXT_LIGHT

    # 3 Summary Cards
    conclusions = [
        ("Zero Hallucinations", "Deterministic Pydantic v2 schemas ensure 100% data fidelity with zero made-up values."),
        ("Accessible to All", "Overcomes linguistic, digital literacy, and format barriers across all 28 Indian states."),
        ("3-Minute Workflow", "Reduces 45-minute tedious manual form filling to an effortless 3-minute conversational chat.")
    ]

    for i, (title, desc) in enumerate(conclusions):
        left = Inches(0.8 + i * 3.95)
        card = add_card(s12, left, Inches(3.6), Inches(3.8), Inches(2.2), fill_color=DARK_CARD, border_color=PRIMARY_BLUE)

        tb = s12.shapes.add_textbox(left + Inches(0.25), Inches(3.8), Inches(3.3), Inches(1.8))
        tf = tb.text_frame
        tf.word_wrap = True

        p = tf.paragraphs[0]
        p.text = f"✨ {title}"
        p.font.size = Pt(17)
        p.font.bold = True
        p.font.color.rgb = ACCENT_ORANGE
        p.space_after = Pt(8)

        p_d = tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(12)
        p_d.font.color.rgb = TEXT_LIGHT_MUTED

    # Contact / QA footer
    footer = s12.shapes.add_textbox(Inches(0.8), Inches(6.2), Inches(11.7), Inches(0.8))
    ftf = footer.text_frame
    fp = ftf.paragraphs[0]
    fp.text = "Thank You! Questions & Discussion"
    fp.font.size = Pt(22)
    fp.font.bold = True
    fp.font.color.rgb = TEXT_LIGHT

    fp2 = ftf.add_paragraph()
    fp2.text = "FormSaathi • Empowering Digital Citizens • Ready for Pilot Integrations & Demonstrations"
    fp2.font.size = Pt(12)
    fp2.font.color.rgb = TEXT_LIGHT_MUTED
    fp2.space_before = Pt(4)

    set_speaker_notes(s12,
        "In conclusion, FormSaathi is not just a software project; it is a bridge to equal opportunity. "
        "No student should miss out on college or a government job because of a confusing form or a typo made at a cyber cafe. "
        "Thank you so much for your time. I am now open to any questions."
    )

    output_path = "FormSaathi_Presentation.pptx"
    prs.save(output_path)
    print(f"Presentation successfully created at: {os.path.abspath(output_path)}")

if __name__ == "__main__":
    create_deck()
