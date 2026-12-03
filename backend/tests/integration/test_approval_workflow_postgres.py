"""真实 PostgreSQL Checkpoint 与 Run 表跨 Worker 实例恢复审批。"""

import asyncio
import os
from uuid import uuid4

import pytest
from forgeagent_worker.main import (
    _advance_graph,
    _build_loop,
    _checkpointer_url,
    _needs_approval,
    process_run,
)
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.workflows.approval import ApprovalWorkflow
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from shared_kernel.config import get_settings
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


async def _cleanup(engine: AsyncEngine, run_id: str) -> None:
    """测试 thread ID 唯一，删掉对应的 Run 与 LangGraph 检查点。"""
    async with engine.begin() as connection:
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            await connection.execute(
                text(f"DELETE FROM {table} WHERE thread_id = :run_id"), {"run_id": run_id}
            )
        await connection.execute(text("DELETE FROM runs WHERE id = :run_id"), {"run_id": run_id})
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approved", "rejected"])
async def test_workflow_checkpoint_survives_worker_reconstruction(decision: str) -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    store = PostgresRunStore(engine)
    run_id = str(uuid4())
    checkpoint_url = _checkpointer_url(settings.database_url)
    try:
        await store.create(run_id, "生产分析 2026-12-01 A")
        # 第一个 Worker 保存两条 Agent Step 后进入 LangGraph 人工中断。
        async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
            await saver.setup()
            await process_run(run_id, engine, ApprovalWorkflow(saver))
            waiting = await store.get(run_id)
            assert waiting is not None
            assert waiting["status"] == "waiting_approval"
            assert waiting["approval"]["status"] == "pending"
            assert [step["kind"] for step in waiting["steps"]] == ["tool", "model"]
            assert (await ApprovalWorkflow(saver).inspect(run_id)).phase == "interrupted"
            draft = waiting["result"]

        # 关闭 saver 模拟 Worker 退出。决定在 Run 表提交，再由新的 saver 读取旧检查点。
        assert await store.decide_approval(run_id, decision) == (True, "queued", decision)
        async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
            workflow = ApprovalWorkflow(saver)
            assert (await workflow.inspect(run_id)).phase == "interrupted"
            await process_run(run_id, engine, workflow)
            assert (await workflow.inspect(run_id)).decision == decision

        finished = await store.get(run_id)
        assert finished is not None
        assert finished["status"] == ("completed" if decision == "approved" else "rejected")
        assert finished["result"] == draft
        assert finished["approval"]["status"] == decision
        assert len(finished["steps"]) == 2  # Resume 不重新执行制造业务 Tool。
        kinds = [event["kind"] for event in await store.events_after(run_id, 0)]
        assert kinds.count("tool_started") == 1
        assert kinds.count("approval_requested") == 1
        assert kinds.count("approval_decided") == 1
        assert kinds[-1] == ("run_completed" if decision == "approved" else "run_rejected")
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_crash_after_interrupt_before_run_status_is_recovered() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    store = PostgresRunStore(engine)
    old_worker = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await store.create(run_id, "生产分析 2026-12-01 A")
        assert await old_worker.claim(run_id)
        answer = await _build_loop(old_worker).run(
            run_id, "生产分析 2026-12-01 A", claimed=True, defer_completion=_needs_approval
        )
        assert answer is not None
        async with AsyncPostgresSaver.from_conn_string(
            _checkpointer_url(settings.database_url)
        ) as saver:
            await saver.setup()
            assert (await ApprovalWorkflow(saver).start(run_id)).phase == "interrupted"
        # 模拟 Worker 在写入 waiting_approval 前退出，租约过期后由新 Worker 领取。
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE runs SET updated_at = now() - interval '2 minutes' WHERE id = :id"),
                {"id": run_id},
            )
        async with AsyncPostgresSaver.from_conn_string(
            _checkpointer_url(settings.database_url)
        ) as saver:
            await process_run(run_id, engine, ApprovalWorkflow(saver))
        run = await store.get(run_id)
        assert run is not None
        assert run["status"] == "waiting_approval"
        assert run["approval"]["status"] == "pending"
        assert run["result"] == answer
        assert len(run["steps"]) == 2
        kinds = [event["kind"] for event in await store.events_after(run_id, 0)]
        assert kinds.count("tool_started") == 1
        assert kinds.count("approval_requested") == 1
        assert "run_reclaimed" in kinds
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_graph_waiter_loses_lease_before_advisory_lock_is_released() -> None:
    """旧 Worker 等图锁期间被接管，解锁后不得创建旧执行者的检查点。"""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    api = PostgresRunStore(engine)
    old_worker = PostgresRunStore(engine)
    new_worker = PostgresRunStore(engine)
    run_id = str(uuid4())
    graph_task: asyncio.Task[object] | None = None
    lock_attempted = asyncio.Event()
    loop = asyncio.get_running_loop()

    def observe_lock(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        if "pg_advisory_xact_lock" in statement:
            loop.call_soon_threadsafe(lock_attempted.set)

    try:
        await api.create(run_id, "生产分析 2026-12-01 A")
        assert await old_worker.claim(run_id)
        async with AsyncPostgresSaver.from_conn_string(
            _checkpointer_url(settings.database_url)
        ) as saver:
            await saver.setup()
            workflow = ApprovalWorkflow(saver)
            assert (await workflow.inspect(run_id)).phase == "missing"

            async with engine.begin() as lock_holder:
                await lock_holder.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:run_id, 0))"),
                    {"run_id": run_id},
                )
                event.listen(engine.sync_engine, "before_cursor_execute", observe_lock)
                try:
                    graph_task = asyncio.create_task(
                        _advance_graph(run_id, old_worker, engine, workflow)
                    )
                    await asyncio.wait_for(lock_attempted.wait(), timeout=3)
                    with pytest.raises(asyncio.TimeoutError):
                        await asyncio.wait_for(asyncio.shield(graph_task), timeout=0.2)

                    # 等锁的旧 Worker 没有自动续租；新 Worker 从过期 Run 接管。
                    async with engine.begin() as connection:
                        await connection.execute(
                            text(
                                "UPDATE runs SET updated_at = now() - interval '2 minutes' "
                                "WHERE id = :run_id"
                            ),
                            {"run_id": run_id},
                        )
                    assert await new_worker.claim(run_id)
                    assert await old_worker.is_cancelled(run_id)
                finally:
                    event.remove(engine.sync_engine, "before_cursor_execute", observe_lock)

            # 释放图锁后，旧执行者先重验租约并退出，不能调用 LangGraph。
            assert graph_task is not None
            assert await asyncio.wait_for(graph_task, timeout=3) is None
            assert (await workflow.inspect(run_id)).phase == "missing"
    finally:
        if graph_task is not None and not graph_task.done():
            graph_task.cancel()
            await asyncio.gather(graph_task, return_exceptions=True)
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_completed_checkpoint_is_reconciled_after_run_finish_crash() -> None:
    """图已写批准结果而 Run 仍 running，新 Worker 只补交终态。"""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    store = PostgresRunStore(engine)
    crashed_worker = PostgresRunStore(engine)
    run_id = str(uuid4())
    checkpoint_url = _checkpointer_url(settings.database_url)
    try:
        await store.create(run_id, "生产分析 2026-12-01 A")
        async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
            await saver.setup()
            await process_run(run_id, engine, ApprovalWorkflow(saver))
        waiting = await store.get(run_id)
        assert waiting is not None and waiting["status"] == "waiting_approval"
        draft = waiting["result"]
        assert await store.decide_approval(run_id, "approved") == (True, "queued", "approved")

        # Worker 领取审批决定、写好图终点，但尚未执行 store.finish。
        assert await crashed_worker.claim(run_id)
        async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
            graph = await ApprovalWorkflow(saver).resume(run_id, "approved")
            assert graph.phase == "completed" and graph.decision == "approved"
        running = await store.get(run_id)
        assert running is not None and running["status"] == "running"

        # 模拟进程退出和租约过期；恢复者读取终点检查点，不再 resume 或运行 Tool。
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE runs SET updated_at = now() - interval '2 minutes' WHERE id = :id"),
                {"id": run_id},
            )
        async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
            await process_run(run_id, engine, ApprovalWorkflow(saver))
        completed = await store.get(run_id)
        assert completed is not None
        assert completed["status"] == "completed"
        assert completed["result"] == draft
        assert len(completed["steps"]) == 2
        kinds = [event["kind"] for event in await store.events_after(run_id, 0)]
        assert kinds.count("tool_started") == 1
        assert kinds.count("approval_requested") == 1
        assert kinds.count("approval_decided") == 1
        assert kinds.count("run_completed") == 1
        assert kinds.count("run_reclaimed") == 1
    finally:
        await _cleanup(engine, run_id)
