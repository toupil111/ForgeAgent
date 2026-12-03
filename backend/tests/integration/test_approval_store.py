"""Verify approval transitions and Worker fencing against real PostgreSQL."""

import asyncio
import os
from uuid import uuid4

import pytest
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


async def _cleanup(engine: AsyncEngine, run_id: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
    await engine.dispose()


async def _audit_events(engine: AsyncEngine, run_id: str) -> list[dict[str, object]]:
    """只读取本次 Run 的审计，避免受本机其他演示数据影响。"""
    async with engine.connect() as connection:
        rows = await connection.execute(
            text("""SELECT action, actor, details FROM audit_events
                    WHERE run_id = :run_id ORDER BY id"""),
            {"run_id": run_id},
        )
        return [dict(row) for row in rows.mappings().all()]


@pytest.mark.asyncio
async def test_approval_can_resume_once_and_complete() -> None:
    engine = create_async_engine(get_settings().database_url)
    worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await api.create(run_id, "生产分析 2026-12-01 A")
        assert await worker.claim(run_id)
        await worker.record_step(run_id, 1, "tool", "completed", {"name": "analysis"})
        assert await worker.request_approval(run_id, "draft answer")
        assert not await worker.request_approval(run_id, "duplicate")

        waiting = await api.get(run_id)
        assert waiting is not None
        assert waiting["status"] == "waiting_approval"
        assert waiting["result"] == "draft answer"
        assert waiting["approval"]["status"] == "pending"
        assert not await worker.finish(run_id, "completed", "too early")

        assert await api.decide_approval(run_id, "approved") == (
            True,
            "queued",
            "approved",
        )
        assert await api.decide_approval(run_id, "approved") == (
            False,
            "queued",
            "approved",
        )
        with pytest.raises(ValueError, match="resolved"):
            await api.decide_approval(run_id, "rejected")
        # 首次决定产生独立审计；同决定重试和相反决定冲突均不能补写。
        assert await _audit_events(engine, run_id) == [
            {
                "action": "approval_decided",
                "actor": "local_demo_reviewer",
                "details": {"decision": "approved"},
            }
        ]

        resumed = PostgresRunStore(engine)
        assert await resumed.claim(run_id)
        assert await resumed.finish(run_id, "completed", "approved answer")
        completed = await api.get(run_id)
        assert completed is not None
        assert completed["status"] == "completed"
        assert completed["approval"]["actor"] == "local_demo_reviewer"
        assert completed["approval"]["decided_at"] is not None
        assert [event["kind"] for event in await api.events_after(run_id, 0)] == [
            "run_queued",
            "run_started",
            "step_recorded",
            "approval_requested",
            "approval_decided",
            "run_started",
            "run_completed",
        ]
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_rejection_resumes_graph_then_becomes_terminal() -> None:
    engine = create_async_engine(get_settings().database_url)
    worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await api.create(run_id, "analysis")
        assert await worker.claim(run_id)
        assert not await worker.finish_rejected(run_id)
        assert await worker.request_approval(run_id, "draft")
        assert await api.decide_approval(run_id, "rejected") == (
            True,
            "queued",
            "rejected",
        )
        assert await api.decide_approval(run_id, "rejected") == (
            False,
            "queued",
            "rejected",
        )
        with pytest.raises(ValueError, match="resolved"):
            await api.decide_approval(run_id, "approved")
        assert await _audit_events(engine, run_id) == [
            {
                "action": "approval_decided",
                "actor": "local_demo_reviewer",
                "details": {"decision": "rejected"},
            }
        ]
        resumed = PostgresRunStore(engine)
        assert await resumed.claim(run_id)
        assert not await worker.finish_rejected(run_id)
        assert not await resumed.finish(run_id, "completed", "incorrect approval")
        assert await resumed.finish_rejected(run_id)
        assert not await resumed.finish_rejected(run_id)
        assert not await api.cancel(run_id)
        assert not await resumed.claim(run_id)
        assert [event["kind"] for event in await api.events_after(run_id, 0)][-3:] == [
            "approval_decided",
            "run_started",
            "run_rejected",
        ]
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_audit_insert_failure_rolls_back_approval_and_event() -> None:
    engine = create_async_engine(get_settings().database_url)
    worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    constraint = f"audit_test_block_{uuid4().hex}"
    try:
        await api.create(run_id, "analysis")
        assert await worker.claim(run_id)
        assert await worker.request_approval(run_id, "draft")
        # 仅拒绝此测试 Run 的审计插入，避免影响其他本地演示记录。
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    f"ALTER TABLE audit_events ADD CONSTRAINT {constraint} "
                    f"CHECK (run_id <> '{run_id}')"
                )
            )

        with pytest.raises(IntegrityError):
            await api.decide_approval(run_id, "approved")
        run = await api.get(run_id)
        assert run is not None
        assert run["status"] == "waiting_approval"
        assert run["approval"]["status"] == "pending"
        assert await _audit_events(engine, run_id) == []
        assert "approval_decided" not in [
            event["kind"] for event in await api.events_after(run_id, 0)
        ]
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text(f"ALTER TABLE audit_events DROP CONSTRAINT IF EXISTS {constraint}")
            )
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_cancel_waiting_approval_blocks_decision() -> None:
    engine = create_async_engine(get_settings().database_url)
    worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await api.create(run_id, "analysis")
        assert await worker.claim(run_id)
        assert await worker.request_approval(run_id, "draft")
        assert await api.cancel(run_id)
        with pytest.raises(ValueError, match="resolved"):
            await api.decide_approval(run_id, "approved")
        run = await api.get(run_id)
        assert run is not None
        assert run["status"] == "cancelled"
        assert run["approval"]["status"] == "cancelled"
        assert await _audit_events(engine, run_id) == []
        assert [event["kind"] for event in await api.events_after(run_id, 0)][-1] == (
            "run_cancelled"
        )
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_stale_worker_loses_write_ownership_after_takeover() -> None:
    engine = create_async_engine(get_settings().database_url)
    old_worker = PostgresRunStore(engine)
    new_worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await api.create(run_id, "analysis")
        assert await old_worker.claim(run_id)
        assert await old_worker.heartbeat(run_id)
        assert not await new_worker.claim(run_id, stale_after_seconds=1)

        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE runs SET updated_at = now() - interval '2 minutes' WHERE id = :id"),
                {"id": run_id},
            )
        assert run_id in await api.scan_recoverable(30)
        assert await new_worker.claim(run_id, stale_after_seconds=30)
        assert await old_worker.is_cancelled(run_id)
        assert not await old_worker.heartbeat(run_id)
        await old_worker.append_event(run_id, "tool_started", {"name": "late"})
        await old_worker.record_step(run_id, 1, "tool", "completed", {"result": "late"})
        assert not await old_worker.request_approval(run_id, "late draft")
        assert not await old_worker.finish(run_id, "completed", "late")

        await new_worker.record_step(run_id, 1, "tool", "completed", {"result": "current"})
        await new_worker.record_step(run_id, 1, "tool", "completed", {"result": "current"})
        with pytest.raises(ValueError, match="conflicting"):
            await new_worker.record_step(run_id, 1, "tool", "completed", {"result": "different"})
        assert await new_worker.finish(run_id, "completed", "current")
        run = await api.get(run_id)
        assert run is not None
        assert run["result"] == "current"
        assert run["steps"][0]["payload"]["result"] == "current"
        kinds = [event["kind"] for event in await api.events_after(run_id, 0)]
        assert kinds == [
            "run_queued",
            "run_started",
            "run_reclaimed",
            "step_recorded",
            "run_completed",
        ]
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_concurrent_decisions_keep_only_one_outcome() -> None:
    engine = create_async_engine(get_settings().database_url)
    worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await api.create(run_id, "analysis")
        assert await worker.claim(run_id)
        assert await worker.request_approval(run_id, "draft")
        results = await asyncio.gather(
            api.decide_approval(run_id, "approved"),
            api.decide_approval(run_id, "rejected"),
            return_exceptions=True,
        )
        assert sum(isinstance(result, ValueError) for result in results) == 1
        assert sum(isinstance(result, tuple) and result[0] for result in results) == 1
        run = await api.get(run_id)
        assert run is not None
        assert run["approval"]["status"] in {"approved", "rejected"}
        assert run["status"] == "queued"
        audit = await _audit_events(engine, run_id)
        assert len(audit) == 1
        assert audit[0]["details"] == {"decision": run["approval"]["status"]}
    finally:
        await _cleanup(engine, run_id)


@pytest.mark.asyncio
async def test_cancel_and_approval_decision_serialize() -> None:
    engine = create_async_engine(get_settings().database_url)
    worker = PostgresRunStore(engine)
    api = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await api.create(run_id, "analysis")
        assert await worker.claim(run_id)
        assert await worker.request_approval(run_id, "draft")
        outcomes = await asyncio.gather(
            api.cancel(run_id), api.decide_approval(run_id, "approved"), return_exceptions=True
        )
        run = await api.get(run_id)
        assert run is not None
        approval_status = run["approval"]["status"]
        if approval_status == "cancelled":
            # Cancellation acquired the Run lock first; the later decision conflicts.
            assert outcomes[0] is True
            assert isinstance(outcomes[1], ValueError)
            assert run["status"] == "cancelled"
            assert await _audit_events(engine, run_id) == []
        else:
            # Approval won; cancellation may then stop its queued delivery.
            assert approval_status == "approved"
            assert outcomes[1] == (True, "queued", "approved")
            assert run["status"] == "cancelled"
            assert outcomes[0] is True
            assert await _audit_events(engine, run_id) == [
                {
                    "action": "approval_decided",
                    "actor": "local_demo_reviewer",
                    "details": {"decision": "approved"},
                }
            ]
        events = await api.events_after(run_id, 0)
        assert sum(event["kind"] == "approval_decided" for event in events) <= 1
        assert events[-1]["kind"] == "run_cancelled"
    finally:
        await _cleanup(engine, run_id)
