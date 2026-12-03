"""Knowledge document parsing contracts and deterministic text chunking."""

from domain_services.knowledge.parsing import KnowledgeChunk, ParsedDocument, parse_text_document
from domain_services.knowledge.retrieval import (
    KnowledgeCandidate,
    KnowledgeSearchArguments,
    KnowledgeSearchHit,
    format_cited_answer,
    lexical_terms,
    normalize_query,
    rank_candidates,
)

__all__ = [
    "KnowledgeCandidate",
    "KnowledgeSearchArguments",
    "KnowledgeChunk",
    "KnowledgeSearchHit",
    "ParsedDocument",
    "format_cited_answer",
    "lexical_terms",
    "normalize_query",
    "parse_text_document",
    "rank_candidates",
]
