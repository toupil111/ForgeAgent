"""Fixed knowledge commands must deliver only validated Tool citations."""

import hashlib
from collections.abc import Sequence

from domain_services.knowledge import (
    KnowledgeSearchArguments,
    KnowledgeSearchHit,
    format_cited_answer,
    normalize_query,
)
from harness_core.application.ports import ConversationContext, FinalAnswer, ToolObservation
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from forgeagent_worker.knowledge_queries import parse_knowledge_query


class KnowledgeEvidenceError(ValueError):
    """The fixed command lacks a matching, structurally valid retrieval snapshot."""


class CitationSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_id: str = Field(pattern=r"^K[1-5]$")
    document_id: str = Field(min_length=1, max_length=100)
    document_title: str = Field(min_length=1, max_length=200)
    version_id: str = Field(min_length=1, max_length=100)
    version_number: int = Field(ge=1)
    original_filename: str = Field(min_length=1, max_length=255)
    chunk_ordinal: int = Field(ge=0)
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content: str = Field(min_length=1, max_length=2000)
    score: int = Field(gt=0)


class KnowledgeResultSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=200)
    retrieval: str = Field(pattern=r"^lexical_v1$")
    citations: list[CitationSnapshot] = Field(max_length=5)


class KnowledgeEvidencePolicy:
    def apply(
        self,
        prompt: str,
        answer: FinalAnswer,
        observations: Sequence[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> FinalAnswer:
        del context
        query = parse_knowledge_query(prompt)
        if query is None:
            return answer
        snapshot = self._snapshot(query, observations)
        hits = [
            KnowledgeSearchHit(
                document_id=item.document_id,
                document_title=item.document_title,
                version_id=item.version_id,
                version_number=item.version_number,
                original_filename=item.original_filename,
                chunk_ordinal=item.chunk_ordinal,
                content=item.content,
                char_start=item.char_start,
                char_end=item.char_end,
                content_sha256=item.content_sha256,
                score=item.score,
            )
            for item in snapshot.citations
        ]
        return FinalAnswer(format_cited_answer(snapshot.query, hits))

    @staticmethod
    def _snapshot(query: str, observations: Sequence[ToolObservation]) -> KnowledgeResultSnapshot:
        normalized = normalize_query(query)
        candidates = [item for item in observations if item.name == "knowledge_search"]
        if len(candidates) != 1:
            message = (
                "Matching knowledge retrieval evidence is missing"
                if not candidates
                else "Knowledge retrieval evidence is ambiguous"
            )
            raise KnowledgeEvidenceError(message)
        observation = candidates[0]
        if observation.arguments is None:
            raise KnowledgeEvidenceError("Knowledge retrieval arguments are missing")
        try:
            arguments = KnowledgeSearchArguments.model_validate(observation.arguments)
            snapshot = KnowledgeResultSnapshot.model_validate(observation.result)
        except ValidationError as exc:
            raise KnowledgeEvidenceError("Knowledge retrieval evidence is invalid") from exc
        if (
            normalize_query(arguments.query) != normalized
            or normalize_query(snapshot.query) != normalized
        ):
            raise KnowledgeEvidenceError("Knowledge retrieval query does not match")
        expected_ids = [f"K{index}" for index in range(1, len(snapshot.citations) + 1)]
        if [item.citation_id for item in snapshot.citations] != expected_ids:
            raise KnowledgeEvidenceError("Knowledge citation sequence is invalid")
        identities: set[tuple[str, str, int]] = set()
        for item in snapshot.citations:
            identity = (item.document_id, item.version_id, item.chunk_ordinal)
            if identity in identities:
                raise KnowledgeEvidenceError("Knowledge citation is duplicated")
            identities.add(identity)
            if item.char_end <= item.char_start:
                raise KnowledgeEvidenceError("Knowledge citation range is invalid")
            digest = hashlib.sha256(item.content.encode()).hexdigest()
            if digest != item.content_sha256:
                raise KnowledgeEvidenceError("Knowledge citation content hash is invalid")
        return snapshot
