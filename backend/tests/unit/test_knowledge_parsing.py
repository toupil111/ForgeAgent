"""Knowledge text parsing, saved-object integrity and controlled local storage."""

import hashlib
from pathlib import Path

import pytest
from domain_services.knowledge import parse_text_document
from forgeagent_knowledge_worker.main import parse_claimed
from platform_services.files import LocalObjectStore


def test_text_chunks_are_stable_bounded_and_traceable() -> None:
    source = ("第一段。\n\n" + "A" * 1500 + "\n\n最后一段。\n").encode()
    parsed = parse_text_document(source)

    assert parsed.parser == "utf8_text_v1"
    assert [item.ordinal for item in parsed.chunks] == list(range(len(parsed.chunks)))
    decoded = source.decode()
    for item in parsed.chunks:
        assert 0 < len(item.content) <= 1200
        assert decoded[item.char_start : item.char_end] == item.content
        assert item.locator == {
            "kind": "characters",
            "start": item.char_start,
            "end": item.char_end,
        }


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (b"\xff", "KnowledgeTextEncodingInvalid"),
        (b"a\x00b", "KnowledgeTextContainsNull"),
        (b" \n", "KnowledgeDocumentEmpty"),
    ],
)
def test_invalid_text_is_rejected(content: bytes, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        parse_text_document(content)


def test_local_object_store_uses_opaque_relative_keys(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    store.put("tenant/document/version.md", b"knowledge")
    assert store.read("tenant/document/version.md") == b"knowledge"
    store.delete("tenant/document/version.md")
    with pytest.raises(FileNotFoundError):
        store.read("tenant/document/version.md")
    for key in ("../escape/file", "/absolute/file", "tenant/../file", "too/few"):
        with pytest.raises(ValueError, match="Invalid object key"):
            store.put(key, b"x")


@pytest.mark.asyncio
async def test_claimed_version_rejects_changed_saved_bytes(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    store.put("tenant/document/version.md", b"changed")
    job: dict[str, object] = {
        "object_key": "tenant/document/version.md",
        "extension": "md",
        "sha256": hashlib.sha256(b"original").hexdigest(),
        "original_filename": "manual.md",
    }

    with pytest.raises(ValueError, match="KnowledgeObjectDigestMismatch"):
        await parse_claimed(job, store, None)
