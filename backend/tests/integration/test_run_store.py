"""连接真实 PostgreSQL，检查取消与迟到写入的顺序和并发行为。"""

import asyncio
import os
from uuid import uuid4

import pytest
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from shared_kernel.config import get_settings
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.skipif(
    # 普通单元测试不要求本地数据库；显式开启后才运行这一集成测试。
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@pytest.mark.asyncio
async def test_cancelled_run_cannot_gain_steps_or_completion() -> None:
    engine = create_async_engine(get_settings().database_url)
    store = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await store.create(run_id, "integration test")
        assert await store.claim(run_id)
        assert await store.cancel(run_id)

        await store.append_event(run_id, "tool_started", {"name": "late"})
        await store.record_step(run_id, 1, "tool", "completed", {"result": "late"})
        assert not await store.finish(run_id, "completed", "late")

        run = await store.get(run_id)
        events = await store.events_after(run_id, 0)
        assert run is not None
        assert run["status"] == "cancelled"
        assert run["steps"] == []
        assert [event["kind"] for event in events] == [
            "run_queued",
            "run_started",
            "run_cancelled",
        ]
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        await engine.dispose()


@pytest.mark.asyncio
async def test_step_committed_before_cancel_keeps_event_order() -> None:
    engine = create_async_engine(get_settings().database_url)
    store = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await store.create(run_id, "step before cancellation")
        assert await store.claim(run_id)
        await store.record_step(run_id, 1, "tool", "completed", {"result": "saved"})
        assert await store.cancel(run_id)

        run = await store.get(run_id)
        events = await store.events_after(run_id, 0)
        assert run is not None
        assert run["status"] == "cancelled"
        assert len(run["steps"]) == 1
        assert [item["kind"] for item in events] == [
            "run_queued",
            "run_started",
            "step_recorded",
            "run_cancelled",
        ]
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        await engine.dispose()


@pytest.mark.asyncio
async def test_cancel_lock_serializes_concurrent_step_and_event() -> None:
    engine = create_async_engine(get_settings().database_url)
    store = PostgresRunStore(engine)
    run_id = str(uuid4())
    queries_started = asyncio.Event()
    event_loop = asyncio.get_running_loop()
    query_count = 0
    step_task: asyncio.Task[None] | None = None
    event_task: asyncio.Task[None] | None = None

    def observe_query(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        # 取消事务已经拿到行锁；等待两个写入任务都真正发出数据库查询。
        nonlocal query_count
        if "runs" in statement.lower():
            query_count += 1
            if query_count >= 2:
                event_loop.call_soon_threadsafe(queries_started.set)

    try:
        await store.create(run_id, "concurrent cancellation test")
        assert await store.claim(run_id)

        async with engine.begin() as cancellation:
            # 与 store.cancel 使用相同的状态更新，暂不提交以持有 Run 行锁。
            await cancellation.execute(
                text("UPDATE runs SET status = 'cancelled' WHERE id = :id"),
                {"id": run_id},
            )
            event.listen(engine.sync_engine, "before_cursor_execute", observe_query)
            try:
                step_task = asyncio.create_task(
                    store.record_step(run_id, 1, "tool", "completed", {"result": "late"})
                )
                event_task = asyncio.create_task(
                    store.append_event(run_id, "tool_started", {"name": "late"})
                )
                await asyncio.wait_for(queries_started.wait(), timeout=3)

                # 行锁释放前，两项写入都必须等待；旧实现会在此提前完成。
                with pytest.raises(asyncio.TimeoutError):
                    await asyncio.wait_for(
                        asyncio.shield(asyncio.gather(step_task, event_task)), timeout=0.2
                    )
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", observe_query)

        # 取消提交后，等待的写入重新读取状态并跳过。
        assert step_task is not None and event_task is not None
        await asyncio.wait_for(asyncio.gather(step_task, event_task), timeout=3)
        run = await store.get(run_id)
        events = await store.events_after(run_id, 0)
        assert run is not None
        assert run["status"] == "cancelled"
        assert run["steps"] == []
        assert [item["kind"] for item in events] == ["run_queued", "run_started"]
    finally:
        pending = [task for task in (step_task, event_task) if task is not None]
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        await engine.dispose()


@pytest.mark.asyncio
async def test_saved_model_binding_limits_claim_and_recovery() -> None:
    engine = create_async_engine(get_settings().database_url)
    store = PostgresRunStore(engine)
    run_ids = {kind: str(uuid4()) for kind in ("legacy", "demo", "flash", "pro")}
    flash = ModelBinding("deepseek", "deepseek-flash", "m5.4-v1")
    pro = ModelBinding("deepseek", "deepseek-v4-pro", "m5.4-v1")
    try:
        await store.create(run_ids["legacy"], "legacy")
        await store.create(run_ids["demo"], "demo", model_binding=ModelBinding.demo())
        await store.create(run_ids["flash"], "flash", model_binding=flash)
        await store.create(run_ids["pro"], "pro", model_binding=pro)

        for kind, expected in {
            "legacy": ("demo", "manufacturing-demo", "demo-rules-v1"),
            "demo": ("demo", "manufacturing-demo", "demo-rules-v1"),
            "flash": ("deepseek", "deepseek-flash", "m5.4-v1"),
            "pro": ("deepseek", "deepseek-v4-pro", "m5.4-v1"),
        }.items():
            saved = await store.get(run_ids[kind])
            assert saved is not None
            assert (
                saved["model_provider"],
                saved["model_name"],
                saved["prompt_version"],
            ) == expected
        async with engine.connect() as connection:
            legacy_record = (
                await connection.execute(
                    text(
                        "SELECT model_provider, model_name, prompt_version FROM runs WHERE id = :id"
                    ),
                    {"id": run_ids["legacy"]},
                )
            ).one()
        assert legacy_record == (None, None, None)

        # Quiet queued Runs are candidates only for Workers that can execute
        # their saved binding. An external Worker also supports local demo.
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE runs SET updated_at = now() - interval '2 minutes' WHERE id = ANY(:ids)"
                ),
                {"ids": list(run_ids.values())},
            )
        # 恢复扫描是全局查询；只断言本测试创建的 Run，避免其他待处理 Run 干扰。
        own_ids = set(run_ids.values())
        assert set(await store.scan_recoverable(30)) & own_ids == {
            run_ids["legacy"],
            run_ids["demo"],
        }
        assert set(
            await store.scan_recoverable(30, external_model_name="deepseek-flash")
        ) & own_ids == {
            run_ids["legacy"],
            run_ids["demo"],
            run_ids["flash"],
        }
        assert set(
            await store.scan_recoverable(30, external_model_name="deepseek-v4-pro")
        ) & own_ids == {
            run_ids["legacy"],
            run_ids["demo"],
            run_ids["pro"],
        }

        assert not await store.claim(run_ids["flash"])
        assert not await store.claim(run_ids["flash"], external_model_name="deepseek-v4-pro")
        assert await store.claim(run_ids["flash"], external_model_name="deepseek-flash")
        # Lease takeover also checks capability and preserves the saved tuple.
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE runs SET updated_at = now() - interval '2 minutes' WHERE id = :id"),
                {"id": run_ids["flash"]},
            )
        assert not await store.claim(run_ids["flash"], external_model_name="deepseek-v4-pro")
        assert await PostgresRunStore(engine).claim(
            run_ids["flash"], external_model_name="deepseek-flash"
        )
        assert not await store.claim(run_ids["pro"])
        assert await store.claim(run_ids["pro"], external_model_name="deepseek-v4-pro")
        assert await store.claim(run_ids["legacy"])
        assert await store.claim(run_ids["demo"])
        saved_flash = await store.get(run_ids["flash"])
        assert saved_flash is not None
        assert saved_flash["model_name"] == "deepseek-flash"
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM runs WHERE id = ANY(:ids)"), {"ids": list(run_ids.values())}
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_database_rejects_invalid_or_changed_run_model_binding() -> None:
    engine = create_async_engine(get_settings().database_url)
    store = PostgresRunStore(engine)
    run_id = str(uuid4())
    try:
        await store.create(run_id, "fixed", model_binding=ModelBinding.demo())
        # Neither partial tuples nor an arbitrary external model can bypass
        # the API's allowed model set by writing SQL directly.
        for values in (("deepseek", None, "m5.4-v1"), ("deepseek", "other", "m5.4-v1")):
            with pytest.raises(IntegrityError):
                async with engine.begin() as connection:
                    await connection.execute(
                        text("""INSERT INTO runs
                                (id, prompt, status, model_provider, model_name, prompt_version)
                                VALUES (:id, 'bad', 'queued', :provider, :name, :version)"""),
                        {
                            "id": str(uuid4()),
                            "provider": values[0],
                            "name": values[1],
                            "version": values[2],
                        },
                    )
        with pytest.raises(IntegrityError):
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE runs SET model_name = 'deepseek-flash' WHERE id = :id"),
                    {"id": run_id},
                )
        saved = await store.get(run_id)
        assert saved is not None
        assert saved["model_name"] == "manufacturing-demo"
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        await engine.dispose()
