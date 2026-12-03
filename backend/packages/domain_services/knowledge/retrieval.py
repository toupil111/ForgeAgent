"""Deterministic lexical retrieval and citation formatting for knowledge chunks."""

import re
import unicodedata
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

_ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_-]{1,63}")
_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")


class KnowledgeSearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=200)
    limit: int = Field(default=3, ge=1, le=5)


@dataclass(frozen=True, slots=True)
class KnowledgeCandidate:
    document_id: str
    document_title: str
    version_id: str
    version_number: int
    original_filename: str
    chunk_ordinal: int
    content: str
    char_start: int
    char_end: int
    content_sha256: str


@dataclass(frozen=True, slots=True)
class KnowledgeSearchHit(KnowledgeCandidate):
    score: int

    def citation(self, index: int) -> dict[str, object]:
        return {
            "citation_id": f"K{index}",
            "document_id": self.document_id,
            "document_title": self.document_title,
            "version_id": self.version_id,
            "version_number": self.version_number,
            "original_filename": self.original_filename,
            "chunk_ordinal": self.chunk_ordinal,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "content_sha256": self.content_sha256,
            "content": self.content,
            "score": self.score,
        }


def normalize_query(value: str) -> str:
    """Normalize without expanding the query into SQL or model-controlled syntax."""
    normalized = " ".join(unicodedata.normalize("NFKC", value).lower().split())
    if not 2 <= len(normalized) <= 200:
        raise ValueError("KnowledgeQueryLengthInvalid")
    return normalized


def lexical_terms(value: str) -> frozenset[str]:
    """Use ASCII words and CJK bigrams as a reproducible multilingual baseline."""
    normalized = " ".join(unicodedata.normalize("NFKC", value).lower().split())
    terms = set(_ASCII_WORD.findall(normalized))
    for run in _CJK_RUN.findall(normalized):
        if len(run) == 1:
            terms.add(run)
        else:
            terms.update(run[index : index + 2] for index in range(len(run) - 1))
    return frozenset(terms)


def rank_candidates(
    query: str, candidates: list[KnowledgeCandidate], *, limit: int = 5
) -> list[KnowledgeSearchHit]:
    """Score overlap deterministically; zero-evidence candidates are excluded."""
    if not 1 <= limit <= 10:
        raise ValueError("KnowledgeResultLimitInvalid")
    query_text = normalize_query(query)
    query_terms = lexical_terms(query_text)
    ranked: list[KnowledgeSearchHit] = []
    for candidate in candidates:
        content_text = unicodedata.normalize("NFKC", candidate.content).lower()
        overlap = query_terms.intersection(lexical_terms(content_text))
        if not overlap:
            continue
        score = sum(len(term) for term in overlap) * 10
        if query_text in content_text:
            score += 100 + len(query_text)
        ranked.append(
            KnowledgeSearchHit(
                document_id=candidate.document_id,
                document_title=candidate.document_title,
                version_id=candidate.version_id,
                version_number=candidate.version_number,
                original_filename=candidate.original_filename,
                chunk_ordinal=candidate.chunk_ordinal,
                content=candidate.content,
                char_start=candidate.char_start,
                char_end=candidate.char_end,
                content_sha256=candidate.content_sha256,
                score=score,
            )
        )
    ranked.sort(
        key=lambda item: (
            -item.score,
            item.document_title,
            -item.version_number,
            item.chunk_ordinal,
            item.document_id,
        )
    )
    return ranked[:limit]


def format_cited_answer(query: str, hits: list[KnowledgeSearchHit]) -> str:
    """Produce delivery text from evidence, never from model-authored facts."""
    normalized = normalize_query(query)
    if not hits:
        return f"没有找到能够回答“{normalized}”的租户知识片段；本次不生成推测性答案。"
    lines = [f"根据当前租户知识库，找到与“{normalized}”相关的证据："]
    for index, hit in enumerate(hits, start=1):
        excerpt = " ".join(hit.content.split())
        lines.append(
            f"[K{index}] {excerpt}\n"
            f"来源：{hit.document_title} · V{hit.version_number} · 片段 {hit.chunk_ordinal + 1}"
        )
    lines.append("以上内容是词法检索证据摘录，不代表已完成语义归纳或事实外推。")
    return "\n\n".join(lines)
