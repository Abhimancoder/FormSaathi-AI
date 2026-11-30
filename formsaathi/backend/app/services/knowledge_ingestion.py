"""
Knowledge Ingestion Service for FormSaathi AI.
Loads authentic government guideline documents, parses metadata provenance,
and splits text into semantically cohesive chunks for RAG embedding.
"""

from pathlib import Path
from typing import Dict, List, Optional
import re
from pydantic import BaseModel, Field


class KnowledgeProvenance(BaseModel):
    """Full provenance and attribution metadata for an official document source."""
    title: str = Field(..., description="Official title of the document or circular")
    issuing_authority: str = Field(..., description="Government ministry or official board")
    source_url: str = Field(..., description="Official governmental source URL")
    publication_date: str = Field(..., description="Original publication date YYYY-MM-DD")
    last_verified_date: str = Field(..., description="Audit verification date YYYY-MM-DD")
    version_status: str = Field(default="Active", description="Active, Superseded, etc.")
    page_number: int = Field(default=1, description="Page number or section index")


class KnowledgeChunk(BaseModel):
    """A granular chunk of official knowledge ready for vector retrieval."""
    chunk_id: str = Field(..., description="Unique deterministic identifier for chunk")
    document_slug: str = Field(..., description="Document source slug")
    section_heading: str = Field(..., description="Nearest header / topic")
    text: str = Field(..., description="Actual chunk text content")
    provenance: KnowledgeProvenance


def parse_frontmatter(content: str) -> tuple[Dict[str, str], str]:
    """Extract YAML-like frontmatter between leading --- delimiters."""
    meta: Dict[str, str] = {}
    body = content

    pattern = r"^---\s*\n(.*?)\n---\s*\n(.*)$"
    match = re.search(pattern, content, re.DOTALL)
    if match:
        raw_meta = match.group(1)
        body = match.group(2)
        for line in raw_meta.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" in line:
                key, val = line.split(":", 1)
                meta[key.strip()] = val.strip().strip("'\"")

    return meta, body


def chunk_document_text(
    slug: str,
    body: str,
    provenance: KnowledgeProvenance,
    chunk_size: int = 400,
    chunk_overlap: int = 50,
) -> List[KnowledgeChunk]:
    """
    Split markdown document into coherent chunks respecting headings and paragraph breaks.
    Preserves heading context inside each chunk for superior retrieval relevance.
    """
    chunks: List[KnowledgeChunk] = []
    
    # Split by markdown headings (e.g. ## 1. Eligibility Criteria)
    section_pattern = r"(^#{1,3}\s+[^\n]+)"
    raw_sections = re.split(section_pattern, body, flags=re.MULTILINE)
    
    current_heading = provenance.title
    chunk_idx = 0
    
    for i in range(len(raw_sections)):
        part = raw_sections[i].strip()
        if not part:
            continue
        
        # Check if this part is a header
        if part.startswith("#"):
            current_heading = part.lstrip("#").strip()
            continue
        
        # It's content under current_heading
        paragraphs = [p.strip() for p in part.split("\n\n") if p.strip()]
        for p in paragraphs:
            # If paragraph fits within chunk_size, treat as one chunk
            if len(p) <= chunk_size:
                chunk_idx += 1
                combined_text = f"[{current_heading}] {p}"
                chunks.append(
                    KnowledgeChunk(
                        chunk_id=f"{slug}_chk_{chunk_idx:03d}",
                        document_slug=slug,
                        section_heading=current_heading,
                        text=combined_text,
                        provenance=provenance,
                    )
                )
            else:
                # Break large paragraph with sliding overlap
                words = p.split()
                current_words: List[str] = []
                current_len = 0
                
                for w in words:
                    current_words.append(w)
                    current_len += len(w) + 1
                    if current_len >= chunk_size:
                        chunk_idx += 1
                        sub_text = f"[{current_heading}] " + " ".join(current_words)
                        chunks.append(
                            KnowledgeChunk(
                                chunk_id=f"{slug}_chk_{chunk_idx:03d}",
                                document_slug=slug,
                                section_heading=current_heading,
                                text=sub_text,
                                provenance=provenance,
                            )
                        )
                        # Keep last few words for overlap
                        overlap_words = current_words[-max(1, chunk_overlap // 7):]
                        current_words = list(overlap_words)
                        current_len = sum(len(x) + 1 for x in current_words)
                
                if current_words:
                    chunk_idx += 1
                    sub_text = f"[{current_heading}] " + " ".join(current_words)
                    chunks.append(
                        KnowledgeChunk(
                            chunk_id=f"{slug}_chk_{chunk_idx:03d}",
                            document_slug=slug,
                            section_heading=current_heading,
                            text=sub_text,
                            provenance=provenance,
                        )
                    )
                    
    return chunks


def load_knowledge_base(docs_dir: Optional[Path] = None) -> List[KnowledgeChunk]:
    """Load all markdown files from documents directory and produce structured chunks."""
    if docs_dir is None:
        docs_dir = Path(__file__).resolve().parent.parent / "knowledge_base" / "documents"
        
    all_chunks: List[KnowledgeChunk] = []
    if not docs_dir.exists():
        return all_chunks
        
    for md_file in sorted(docs_dir.glob("*.md")):
        slug = md_file.stem
        raw_text = md_file.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(raw_text)
        
        prov = KnowledgeProvenance(
            title=meta.get("title", slug.replace("_", " ").title()),
            issuing_authority=meta.get("issuing_authority", "Government Authority"),
            source_url=meta.get("source_url", "https://india.gov.in"),
            publication_date=meta.get("publication_date", "2023-01-01"),
            last_verified_date=meta.get("last_verified_date", "2024-01-01"),
            version_status=meta.get("version_status", "Active"),
            page_number=int(meta.get("page_number", 1)),
        )
        
        doc_chunks = chunk_document_text(slug, body, prov)
        all_chunks.extend(doc_chunks)
        
    return all_chunks
