"""Deterministic lexical ranking, citation formatting and evidence enforcement."""

import hashlib
from collections.abc import Mapping

import pytest
from domain_services.knowledge import KnowledgeCandidate, format_cited_answer, rank_candidates
from forgeagent_worker.knowledge_evidence import KnowledgeEvidenceError, KnowledgeEvidencePolicy
from forgeagent_worker.knowledge_queries import parse_knowledge_query
from forgeagent_worker.main import _build_loop
from harness_core.application.model_binding import ModelBinding
from harness_core.application.ports import FinalAnswer, ToolCall, ToolObservation
from harness_core.infrastructure.llm import ModelSettings


def candidate(
    content: str, *, document: str = "安全规程", version: int = 1, ordinal: int = 0
) -> KnowledgeCandidate:
    return KnowledgeCandidate(
        document_id=f"document-{document}",
        document_title=document,
        version_id=f"version-{version}",
        version_number=version,
        original_filename="sop.md",
        chunk_ordinal=ordinal,
        content=content,
        char_start=ordinal * 100,
        char_end=ordinal * 100 + len(content),
        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


def test_lexical_ranking_is_bounded_stable_and_excludes_zero_evidence() -> None:
    hits = rank_candidates(
        "安全停机步骤",
        [
            candidate("安全停机步骤：先切断电源，再确认设备停止。", ordinal=1),
            candidate("安全停机前需要通知班组。", ordinal=0),
            candidate("食堂每日开放时间。", document="食堂制度"),
        ],
        limit=2,
    )

    assert [item.chunk_ordinal for item in hits] == [1, 0]
    assert all(item.score > 0 for item in hits)
    assert "[K1]" in format_cited_answer("安全停机步骤", hits)
    assert "食堂" not in format_cited_answer("安全停机步骤", hits)


def test_no_evidence_answer_refuses_to_guess() -> None:
    answer = format_cited_answer("不存在的问题", [])
    assert "没有找到" in answer
    assert "不生成推测性答案" in answer


def test_fixed_command_parser_rejects_free_text_and_empty_query() -> None:
    assert parse_knowledge_query("知识查询 安全停机步骤") == "安全停机步骤"
    assert parse_knowledge_query("请查询安全停机步骤") is None
    assert parse_knowledge_query("知识查询 A") is None


def observation(query: str = "安全停机步骤") -> ToolObservation:
    hit = rank_candidates(query, [candidate(f"{query}：切断电源。")])[0]
    return ToolObservation(
        name="knowledge_search",
        arguments={"query": query, "limit": 3},
        result={
            "query": query,
            "retrieval": "lexical_v1",
            "citations": [hit.citation(1)],
        },
    )


def test_evidence_policy_ignores_model_claim_and_uses_saved_citation() -> None:
    checked = KnowledgeEvidencePolicy().apply(
        "知识查询 安全停机步骤",
        FinalAnswer("模型声称可以直接启动设备。"),
        [observation()],
    )
    assert "切断电源" in checked.text
    assert "直接启动设备" not in checked.text
    assert "[K1]" in checked.text


@pytest.mark.parametrize("observations", [[], [observation("其他问题")]])
def test_missing_or_wrong_query_evidence_fails_closed(
    observations: list[ToolObservation],
) -> None:
    with pytest.raises(KnowledgeEvidenceError):
        KnowledgeEvidencePolicy().apply(
            "知识查询 安全停机步骤", FinalAnswer("unsupported"), observations
        )


def test_forged_citation_sequence_is_rejected() -> None:
    forged = observation()
    result = dict(forged.result)
    raw_citations = result["citations"]
    assert isinstance(raw_citations, list)
    citations = [dict(item) for item in raw_citations]
    citations[0]["citation_id"] = "K2"
    result["citations"] = citations
    with pytest.raises(KnowledgeEvidenceError, match="sequence"):
        KnowledgeEvidencePolicy().apply(
            "知识查询 安全停机步骤",
            FinalAnswer("unsupported"),
            [ToolObservation(forged.name, result, forged.arguments)],
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("content", "篡改后的内容", "hash"),
        ("char_end", 0, "invalid"),
    ],
)
def test_forged_citation_content_or_range_is_rejected(
    field: str, value: object, message: str
) -> None:
    forged = observation()
    result = dict(forged.result)
    raw_citations = result["citations"]
    assert isinstance(raw_citations, list)
    citation = dict(raw_citations[0])
    citation[field] = value
    result["citations"] = [citation]

    with pytest.raises(KnowledgeEvidenceError, match=message):
        KnowledgeEvidencePolicy().apply(
            "知识查询 安全停机步骤",
            FinalAnswer("unsupported"),
            [ToolObservation(forged.name, result, forged.arguments)],
        )


def test_multiple_knowledge_snapshots_are_rejected_as_ambiguous() -> None:
    saved = observation()
    with pytest.raises(KnowledgeEvidenceError, match="ambiguous"):
        KnowledgeEvidencePolicy().apply(
            "知识查询 安全停机步骤",
            FinalAnswer("unsupported"),
            [saved, saved],
        )


class MemoryStore:
    def __init__(self) -> None:
        self.status = "queued"
        self.result: str | None = None
        self.steps: list[tuple[int, str, str, Mapping[str, object]]] = []

    async def claim(self, run_id: str) -> bool:
        del run_id
        if self.status != "queued":
            return False
        self.status = "running"
        return True

    async def is_cancelled(self, run_id: str) -> bool:
        del run_id
        return self.status == "cancelled"

    async def append_event(self, run_id: str, kind: str, payload: Mapping[str, object]) -> None:
        del run_id, kind, payload

    async def record_step(
        self,
        run_id: str,
        sequence: int,
        kind: str,
        status: str,
        payload: Mapping[str, object],
    ) -> None:
        del run_id
        self.steps.append((sequence, kind, status, payload))

    async def finish(self, run_id: str, status: str, result: str | None = None) -> bool:
        del run_id
        self.status = status
        self.result = result
        return True


class KnowledgeStore:
    def __init__(self) -> None:
        self.calls = 0
        self.user_ids: list[str | None] = []

    async def search(
        self,
        tenant_id: str,
        query: str,
        *,
        limit: int = 5,
        user_id: str | None = None,
    ) -> list[object]:
        self.calls += 1
        self.user_ids.append(user_id)
        assert tenant_id == "tenant-1"
        return rank_candidates(query, [candidate(f"{query}：切断电源。")], limit=limit)


class ScriptedKnowledgeModel:
    def __init__(self, first: ToolCall | None) -> None:
        self.first = first
        self.calls = 0

    async def decide(
        self, prompt: str, observations: list[ToolObservation], *, context: object = None
    ) -> ToolCall | FinalAnswer:
        del prompt, context
        self.calls += 1
        if not observations and self.first is not None:
            return self.first
        return FinalAnswer("模型编造：无需停机，可以继续运行。")


def knowledge_loop(store: MemoryStore, knowledge: KnowledgeStore, first: ToolCall | None):
    binding = ModelBinding.requested("deepseek-flash")
    settings = ModelSettings(
        _env_file=None,
        model_provider="deepseek",
        model_name="deepseek-flash",
        deepseek_api_key="test-only-secret-key",
    )
    loop = _build_loop(  # type: ignore[arg-type]
        store,
        settings,
        binding,
        knowledge_store=knowledge,  # type: ignore[arg-type]
        tenant_id="tenant-1",
        user_id="user-1",
    )
    model = ScriptedKnowledgeModel(first)
    loop.model = model
    return loop, model


@pytest.mark.asyncio
async def test_external_knowledge_answer_requires_tool_and_replays_saved_snapshot() -> None:
    store = MemoryStore()
    knowledge = KnowledgeStore()
    loop, model = knowledge_loop(
        store, knowledge, ToolCall("knowledge_search", {"query": "安全停机步骤", "limit": 3})
    )

    answer = await loop.run("run-knowledge", "知识查询 安全停机步骤")

    assert store.status == "completed"
    assert isinstance(answer, str) and "切断电源" in answer and "继续运行" not in answer
    saved = [
        {"sequence": sequence, "kind": kind, "status": status, "payload": payload}
        for sequence, kind, status, payload in store.steps
    ]
    assert knowledge.calls == 1
    assert knowledge.user_ids == ["user-1"]
    store.status = "running"
    replayed = await loop.run(
        "run-knowledge", "知识查询 安全停机步骤", claimed=True, previous_steps=saved
    )

    assert replayed == answer
    assert knowledge.calls == 1
    assert model.calls == 2


@pytest.mark.asyncio
async def test_external_knowledge_direct_answer_fails_closed() -> None:
    store = MemoryStore()
    loop, model = knowledge_loop(store, KnowledgeStore(), None)

    answer = await loop.run("run-no-evidence", "知识查询 安全停机步骤")

    assert answer is None
    assert store.status == "failed"
    assert "继续运行" not in str(store.result)
    assert model.calls == 1
