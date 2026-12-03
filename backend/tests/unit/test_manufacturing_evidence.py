"""外部模型制造回答只使用同轮工具证据；测试不连接模型供应商。"""

from collections.abc import Mapping

import pytest
from forgeagent_worker.main import _build_loop, _needs_approval, _process_claimed_run
from harness_core.application.model_binding import ModelBinding
from harness_core.application.ports import (
    ContextTurn,
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)
from harness_core.infrastructure.llm import ModelSettings

_FAKE_KEY = "test-only-secret-key"
_EXTERNAL = ModelBinding.requested("deepseek-flash")
_SETTINGS = ModelSettings(_env_file=None, model_provider="deepseek", deepseek_api_key=_FAKE_KEY)


class MemoryStore:
    def __init__(self) -> None:
        self.status = "queued"
        self.result: str | None = None
        self.steps: list[tuple[int, str, str, Mapping[str, object]]] = []

    async def claim(self, run_id: str) -> bool:
        if self.status != "queued":
            return False
        self.status = "running"
        return True

    async def is_cancelled(self, run_id: str) -> bool:
        return self.status == "cancelled"

    async def append_event(self, run_id: str, kind: str, payload: Mapping[str, object]) -> None:
        pass

    async def record_step(
        self,
        run_id: str,
        sequence: int,
        kind: str,
        status: str,
        payload: Mapping[str, object],
    ) -> None:
        self.steps.append((sequence, kind, status, payload))

    async def finish(self, run_id: str, status: str, result: str | None = None) -> bool:
        self.status = status
        self.result = result
        return True

    async def get(self, run_id: str) -> dict[str, object]:
        return {"status": self.status}


class ScriptedModel:
    """只控制模型决策；工具仍由 Worker 注册的真实模拟服务执行。"""

    def __init__(self, first: ToolCall | None, answer_text: str) -> None:
        self.first = first
        self.answer_text = answer_text
        self.calls = 0

    async def decide(
        self,
        prompt: str,
        observations: list[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> ToolCall | FinalAnswer:
        self.calls += 1
        if not observations and self.first is not None:
            return self.first
        return FinalAnswer(self.answer_text)


def external_loop(
    store: MemoryStore,
    first: ToolCall | None,
    answer_text: str = "模型自报产量 999999，可信度很高",
):
    loop = _build_loop(store, _SETTINGS, _EXTERNAL)  # type: ignore[arg-type]
    model = ScriptedModel(first, answer_text)
    loop.model = model
    return loop, model


@pytest.mark.asyncio
async def test_external_direct_manufacturing_answer_fails_without_completed_tool() -> None:
    store = MemoryStore()
    loop, _ = external_loop(store, None)

    answer = await loop.run("run-direct", "生产日报 2026-12-01 A")

    assert answer is None
    assert store.status == "failed"
    assert store.result != "模型自报产量 999999，可信度很高"
    assert not any(kind == "model" and status == "completed" for _, kind, status, _ in store.steps)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first",
    [
        ToolCall("echo", {"text": "生产日报 2026-12-01 A"}),
        ToolCall("production_daily_kpis", {"production_date": "2026-12-02", "line_id": "A"}),
        ToolCall("production_daily_kpis", {"production_date": "2026-12-01", "line_id": "B"}),
    ],
)
async def test_external_answer_rejects_wrong_tool_date_or_line(first: ToolCall) -> None:
    store = MemoryStore()
    loop, _ = external_loop(store, first)

    answer = await loop.run("run-wrong-evidence", "生产日报 2026-12-01 A")

    assert answer is None
    assert store.status == "failed"
    assert [kind for _, kind, status, _ in store.steps if status == "completed"] == ["tool"]
    assert "999999" not in str(store.result)


@pytest.mark.asyncio
async def test_external_daily_answer_uses_tool_snapshot_instead_of_model_numbers() -> None:
    store = MemoryStore()
    loop, _ = external_loop(
        store,
        ToolCall("production_daily_kpis", {"production_date": "2026-12-01", "line_id": "A"}),
    )

    answer = await loop.run("run-daily", "生产日报 2026-12-01 A")

    assert store.status == "completed"
    assert answer == store.result == store.steps[-1][3]["answer"]
    assert isinstance(answer, str)
    assert "实际产量 170" in answer
    assert "94.44%" in answer
    assert "999999" not in answer


@pytest.mark.asyncio
async def test_external_daily_no_data_uses_completed_negative_tool_result() -> None:
    store = MemoryStore()
    loop, _ = external_loop(
        store,
        ToolCall("production_daily_kpis", {"production_date": "2026-12-02", "line_id": "A"}),
    )

    answer = await loop.run("run-no-data", "生产日报 2026-12-02 A")

    assert store.status == "completed"
    assert isinstance(answer, str)
    assert "没有生产记录" in answer
    assert "999999" not in answer


@pytest.mark.asyncio
async def test_external_yesterday_followup_uses_selected_previous_command_scope() -> None:
    context = ConversationContext(
        session_id="session-1",
        turns=(
            ContextTurn(
                "session-1", "previous-run", 1, "completed", "生产日报 2026-12-02 A", "已完成"
            ),
        ),
        used_chars=30,
        omitted_turns=0,
    )
    store = MemoryStore()
    loop, _ = external_loop(
        store,
        ToolCall("production_daily_kpis", {"production_date": "2026-12-01", "line_id": "A"}),
    )

    answer = await loop.run("run-followup", "那昨天呢？", context=context)

    assert store.status == "completed"
    assert isinstance(answer, str)
    assert "2026-12-01 A 产线" in answer
    assert "实际产量 170" in answer
    assert "999999" not in answer


@pytest.mark.asyncio
async def test_external_analysis_answer_keeps_approval_and_replays_same_snapshot() -> None:
    store = MemoryStore()
    loop, model = external_loop(
        store,
        ToolCall(
            "manufacturing_daily_analysis",
            {"production_date": "2026-12-01", "line_id": "A"},
        ),
    )

    answer = await loop.run(
        "run-analysis", "生产分析 2026-12-01 A", defer_completion=_needs_approval
    )

    assert store.status == "running"
    assert isinstance(answer, str)
    assert "实际 170" in answer
    assert "缺陷 9" in answer
    assert "999999" not in answer
    snapshot = store.steps[0][3]["result"]
    assert isinstance(snapshot, Mapping)
    assert _needs_approval([ToolObservation(name="manufacturing_daily_analysis", result=snapshot)])
    saved = [
        {"sequence": sequence, "kind": kind, "status": status, "payload": payload}
        for sequence, kind, status, payload in store.steps
    ]
    tool = loop.tools.get("manufacturing_daily_analysis")
    assert tool is not None

    async def no_second_execution(arguments: object) -> Mapping[str, object]:
        raise AssertionError("A saved tool result must not be executed again")

    tool.execute = no_second_execution  # type: ignore[method-assign,assignment]
    replayed = await loop.run(
        "run-analysis",
        "生产分析 2026-12-01 A",
        claimed=True,
        previous_steps=saved,
        defer_completion=_needs_approval,
    )

    assert replayed == answer
    assert store.status == "running"
    assert len(store.steps) == 2
    assert model.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("first_date", ["2026-12-01", "2026-12-02"])
async def test_external_analysis_rejects_multiple_analysis_tool_results(first_date: str) -> None:
    """两份分析快照会让审批草稿与 Excel 选择歧义，必须停止交付。"""

    class TwoAnalysisModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            if not observations:
                return ToolCall(
                    "manufacturing_daily_analysis",
                    {"production_date": first_date, "line_id": "A"},
                )
            if len(observations) == 1:
                return ToolCall(
                    "manufacturing_daily_analysis",
                    {"production_date": "2026-12-01", "line_id": "A"},
                )
            return FinalAnswer("模型自报分析已经完成")

    store = MemoryStore()
    loop, _ = external_loop(store, None)
    loop.model = TwoAnalysisModel()

    answer = await loop.run(
        "run-ambiguous-analysis", "生产分析 2026-12-01 A", defer_completion=_needs_approval
    )

    assert answer is None
    assert store.status == "failed"
    assert [kind for _, kind, status, _ in store.steps if status == "completed"] == [
        "tool",
        "tool",
    ]
    assert store.result != "模型自报分析已经完成"


@pytest.mark.asyncio
async def test_external_replay_rejects_historical_answer_without_matching_evidence() -> None:
    store = MemoryStore()
    store.status = "running"
    loop, model = external_loop(store, None)
    saved = [
        {
            "sequence": 1,
            "kind": "model",
            "status": "completed",
            "payload": {"answer": "模型自报产量 999999"},
        }
    ]

    answer = await loop.run(
        "run-replay", "生产日报 2026-12-01 A", claimed=True, previous_steps=saved
    )

    assert answer is None
    assert store.status == "failed"
    assert "999999" not in str(store.result)
    assert store.steps == []
    assert model.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_result",
    [
        {"date": "2026-12-01", "line_id": "A", "found": True},
        {"date": "2026-12-02", "line_id": "A", "found": False, "metrics": None},
        {"date": "2026-12-01", "line_id": "B", "found": False, "metrics": None},
    ],
)
async def test_external_replay_rejects_corrupted_or_mismatched_snapshot(
    bad_result: dict[str, object],
) -> None:
    store = MemoryStore()
    store.status = "running"
    loop, model = external_loop(store, None)
    saved = [
        {
            "sequence": 1,
            "kind": "tool",
            "status": "completed",
            "payload": {
                "name": "production_daily_kpis",
                "arguments": {"production_date": "2026-12-01", "line_id": "A"},
                "result": bad_result,
            },
        }
    ]

    answer = await loop.run(
        "run-corrupt", "生产日报 2026-12-01 A", claimed=True, previous_steps=saved
    )

    assert answer is None
    assert store.status == "failed"
    assert "999999" not in str(store.result)
    assert not any(kind == "model" and status == "completed" for _, kind, status, _ in store.steps)
    assert model.calls == 1


@pytest.mark.asyncio
async def test_daily_run_rejects_unrelated_analysis_result_before_completion() -> None:
    """有数据的分析快照不能借日报终答绕过审批并成为可下载报告。"""

    class AnalysisThenDailyModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            if not observations:
                return ToolCall(
                    "manufacturing_daily_analysis",
                    {"production_date": "2026-12-01", "line_id": "A"},
                )
            if len(observations) == 1:
                return ToolCall(
                    "production_daily_kpis",
                    {"production_date": "2026-12-01", "line_id": "A"},
                )
            return FinalAnswer("模型声称日报可以直接下载报告")

    store = MemoryStore()
    loop, _ = external_loop(store, None)
    loop.model = AnalysisThenDailyModel()

    answer = await loop.run(
        "run-daily-extra-analysis", "生产日报 2026-12-01 A", defer_completion=_needs_approval
    )

    assert answer is None
    assert store.status == "failed"
    assert [kind for _, kind, status, _ in store.steps if status == "completed"] == [
        "tool",
        "tool",
    ]
    assert store.result != "模型声称日报可以直接下载报告"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prompt", "tool_name", "result"),
    [
        (
            "生产日报 2026-12-02",
            "production_daily_kpis",
            {"date": "2026-12-02", "found": False, "metrics": None},
        ),
        (
            "生产分析 2026-12-02",
            "manufacturing_daily_analysis",
            {
                "date": "2026-12-02",
                "found": False,
                "production": None,
                "quality": None,
                "equipment": None,
                "issues": [],
            },
        ),
    ],
)
async def test_unscoped_command_rejects_result_missing_line_id(
    prompt: str, tool_name: str, result: dict[str, object]
) -> None:
    """全部产线的合法 null 必须是工具明确返回，缺字段不能默认为 null。"""
    store = MemoryStore()
    store.status = "running"
    loop, _ = external_loop(store, None)
    saved = [
        {
            "sequence": 1,
            "kind": "tool",
            "status": "completed",
            "payload": {
                "name": tool_name,
                "arguments": {"production_date": "2026-12-02", "line_id": None},
                "result": result,
            },
        }
    ]

    answer = await loop.run("run-unscoped", prompt, claimed=True, previous_steps=saved)

    assert answer is None
    assert store.status == "failed"
    assert not any(kind == "model" and status == "completed" for _, kind, status, _ in store.steps)


@pytest.mark.asyncio
async def test_approved_external_run_rechecks_saved_answer_and_draft() -> None:
    """审批恢复必须在图推进前核对已保存的制造草稿。"""
    store = MemoryStore()
    loop, _ = external_loop(
        store,
        ToolCall(
            "manufacturing_daily_analysis",
            {"production_date": "2026-12-01", "line_id": "A"},
        ),
    )
    canonical = await loop.run(
        "run-approved", "生产分析 2026-12-01 A", defer_completion=lambda _: True
    )
    assert isinstance(canonical, str)
    assert store.status == "running"
    saved = [
        {"sequence": sequence, "kind": kind, "status": status, "payload": payload}
        for sequence, kind, status, payload in store.steps
    ]
    run = {
        "prompt": "生产分析 2026-12-01 A",
        "steps": saved,
        "result": "模型伪造的待批准草稿",
        "approval": {"status": "approved"},
        "model_provider": _EXTERNAL.provider,
        "model_name": _EXTERNAL.name,
        "prompt_version": _EXTERNAL.prompt_version,
    }

    # 审批草稿和 Step 不一致时，Worker 在触碰 LangGraph 前就应失败。
    await _process_claimed_run(  # type: ignore[arg-type]
        "run-approved", run, store, None, None, _SETTINGS
    )

    assert store.status == "failed"
    assert store.result == "Approval draft does not match stored answer"
    assert len(store.steps) == 2


@pytest.mark.asyncio
async def test_demo_worker_keeps_existing_daily_route() -> None:
    store = MemoryStore()
    loop = _build_loop(  # type: ignore[arg-type]
        store, ModelSettings(_env_file=None, model_provider="demo"), ModelBinding.demo()
    )

    answer = await loop.run("run-demo", "生产日报 2026-12-01 A")

    assert store.status == "completed"
    assert isinstance(answer, str)
    assert "实际产量 170" in answer
    assert [kind for _, kind, _, _ in store.steps] == ["tool", "model"]


@pytest.mark.asyncio
async def test_external_nonmanufacturing_input_remains_available() -> None:
    store = MemoryStore()
    loop, _ = external_loop(store, None, "你好，我是 ForgeAgent。")

    answer = await loop.run("run-plain", "你好")

    assert answer == store.result == "你好，我是 ForgeAgent。"
    assert store.status == "completed"
