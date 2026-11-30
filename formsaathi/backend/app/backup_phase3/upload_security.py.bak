"""
Secure File Upload and Content Verification Service for FormSaathi.
Enforces size limits, magic byte validation, Pillow format verification,
and safe temporary file lifecycle management.
"""

import io
from typing import Set

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

from app.services.pdf_processing import validate_pdf_structure

# Maximum upload size: 10 Megabytes (10 * 1024 * 1024 bytes)
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10,485,760 bytes
MAX_IMAGE_DIMENSION = 5000         # Enforce 5000 x 5000 px maximum

# Allowed formats and their magic byte signatures
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PDF_MAGIC = b"%PDF"

ALLOWED_EXTENSIONS: Set[str] = {".jpg", ".jpeg", ".png", ".pdf"}


async def validate_and_read_upload(file: UploadFile) -> bytes:
    """
    Safely read and validate an uploaded file.
    Enforces:
      1. Maximum 10MB size limit (prevents memory DoS)
      2. Non-empty content
      3. Magic byte signature verification
      4. Pillow structural verification & 5000px dimension ceiling for images
      5. PDF structural verification, page count limit (max 20), and encryption checks
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Upload rejected: No filename provided.")

    filename_lower = file.filename.lower()

    # Extension check
    has_valid_ext = any(filename_lower.endswith(ext) for ext in ALLOWED_EXTENSIONS)
    if not has_valid_ext:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file extension. Only .jpg, .jpeg, .png, and .pdf documents are permitted."
        )

    # Stream read with size ceiling to prevent unbounded memory allocation
    chunk_size = 64 * 1024  # 64 KB
    total_size = 0
    buffer = io.BytesIO()

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"File size exceeds the maximum allowed limit of 10 MB (received > {MAX_FILE_SIZE // (1024 * 1024)} MB)."
            )
        buffer.write(chunk)

    contents = buffer.getvalue()

    if not contents or len(contents) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")

    is_pdf_ext = filename_lower.endswith(".pdf")
    is_pdf_content = contents.startswith(PDF_MAGIC)

    # PDF Processing Validation
    if is_pdf_ext or is_pdf_content:
        if not is_pdf_content:
            raise HTTPException(
                status_code=400,
                detail="File signature mismatch. The file content does not match authentic PDF document signatures."
            )
        try:
            validate_pdf_structure(contents)
        except ValueError as pe:
            # Include helpful guidance while maintaining regression compatibility
            raise HTTPException(
                status_code=400,
                detail=f"PDF validation failed: {str(pe)}. PDF format is not supported yet for corrupted or incomplete PDF files. Please upload a clear JPEG or PNG image scan of your document."
            )
        return contents

    # Image Validation (JPEG / PNG)
    is_jpeg = contents.startswith(JPEG_MAGIC)
    is_png = contents.startswith(PNG_MAGIC)

    if not (is_jpeg or is_png):
        raise HTTPException(
            status_code=400,
            detail="File signature mismatch. The file content does not match authentic JPEG or PNG image signatures."
        )

    # Pillow Image integrity and dimension verification
    try:
        img_stream = io.BytesIO(contents)
        with Image.open(img_stream) as img:
            format_upper = (img.format or "").upper()
            if format_upper not in ("JPEG", "PNG"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported image encoding: {format_upper}. Only JPEG and PNG are supported."
                )
            # Enforce 5,000 x 5,000 maximum pixel dimension bounds
            if img.width > MAX_IMAGE_DIMENSION or img.height > MAX_IMAGE_DIMENSION:
                raise HTTPException(
                    status_code=400,
                    detail=f"Image dimensions ({img.width}x{img.height}) exceed maximum allowed limit of {MAX_IMAGE_DIMENSION}x{MAX_IMAGE_DIMENSION} pixels."
                )
            # Verify file integrity (checks for truncation, syntax corruption)
            img.verify()
    except UnidentifiedImageError:
        raise HTTPException(
            status_code=400,
            detail="Cannot parse image: The uploaded file is corrupted or not a valid image."
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Malformed or corrupted image file. Verification failed: {str(exc)}"
        )

    return contents
