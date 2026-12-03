"""用内存替身隔离数据库，验证 Agent Loop 与 Tool Registry 的决策边界。"""

import asyncio
from collections.abc import Mapping, Sequence

import harness_core.runtime.agent_loop as agent_loop_module
import harness_core.tools.registry as registry_module
from harness_core.adapters.demo import DemoModel, EchoTool
from harness_core.application.ports import (
    ContextTurn,
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)
from harness_core.runtime.agent_loop import AgentLoop
from harness_core.tools.registry import Registry, ToolError
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel
from pytest import MonkeyPatch


class MemoryStore:
    """只保留测试所需的状态行为，让失败原因聚焦在执行循环。"""

    def __init__(self) -> None:
        self.status = "queued"
        self.steps: list[tuple[int, str, str, Mapping[str, object]]] = []
        self.events: list[str] = []
        self.result: str | None = None

    async def claim(self, run_id: str) -> bool:
        if self.status != "queued":
            return False
        self.status = "running"
        return True

    async def is_cancelled(self, run_id: str) -> bool:
        return self.status == "cancelled"

    async def append_event(self, run_id: str, kind: str, payload: Mapping[str, object]) -> None:
        self.events.append(kind)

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
        if self.status != "running":
            return False
        self.status = status
        self.result = result
        return True


def test_demo_model_runs_registered_tool_and_finishes() -> None:
    store = MemoryStore()
    registry = Registry()
    registry.register(EchoTool())
    asyncio.run(AgentLoop(DemoModel(), registry, store).run("run-1", "A 产线"))

    assert store.status == "completed"
    assert store.result == "演示工具返回：A 产线"
    assert [step[1] for step in store.steps] == ["tool", "model"]
    assert store.events == ["tool_started"]


def test_registry_rejects_unknown_and_invalid_tool() -> None:
    registry = Registry()
    registry.register(EchoTool())

    async def exercise() -> None:
        for name, arguments in [
            ("missing", {}),
            ("echo", {"text": ""}),
            ("echo", {"text": "ok", "unexpected": True}),
        ]:
            try:
                await registry.invoke(name, arguments)
            except ToolError:
                continue
            raise AssertionError("Tool invocation should have failed")

    asyncio.run(exercise())


class SlowArguments(BaseModel):
    text: str


class SlowTool:
    name = "slow"
    arguments_model: type[BaseModel] = SlowArguments
    timeout_seconds: float = 0.01

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
        await asyncio.sleep(0.1)
        return {"text": "late"}


def test_tool_timeout_marks_run_failed() -> None:
    class SlowModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            return ToolCall("slow", {"text": prompt})

    store = MemoryStore()
    registry = Registry()
    registry.register(SlowTool())
    asyncio.run(AgentLoop(SlowModel(), registry, store).run("run-1", "wait"))

    assert store.status == "failed"
    assert store.steps[0][2] == "failed"


def test_cancelled_run_does_not_finish() -> None:
    # 模拟模型等待期间发生取消；循环应在写入答案前再次检查状态。
    class CancellingModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            store.status = "cancelled"
            return FinalAnswer("should not be stored")

    store = MemoryStore()
    asyncio.run(AgentLoop(CancellingModel(), Registry(), store).run("run-1", "cancel"))

    assert store.status == "cancelled"
    assert store.steps == []


def test_deferred_answer_recovers_from_saved_steps_without_calling_tool_again() -> None:
    """崩溃在回答持久化之后时，恢复已保存观察值并继续审批路径。"""

    class CountingEcho(EchoTool):
        calls = 0

        async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
            self.calls += 1
            return await super().execute(arguments)

    store = MemoryStore()
    tool = CountingEcho()
    registry = Registry()
    registry.register(tool)
    loop = AgentLoop(DemoModel(), registry, store)
    answer = asyncio.run(
        loop.run("run-1", "A 产线", defer_completion=lambda observations: bool(observations))
    )

    assert answer == "演示工具返回：A 产线"
    assert store.status == "running"
    assert tool.calls == 1
    saved = [
        {"sequence": sequence, "kind": kind, "status": status, "payload": payload}
        for sequence, kind, status, payload in store.steps
    ]
    recovered = asyncio.run(
        loop.run(
            "run-1",
            "A 产线",
            claimed=True,
            previous_steps=saved,
            defer_completion=lambda observations: bool(observations),
        )
    )
    assert recovered == answer
    assert store.status == "running"
    assert tool.calls == 1
    assert len(store.steps) == 2


def test_final_answer_policy_rejects_unverified_answer_before_model_step() -> None:
    """策略失败时，未核实的模型文本不得进入已完成 Step 或 Run 结果。"""

    class DirectAnswerModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            return FinalAnswer("未经工具证实的产量 999999")

    class RejectWithoutEvidence:
        def apply(
            self,
            prompt: str,
            answer: FinalAnswer,
            observations: Sequence[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> FinalAnswer:
            if not observations:
                raise ValueError("No tool evidence")
            return answer

    store = MemoryStore()
    result = asyncio.run(
        AgentLoop(
            DirectAnswerModel(), Registry(), store, final_answer_policy=RejectWithoutEvidence()
        ).run("run-1", "生产日报 2026-12-01 A")
    )

    assert result is None
    assert store.status == "failed"
    assert store.result != "未经工具证实的产量 999999"
    assert not any(kind == "model" and status == "completed" for _, kind, status, _ in store.steps)


def test_final_answer_policy_rechecks_saved_model_step_without_model_call() -> None:
    """重放旧 Step 也须再次核对，并拒绝与工具快照不同的文本。"""

    class NeverCalledModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            raise AssertionError("Saved model Step must be replayed without calling the model")

    class CanonicalAnswer:
        def apply(
            self,
            prompt: str,
            answer: FinalAnswer,
            observations: Sequence[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> FinalAnswer:
            if not observations:
                raise ValueError("No tool evidence")
            return FinalAnswer("可信快照产量 170")

    loop = AgentLoop(
        NeverCalledModel(), Registry(), MemoryStore(), final_answer_policy=CanonicalAnswer()
    )
    for saved_steps in (
        [{"sequence": 1, "kind": "model", "status": "completed", "payload": {"answer": "999"}}],
        [
            {
                "sequence": 1,
                "kind": "tool",
                "status": "completed",
                "payload": {"name": "production_daily_kpis", "result": {"count": 170}},
            },
            {"sequence": 2, "kind": "model", "status": "completed", "payload": {"answer": "999"}},
        ],
    ):
        store = MemoryStore()
        store.status = "running"
        loop.store = store
        result = asyncio.run(
            loop.run("run-1", "生产日报 2026-12-01 A", claimed=True, previous_steps=saved_steps)
        )
        assert result is None
        assert store.status == "failed"
        assert store.result != "999"
        assert store.steps == []


def test_context_is_forwarded_and_sources_are_recorded_without_history_body() -> None:
    """Worker 提供的历史须进入模型，Step 只记录来源而非重复保存正文。"""

    class ContextAwareModel:
        async def decide(
            self,
            prompt: str,
            observations: list[ToolObservation],
            *,
            context: ConversationContext | None = None,
        ) -> ToolCall | FinalAnswer:
            assert context is not None
            assert context.turns[-1].prompt == "前一轮私有原文"
            return FinalAnswer("已读取上下文")

    context = ConversationContext(
        session_id="session-1",
        turns=(
            ContextTurn("session-1", "previous-run", 1, "completed", "前一轮私有原文", "上轮回答"),
        ),
        used_chars=len("前一轮私有原文上轮回答"),
        omitted_turns=0,
    )
    store = MemoryStore()
    asyncio.run(
        AgentLoop(ContextAwareModel(), Registry(), store).run("current", "继续", context=context)
    )

    assert store.status == "completed"
    assert store.steps[0][3]["context"] == {
        "source_run_ids": ["previous-run"],
        "source_turn_indexes": [1],
        "used_chars": context.used_chars,
        "omitted_turns": 0,
    }
    assert "前一轮私有原文" not in str(store.steps)


def test_model_and_tool_spans_record_decisions_without_business_content(
    monkeypatch: MonkeyPatch,
) -> None:
    """观测属性只包含稳定 ID、步骤、已注册工具名和结果类别。"""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(agent_loop_module, "get_tracer", provider.get_tracer)
    monkeypatch.setattr(registry_module, "get_tracer", provider.get_tracer)
    store = MemoryStore()
    registry = Registry()
    registry.register(EchoTool())
    private_prompt = "private shift data 123456"
    asyncio.run(AgentLoop(DemoModel(), registry, store).run("run-trace", private_prompt))

    spans = exporter.get_finished_spans()
    assert [span.name for span in spans] == [
        "forgeagent.model.decide",
        "forgeagent.tool.invoke",
        "forgeagent.model.decide",
    ]
    assert spans[0].attributes["decision.kind"] == "tool"
    assert spans[1].attributes["tool.name"] == "echo"
    assert spans[1].attributes["tool.outcome"] == "completed"
    assert spans[2].attributes["decision.kind"] == "final"
    assert all(span.attributes["run.id"] == "run-trace" for span in spans)
    assert private_prompt not in str([(span.attributes, span.events) for span in spans])


def test_invalid_tool_span_keeps_untrusted_name_and_arguments_out(
    monkeypatch: MonkeyPatch,
) -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(registry_module, "get_tracer", provider.get_tracer)
    registry = Registry()
    registry.register(EchoTool())

    class FailingTool(EchoTool):
        name = "failing"

        async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
            raise RuntimeError("private exception message")

    registry.register(FailingTool())

    async def exercise() -> None:
        for name, arguments in [
            ("private tool name", {"secret": "password"}),
            ("echo", {"text": "password", "unexpected": "private"}),
            ("failing", {"text": "password"}),
        ]:
            try:
                await registry.invoke(name, arguments, run_id="run-trace")
            except (ToolError, RuntimeError):
                continue
            raise AssertionError("Invalid invocation must fail")

    asyncio.run(exercise())
    spans = exporter.get_finished_spans()
    assert [span.attributes["tool.outcome"] for span in spans] == [
        "unregistered",
        "invalid_arguments",
        "failed",
    ]
    assert spans[0].attributes["tool.name"] == "unregistered"
    assert spans[2].attributes["error.type"] == "RuntimeError"
    assert "password" not in str([(span.attributes, span.events) for span in spans])
    assert "private tool name" not in str([(span.attributes, span.events) for span in spans])
    assert "private exception message" not in str(
        [(span.attributes, span.events) for span in spans]
    )
