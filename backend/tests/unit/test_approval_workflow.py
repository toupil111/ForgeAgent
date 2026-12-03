"""LangGraph 审批中断的最小验证；业务数据库由其他测试负责。"""

import asyncio

import pytest
from harness_core.workflows.approval import ApprovalWorkflow
from langgraph.checkpoint.memory import InMemorySaver


def test_start_interrupts_and_resume_completes_without_restarting_prepare() -> None:
    async def exercise() -> None:
        checkpointer = InMemorySaver()
        workflow = ApprovalWorkflow(checkpointer)

        first = await workflow.start("run-approval-1")
        assert first.phase == "interrupted"
        assert first.decision is None

        async def checkpoints() -> int:
            history = workflow.graph.aget_state_history(
                {"configurable": {"thread_id": "run-approval-1"}}
            )
            return len([state async for state in history])

        checkpoint_count = await checkpoints()

        # 用同一个 Checkpointer 重建图，模拟 Worker 重新装配。
        restarted = ApprovalWorkflow(checkpointer)
        assert await restarted.inspect("run-approval-1") == first
        # start 是幂等的；重试不能创建新的入口执行或新的 interrupt。
        assert await restarted.start("run-approval-1") == first
        assert await checkpoints() == checkpoint_count

        completed = await restarted.resume("run-approval-1", "approved")
        assert completed.phase == "completed"
        assert completed.decision == "approved"
        assert await workflow.inspect("run-approval-1") == completed
        # prepare 只应作为首轮 checkpoint 出现，恢复应只推进中断节点及后继分支。
        steps = [
            state.next
            async for state in workflow.graph.aget_state_history(
                {"configurable": {"thread_id": "run-approval-1"}}
            )
        ]
        assert steps.count(("approval",)) == 1

    asyncio.run(exercise())


def test_rejected_decision_is_a_completed_graph_outcome() -> None:
    async def exercise() -> None:
        workflow = ApprovalWorkflow(InMemorySaver())
        await workflow.start("run-approval-2")
        result = await workflow.resume("run-approval-2", "rejected")
        assert result.phase == "completed"
        assert result.decision == "rejected"

    asyncio.run(exercise())


def test_invalid_or_conflicting_decisions_are_rejected() -> None:
    async def exercise() -> None:
        workflow = ApprovalWorkflow(InMemorySaver())
        with pytest.raises(ValueError, match="Approval decision"):
            await workflow.resume("missing", "maybe")  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="not awaiting"):
            await workflow.resume("missing", "approved")

        await workflow.start("run-approval-3")
        await workflow.resume("run-approval-3", "approved")
        with pytest.raises(ValueError, match="another decision"):
            await workflow.resume("run-approval-3", "rejected")
        # 同一决定可重试，供 API 在网络重试时保持幂等。
        assert (await workflow.resume("run-approval-3", "approved")).decision == "approved"

    asyncio.run(exercise())


def test_continue_run_does_not_resume_human_interrupt() -> None:
    async def exercise() -> None:
        workflow = ApprovalWorkflow(InMemorySaver())
        await workflow.start("run-approval-4")
        assert (await workflow.continue_run("run-approval-4")).phase == "interrupted"

    asyncio.run(exercise())
