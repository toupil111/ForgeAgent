"""Deterministic knowledge parsing that does not depend on a model or storage."""

import hashlib
from dataclasses import dataclass

_MAX_CHUNK_CHARS = 1200


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    ordinal: int
    content: str
    char_start: int
    char_end: int
    content_sha256: str
    locator: dict[str, object]


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    parser: str
    chunks: tuple[KnowledgeChunk, ...]


def parse_text_document(content: bytes, *, parser: str = "utf8_text_v1") -> ParsedDocument:
    """Decode strict UTF-8 and split on paragraphs while preserving exact source ranges."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("KnowledgeTextEncodingInvalid") from exc
    if "\x00" in text:
        raise ValueError("KnowledgeTextContainsNull")
    chunks: list[KnowledgeChunk] = []
    cursor = 0
    while cursor < len(text):
        while cursor < len(text) and text[cursor].isspace():
            cursor += 1
        if cursor >= len(text):
            break
        hard_end = min(len(text), cursor + _MAX_CHUNK_CHARS)
        split = text.rfind("\n\n", cursor, hard_end + 1)
        if split <= cursor:
            split = text.rfind("\n", cursor, hard_end + 1)
        end = split if split > cursor else hard_end
        value = text[cursor:end].strip()
        if value:
            actual_start = text.find(value, cursor, end + 1)
            actual_end = actual_start + len(value)
            chunks.append(
                KnowledgeChunk(
                    ordinal=len(chunks),
                    content=value,
                    char_start=actual_start,
                    char_end=actual_end,
                    content_sha256=hashlib.sha256(value.encode()).hexdigest(),
                    locator={"kind": "characters", "start": actual_start, "end": actual_end},
                )
            )
        cursor = max(end, cursor + 1)
    if not chunks:
        raise ValueError("KnowledgeDocumentEmpty")
    return ParsedDocument(parser=parser, chunks=tuple(chunks))
