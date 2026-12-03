"""Harness Core 使用的接口与决策类型；具体数据库、队列和模型在外层实现。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

from harness_core.application.model_binding import ModelBinding


@dataclass(frozen=True, slots=True)
class ModelUsage:
    """Provider-reported usage only; demo models must not estimate fake tokens."""

    input_tokens: int
    output_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class ToolCall:
    """模型要求调用一个工具；参数仍需由 Registry 校验。"""

    name: str
    arguments: Mapping[str, object]
    # Responses API 的工具调用标识；DemoModel 不需要此字段。
    call_id: str | None = None
    usage: ModelUsage | None = None


@dataclass(frozen=True)
class FinalAnswer:
    """模型结束本次 Run，向调用方返回文本结果。"""

    text: str
    usage: ModelUsage | None = None


@dataclass(frozen=True)
class ToolObservation:
    """工具执行结果，供模型在下一轮决策时读取。"""

    name: str
    result: Mapping[str, object]
    # 无状态模型在下一轮重建完整工具调用与结果时使用。
    arguments: Mapping[str, object] | None = None
    call_id: str | None = None


@dataclass(frozen=True, slots=True)
class ContextTurn:
    """一个持久轮次的可引用内容；来源字段用于追踪和隔离。"""

    session_id: str
    run_id: str
    turn_index: int
    status: str
    prompt: str
    answer: str


@dataclass(frozen=True, slots=True)
class ConversationContext:
    """传给 Model 的有界历史；当前 prompt 与 Tool 观察值另行传入。"""

    session_id: str
    turns: tuple[ContextTurn, ...]
    used_chars: int
    omitted_turns: int

    @property
    def source_run_ids(self) -> tuple[str, ...]:
        return tuple(turn.run_id for turn in self.turns)

    def metadata(self) -> dict[str, object]:
        """只记录来源与预算，不把历史正文复制到运行事件。"""

        return {
            "source_run_ids": list(self.source_run_ids),
            "source_turn_indexes": [turn.turn_index for turn in self.turns],
            "used_chars": self.used_chars,
            "omitted_turns": self.omitted_turns,
        }


class Tool(Protocol):
    """工具的最小契约；业务工具可在不改 Agent Loop 的情况下接入。"""

    name: str
    arguments_model: type[BaseModel]
    timeout_seconds: float

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]: ...


class ToolRegistry(Protocol):
    """按名称查找工具的接口。"""

    def get(self, name: str) -> Tool | None: ...


class Model(Protocol):
    """模型只做下一步决策；工具执行由 Harness Core 控制。"""

    async def decide(
        self,
        prompt: str,
        observations: list[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> ToolCall | FinalAnswer: ...


class ModelUsageGovernor(Protocol):
    """Checks tenant budget before a call and persists provider usage after it."""

    async def check_budget(self, run_id: str) -> None: ...

    async def record_usage(
        self, run_id: str, sequence: int, provider: str, model_name: str, usage: ModelUsage
    ) -> None: ...


class FinalAnswerPolicy(Protocol):
    """在持久化或恢复最终回答前，核对证据并给出可交付文本。"""

    def apply(
        self,
        prompt: str,
        answer: FinalAnswer,
        observations: Sequence[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> FinalAnswer: ...


class RunStore(Protocol):
    """执行期的状态端口，隔离 Agent Loop 与 PostgreSQL 实现。"""

    async def claim(self, run_id: str) -> bool: ...

    async def is_cancelled(self, run_id: str) -> bool: ...

    async def append_event(self, run_id: str, kind: str, payload: Mapping[str, object]) -> None: ...

    async def record_step(
        self,
        run_id: str,
        sequence: int,
        kind: str,
        status: str,
        payload: Mapping[str, object],
    ) -> None: ...

    async def finish(self, run_id: str, status: str, result: str | None = None) -> bool: ...


class RunRepository(RunStore, Protocol):
    """在执行期接口之外，增加创建和取消 Run 的命令。"""

    async def create(
        self,
        run_id: str,
        prompt: str,
        *,
        tenant_id: str | None = None,
        created_by: str | None = None,
        origin_traceparent: str | None = None,
        model_binding: ModelBinding | None = None,
    ) -> None: ...

    async def cancel(self, run_id: str, *, tenant_id: str | None = None) -> bool: ...


class RunQueue(Protocol):
    """只传递 Run ID；任务内容和状态以 RunRepository 为准。"""

    async def enqueue(self, run_id: str) -> None: ...
