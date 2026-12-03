"""Evaluate the deterministic M7.4 lexical retrieval and citation baseline.

This does not evaluate semantic RAG, embeddings, a live model, or tenant SQL
isolation. PostgreSQL integration tests own the tenant and version boundaries.
"""

import hashlib
from pathlib import Path

from domain_services.knowledge import (
    KnowledgeCandidate,
    format_cited_answer,
    rank_candidates,
)
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class CandidateCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    title: str
    content: str
    ordinal: int = Field(ge=0)


class GoldenCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    query: str
    limit: int = Field(ge=1, le=5)
    candidates: list[CandidateCase]
    expected_ids: list[str]
    expected_answer_contains: list[str]


def _candidate(item: CandidateCase) -> KnowledgeCandidate:
    digest = hashlib.sha256(item.content.encode()).hexdigest()
    return KnowledgeCandidate(
        document_id=item.id,
        document_title=item.title,
        version_id=f"{item.id}-version-1",
        version_number=1,
        original_filename=f"{item.id}.md",
        chunk_ordinal=item.ordinal,
        content=item.content,
        char_start=0,
        char_end=len(item.content),
        content_sha256=digest,
    )


def _evaluate(case: GoldenCase) -> list[str]:
    hits = rank_candidates(
        case.query, [_candidate(item) for item in case.candidates], limit=case.limit
    )
    errors: list[str] = []
    actual_ids = [item.document_id for item in hits]
    if actual_ids != case.expected_ids:
        errors.append(f"ranked ids {actual_ids!r} != {case.expected_ids!r}")
    answer = format_cited_answer(case.query, hits)
    for fragment in case.expected_answer_contains:
        if fragment not in answer:
            errors.append(f"answer missing {fragment!r}")
    return errors


def main() -> int:
    path = Path(__file__).parent / "datasets" / "m7_knowledge_retrieval.json"
    cases = TypeAdapter(list[GoldenCase]).validate_json(path.read_bytes())
    failures = 0
    for case in cases:
        errors = _evaluate(case)
        if errors:
            failures += 1
            print(f"FAIL {case.id}: {'; '.join(errors)}")
        else:
            print(f"PASS {case.id}: lexical ranking and cited answer match")
    print(
        f"M7.4 deterministic knowledge evaluation: {len(cases) - failures}/{len(cases)} passed"
    )
    print(
        "Scope: lexical ranking/citations only; no semantic RAG or live-model quality claim."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
