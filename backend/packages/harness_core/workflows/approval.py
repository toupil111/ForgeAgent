"""只保存审批节点与分支的 LangGraph 图，不执行 Tool 或修改 Run 状态。"""

from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.runnables.config import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

ApprovalDecision = Literal["approved", "rejected"]
ApprovalPhase = Literal["missing", "in_progress", "interrupted", "completed"]


class _ApprovalState(TypedDict):
    run_id: str
    decision: NotRequired[ApprovalDecision]
    outcome: NotRequired[ApprovalDecision]


@dataclass(frozen=True)
class ApprovalGraphSnapshot:
    """Worker 用它与业务表对账；它本身不是审批授权记录。"""

    phase: ApprovalPhase
    decision: ApprovalDecision | None = None


def _decision(value: object) -> ApprovalDecision:
    # 中断的恢复值来自运行时输入，仍需由确定性代码检查。
    if value == "approved":
        return "approved"
    if value == "rejected":
        return "rejected"
    raise ValueError("Approval decision must be approved or rejected")


async def _prepare(state: _ApprovalState) -> dict[str, str]:
    """单独的无副作用节点，让审批中断不会重放已完成的前一步。"""

    return {"run_id": state["run_id"]}


async def _approval(state: _ApprovalState) -> dict[str, ApprovalDecision]:
    # 恢复时本节点从头运行。interrupt 前不能调用 Tool、写业务表或发消息。
    value = interrupt({"run_id": state["run_id"], "question": "Approve analysis report?"})
    return {"decision": _decision(value)}


def _route(state: _ApprovalState) -> ApprovalDecision:
    return _decision(state["decision"])


async def _approved(state: _ApprovalState) -> dict[str, ApprovalDecision]:
    return {"outcome": "approved"}


async def _rejected(state: _ApprovalState) -> dict[str, ApprovalDecision]:
    return {"outcome": "rejected"}


class ApprovalWorkflow:
    """用 Run ID 作稳定 thread ID，持久化审批中断并恢复相同图实例。"""

    def __init__(self, checkpointer: BaseCheckpointSaver[Any]) -> None:
        builder = StateGraph(_ApprovalState)
        builder.add_node("prepare", _prepare)
        builder.add_node("approval", _approval)
        builder.add_node("approved", _approved)
        builder.add_node("rejected", _rejected)
        builder.add_edge(START, "prepare")
        builder.add_edge("prepare", "approval")
        builder.add_conditional_edges(
            "approval", _route, {"approved": "approved", "rejected": "rejected"}
        )
        builder.add_edge("approved", END)
        builder.add_edge("rejected", END)
        self.graph = builder.compile(checkpointer=checkpointer)

    @staticmethod
    def _config(run_id: str) -> RunnableConfig:
        if not run_id:
            raise ValueError("Run ID must not be empty")
        return {"configurable": {"thread_id": run_id}}

    async def inspect(self, run_id: str) -> ApprovalGraphSnapshot:
        """只读当前检查点，区分尚未运行、人工中断和可继续的中间步骤。"""

        snapshot = await self.graph.aget_state(self._config(run_id))
        if not snapshot.values and not snapshot.next:
            return ApprovalGraphSnapshot("missing")
        if any(task.interrupts for task in snapshot.tasks):
            return ApprovalGraphSnapshot("interrupted")
        if snapshot.next:
            return ApprovalGraphSnapshot("in_progress")
        outcome = snapshot.values.get("outcome")
        return ApprovalGraphSnapshot("completed", _decision(outcome))

    async def start(self, run_id: str) -> ApprovalGraphSnapshot:
        """只在没有检查点时启动；重试不会把审批图从入口重新运行。"""

        existing = await self.inspect(run_id)
        if existing.phase != "missing":
            return existing
        await self.graph.ainvoke(
            _ApprovalState(run_id=run_id), self._config(run_id), durability="sync"
        )
        return await self.inspect(run_id)

    async def continue_run(self, run_id: str) -> ApprovalGraphSnapshot:
        """进程崩溃在节点之间时继续；人工中断必须改用 resume。"""

        existing = await self.inspect(run_id)
        if existing.phase != "in_progress":
            return existing
        await self.graph.ainvoke(None, self._config(run_id), durability="sync")
        return await self.inspect(run_id)

    async def resume(self, run_id: str, decision: ApprovalDecision) -> ApprovalGraphSnapshot:
        """审批决定已由业务表持久化后，才把它送入相同 thread 的 interrupt。"""

        valid_decision = _decision(decision)
        existing = await self.inspect(run_id)
        if existing.phase == "completed":
            if existing.decision != valid_decision:
                raise ValueError("Approval graph already completed with another decision")
            return existing
        if existing.phase != "interrupted":
            raise ValueError("Approval graph is not awaiting a decision")
        await self.graph.ainvoke(
            Command(resume=valid_decision), self._config(run_id), durability="sync"
        )
        result = await self.inspect(run_id)
        if result.phase != "completed" or result.decision != valid_decision:
            raise RuntimeError("Approval graph did not complete the saved decision")
        return result
