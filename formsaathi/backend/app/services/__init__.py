"""
FormSaathi Backend Services.
"""

from app.services.ocr_service import (
    extract_text_from_image,
    parse_document_text,
    process_document_ocr,
    process_single_page_ocr,
)
from app.services.image_preprocessing import preprocess_image, PreprocessingConfig, PreprocessingResult
from app.services.pdf_processing import render_pdf_to_page_images, validate_pdf_structure
from app.services.llm_service import extract_entities_from_message, generate_assistant_response
from app.services.pdf_service import generate_application_pdf
from app.services.profile_service import profile_manager, session_store
from app.services.upload_security import MAX_FILE_SIZE, MAX_IMAGE_DIMENSION, validate_and_read_upload
from app.services.section_understanding import (
    FormSectionType,
    FormUnderstandingResult,
    classify_form_sections,
)
from app.services.knowledge_ingestion import (
    KnowledgeChunk,
    KnowledgeProvenance,
    load_knowledge_base,
)
from app.services.rag_service import (
    RAGAnswer,
    SourceCitation,
    VectorRetriever,
    answer_rag_query,
    get_retriever,
)
from app.services.field_mapping import (
    FieldMappingBatch,
    FieldMappingItem,
    build_field_mappings,
)
from app.services.form_structure_detector import (
    detect_form_structure,
    analyze_form_document,
)

__all__ = [
    "extract_text_from_image",
    "parse_document_text",
    "process_document_ocr",
    "process_single_page_ocr",
    "preprocess_image",
    "PreprocessingConfig",
    "PreprocessingResult",
    "render_pdf_to_page_images",
    "validate_pdf_structure",
    "extract_entities_from_message",
    "generate_assistant_response",
    "generate_application_pdf",
    "profile_manager",
    "session_store",
    "validate_and_read_upload",
    "MAX_FILE_SIZE",
    "MAX_IMAGE_DIMENSION",
    "FormSectionType",
    "FormUnderstandingResult",
    "classify_form_sections",
    "KnowledgeChunk",
    "KnowledgeProvenance",
    "load_knowledge_base",
    "RAGAnswer",
    "SourceCitation",
    "VectorRetriever",
    "answer_rag_query",
    "get_retriever",
    "FieldMappingBatch",
    "FieldMappingItem",
    "build_field_mappings",
    "detect_form_structure",
    "analyze_form_document",
]
