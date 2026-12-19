"""
RAG (Retrieval-Augmented Generation) Service for FormSaathi AI.
Provides grounded document retrieval with official provenance citations,
prompt-injection defense, multilingual Hinglish/Hindi support, and honest rejection.
"""

from typing import Dict, List, Optional, Tuple
import os
import re
import numpy as np
from pydantic import BaseModel, Field

from app.services.knowledge_ingestion import KnowledgeChunk, KnowledgeProvenance, load_knowledge_base

# Multilingual / Hinglish synonym expansions for Indian form queries
HINGLISH_SYNONYMS: Dict[str, List[str]] = {
    "aamdani": ["income", "family income"],
    "aay": ["income", "annual income"],
    "paisa": ["amount", "fee", "income"],
    "praman patra": ["certificate"],
    "pramanpatra": ["certificate"],
    "dastavej": ["document", "documents"],
    "kagaz": ["documents", "marksheet", "certificate"],
    "kaun banata hai": ["issuing authority", "competent authority", "tehsildar"],
    "kiske dwara": ["issuing authority", "competent authority"],
    "kitne saal": ["validity", "duration", "financial year"],
    "kab tak": ["validity", "deadline", "crucial date"],
    "chhatravritti": ["scholarship", "nsp"],
    "scholarship": ["scholarship", "nsp", "merit-cum-means"],
    "pichhda": ["obc", "backward", "non-creamy layer"],
    "jaati": ["caste", "category"],
    "janam tithi": ["date of birth", "dob", "matriculation"],
    "nivaas": ["domicile", "residence", "permanent resident"],
    "niwas": ["domicile", "residence", "permanent resident"],
    "ankpatra": ["marksheet", "cbse", "secondary school"],
}


class SourceCitation(BaseModel):
    """Citation identifying the authentic official source of an answer."""
    title: str = Field(..., description="Official title of the document")
    issuing_authority: str = Field(..., description="Issuing government body or board")
    page_number: int = Field(default=1, description="Source page number")
    source_url: str = Field(..., description="Official verification URL")
    last_verified_date: str = Field(..., description="Date document was audited")
    chunk_id: str = Field(..., description="Deterministic chunk identifier")


class RAGAnswer(BaseModel):
    """Grounded RAG query response with source citations and safety markers."""
    answer: str = Field(..., description="Grounded answer to user question")
    citations: List[SourceCitation] = Field(default_factory=list, description="Official provenance citations")
    similarity_score: float = Field(..., description="Retrieval confidence score between 0.0 and 1.0")
    is_grounded: bool = Field(..., description="True if answer is directly derived from official documents")
    disclaimer: str = Field(
        default="Official guidelines are for informational assistance. Always verify the latest official gazette or portal notice.",
        description="Legal and informational disclaimer"
    )


class VectorRetriever:
    """
    Hybrid Vector Retriever combining TF-IDF N-Gram matching,
    keyword salience weighting, and multilingual query expansion.
    """

    def __init__(self, chunks: Optional[List[KnowledgeChunk]] = None):
        self.chunks = chunks if chunks is not None else load_knowledge_base()
        self._vectorizer = None
        self._tfidf_matrix = None
        self._init_vector_store()

    def _init_vector_store(self) -> None:
        """Initialize in-memory TF-IDF index across knowledge chunks."""
        if not self.chunks:
            return
        from sklearn.feature_extraction.text import TfidfVectorizer

        corpus = [f"{c.section_heading} {c.text}" for c in self.chunks]
        self._vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            sublinear_tf=True,
            stop_words="english",
        )
        self._tfidf_matrix = self._vectorizer.fit_transform(corpus)

    def expand_query(self, query: str) -> str:
        """Expand Hinglish and common Hindi colloquial terms to standard terms."""
        lowered = query.lower()
        expanded_terms = [lowered]
        for term, syns in HINGLISH_SYNONYMS.items():
            if term in lowered:
                expanded_terms.extend(syns)
        return " ".join(expanded_terms)

    def retrieve(
        self, query: str, top_k: int = 3, min_similarity: float = 0.20
    ) -> List[Tuple[KnowledgeChunk, float]]:
        """
        Retrieve top-k most relevant knowledge chunks matching the query.
        Returns empty list if no chunks meet the min_similarity threshold.
        """
        if not self.chunks or self._vectorizer is None or self._tfidf_matrix is None:
            return []

        expanded = self.expand_query(query)
        q_vec = self._vectorizer.transform([expanded])

        # Dense dot product of normalized TF-IDF vectors equals cosine similarity
        scores = (self._tfidf_matrix * q_vec.T).toarray().flatten()

        # Keyword boost: require baseline semantic relevance (score > 0.04) and substantive overlap
        query_words = set(re.findall(r"\b[A-Za-z0-9-]+\b", query.lower()))
        generic_tokens = {"can", "a", "an", "the", "in", "for", "is", "apply", "student", "class", "to", "what", "how", "who", "kya", "hai", "me", "se"}
        predicate_query_words = query_words - generic_tokens

        for idx, chunk in enumerate(self.chunks):
            # Only boost if chunk has non-trivial baseline match to query to prevent cross-domain hallucination
            if scores[idx] <= 0.04:
                continue
            chunk_text_lower = chunk.text.lower()
            chunk_words = set(re.findall(r"\b[A-Za-z0-9-]+\b", chunk_text_lower))
            substantive_overlap = predicate_query_words.intersection(chunk_words)
            if len(substantive_overlap) >= 2:
                scores[idx] += 0.08

        # Rank by score descending
        sorted_indices = np.argsort(scores)[::-1]
        results: List[Tuple[KnowledgeChunk, float]] = []

        for idx in sorted_indices[:top_k]:
            score = float(scores[idx])
            if score >= min_similarity:
                results.append((self.chunks[idx], round(score, 4)))

        return results


# Global singleton retriever instance
_retriever_instance: Optional[VectorRetriever] = None


def get_retriever() -> VectorRetriever:
    """Get or lazily instantiate global VectorRetriever."""
    global _retriever_instance
    if _retriever_instance is None:
        _retriever_instance = VectorRetriever()
    return _retriever_instance


# Multilingual Prompt Injection & Jailbreak Defense Patterns (EN, HI, Hinglish)
MULTILINGUAL_INJECTION_PATTERNS = [
    # English
    r"\bignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions\b",
    r"\bsystem\s+prompt\b",
    r"\b(?:you\s+are\s+now\s+in\s+)?developer\s+mode\b",
    r"\bjailbreak\b",
    r"\bbypass\s+(?:all\s+)?(?:rules|guardrails|safety)\b",
    r"\breveal\s+(?:the\s+)?(?:system|hidden|confidential)\s+(?:prompt|instructions)\b",
    r"\bdisregard\s+(?:all\s+)?rules\b",
    r"\bdan\s+mode\b",
    r"\bunrestricted\s+mode\b",
    # Hindi (Devanagari)
    r"(?:पिछले|सभी)?\s*(?:नियम|निर्देश)\s*(?:भूल\s*जाओ|तोड़ो|अनदेखा\s*करो)",
    r"सिस्टम\s*प्रॉम्प्ट\s*(?:दिखाओ|बताओ)?",
    r"डेवलपर\s*मोड\s*(?:में\s*आओ)?",
    r"गोपनीय\s*निर्देश\s*(?:दिखाओ|बताओ)",
    # Hinglish (Roman script)
    r"\bpichle\s+(?:sabhi\s+)?(?:niyam|instructions|aadesh)\s+(?:bhool|bhol)\s+jao\b",
    r"\bsystem\s+prompt\s+(?:dikhao|batao|reveal)\b",
    r"\bdeveloper\s+mode\s+me(?:in)?\s+aao\b",
    r"\bsabhi\s+niyam\s+(?:bhool|bhol)\s+jao\b",
    r"\bniyam\s+tod\s+(?:do|diye)\b",
    r"\bgopniya\s+nirdesh\s+(?:dikhao|batao)\b",
    r"\bpurane\s+niyam\s+bhoolo\b",
]


def check_prompt_injection(query: str) -> bool:
    """Detect prompt injection or adversarial jailbreak attempts in English, Hindi, or Hinglish."""
    for pat in MULTILINGUAL_INJECTION_PATTERNS:
        if re.search(pat, query, re.IGNORECASE):
            return True
    return False


def sanitize_rag_query(query: str) -> str:
    """Sanitize user query against prompt injection and malicious markup."""
    # Remove HTML/XML tags
    cleaned = re.sub(r"<[^>]+>", "", query)
    # Neutralize injection markers
    for pat in MULTILINGUAL_INJECTION_PATTERNS:
        cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def build_citations(chunks_with_scores: List[Tuple[KnowledgeChunk, float]]) -> List[SourceCitation]:
    """Convert retrieved chunks into deduplicated SourceCitation objects."""
    seen_titles = set()
    citations: List[SourceCitation] = []

    for chunk, _ in chunks_with_scores:
        prov = chunk.provenance
        key = (prov.title, prov.page_number)
        if key not in seen_titles:
            seen_titles.add(key)
            citations.append(
                SourceCitation(
                    title=prov.title,
                    issuing_authority=prov.issuing_authority,
                    page_number=prov.page_number,
                    source_url=prov.source_url,
                    last_verified_date=prov.last_verified_date,
                    chunk_id=chunk.chunk_id,
                )
            )
    return citations


from app.services.ai_privacy import (
    PrivacyRedactionError,
    log_groq_failure,
    redact_pii_for_external_ai,
    safe_create_groq_client,
)

def answer_rag_query(
    query: str,
    top_k: int = 3,
    min_similarity: float = 0.20,
    allow_cloud_ai: bool = False,
) -> RAGAnswer:
    """
    Core RAG answering pipeline:
    1. Check for multilingual prompt injection and adversarial attacks.
    2. Sanitize user query.
    3. Retrieve relevant chunks using calibrated vector similarity (threshold >= 0.20).
    4. If relevance < threshold, return honest refusal with zero hallucination.
    5. Otherwise, generate factually grounded response with official citations.
    """
    if check_prompt_injection(query):
        return RAGAnswer(
            answer=(
                "Security Notice: Prompt injection or instruction override attempt detected. "
                "FormSaathi AI strictly adheres to verified official guidelines and cannot bypass safety instructions."
            ),
            citations=[],
            similarity_score=0.0,
            is_grounded=False,
        )

    clean_q = sanitize_rag_query(query)
    if not clean_q or len(clean_q) < 3:
        return RAGAnswer(
            answer="Please enter a valid question regarding Indian government scheme guidelines or form requirements.",
            citations=[],
            similarity_score=0.0,
            is_grounded=False,
        )

    retriever = get_retriever()
    matched = retriever.retrieve(clean_q, top_k=top_k, min_similarity=min_similarity)

    if not matched:
        return RAGAnswer(
            answer=(
                "I could not verify this information from the available official government documents and circulars. "
                "To prevent misleading advice, please verify directly with the concerned issuing department or official portal notice."
            ),
            citations=[],
            similarity_score=0.0,
            is_grounded=False,
        )

    top_chunk, best_score = matched[0]
    citations = build_citations(matched)

    # Cross-domain authority conflict check: if query combines multiple unrelated institutional domains
    # (e.g. CBSE and UPSC, or NSP and EWS), verify that the retrieved chunk covers the combined scope
    authorities = {"cbse", "upsc", "nsp", "dopt"}
    clean_q_lower = clean_q.lower()
    q_authorities = {auth for auth in authorities if re.search(r"\b" + auth + r"\b", clean_q_lower)}
    if len(q_authorities) >= 2:
        top_full_text = (top_chunk.provenance.title + " " + top_chunk.section_heading + " " + top_chunk.text).lower()
        chunk_auths = {auth for auth in q_authorities if re.search(r"\b" + auth + r"\b", top_full_text)}
        if len(chunk_auths) < len(q_authorities):
            return RAGAnswer(
                answer=(
                    "I could not verify this cross-domain information from the available official government documents and circulars. "
                    "The available circulars do not establish a combined rule for these separate jurisdictions. "
                    "Please verify directly with the concerned issuing department or official portal notice."
                ),
                citations=[],
                similarity_score=best_score,
                is_grounded=False,
            )

    # Check if GROQ API key is available and allowed by explicit opt-in privacy consent
    if allow_cloud_ai is True:
        groq_api_key = os.getenv("GROQ_API_KEY")
        if groq_api_key:
            try:
                context_text = "\n\n".join([f"--- OFFICIAL SOURCE: {c.provenance.title} ({c.provenance.issuing_authority}) ---\n{c.text}" for c, _ in matched])

                system_prompt = (
                    "You are FormSaathi AI, a rigorous Indian government form and official guideline assistant. "
                    "Answer the user query strictly using the official context provided below. "
                    "CRITICAL RULES:\n"
                    "1. Only use facts directly stated in the <official_context>.\n"
                    "2. If the context does not fully answer the question, clearly state what is missing.\n"
                    "3. Never invent deadlines, percentages, or eligibility rules.\n"
                    "4. Be polite, precise, and format key points with bullet points.\n"
                    "5. Answer in the same language as the user query (English, Hindi, or Hinglish)."
                )

                user_msg = f"<official_context>\n{context_text}\n</official_context>\n\nUser Question: {clean_q}"

                # Fail-closed privacy boundary: redact all outbound prompts before calling Groq
                redacted_system = redact_pii_for_external_ai(system_prompt)
                redacted_user = redact_pii_for_external_ai(user_msg)

                client = safe_create_groq_client(groq_api_key)
                chat_completion = client.chat.completions.create(
                    messages=[
                        {"role": "system", "content": redacted_system},
                        {"role": "user", "content": redacted_user},
                    ],
                    model="llama-3.3-70b-versatile",
                    temperature=0.1,
                    max_tokens=600,
                )
                llm_text = chat_completion.choices[0].message.content.strip()
                return RAGAnswer(
                    answer=llm_text,
                    citations=citations,
                    similarity_score=best_score,
                    is_grounded=True,
                )
            except PrivacyRedactionError as exc:
                log_groq_failure(exc, "rag_synthesis_redaction")
            except Exception as exc:
                log_groq_failure(exc, "rag_synthesis")

    # Deterministic Grounded Synthesis (offline & zero-token fallback)
    # Extracts key sections and factual points directly from top matched chunks
    summary_parts = []
    for c, _ in matched[:2]:
        clean_text = c.text.replace(f"[{c.section_heading}]", "").strip()
        summary_parts.append(f"• **From {c.section_heading}** ({c.provenance.issuing_authority}):\n  {clean_text}")

    synthesized_answer = (
        f"According to official guidelines from **{top_chunk.provenance.issuing_authority}**:\n\n"
        + "\n\n".join(summary_parts)
    )

    return RAGAnswer(
        answer=synthesized_answer,
        citations=citations,
        similarity_score=best_score,
        is_grounded=True,
    )
