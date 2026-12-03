"""Exercise session ordering and idempotency against real PostgreSQL constraints."""

import asyncio
import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from forgeagent_worker.main import _checkpointer_url, process_run
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.runtime.context import ContextBuilder
from harness_core.workflows.approval import ApprovalWorkflow
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from platform_services.conversations.context import load_completed_turns
from platform_services.conversations.repository import PostgresConversationStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


class SessionDatabase:
    """Track only this test's rows so cleanup cannot touch other local demo data."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.store = PostgresConversationStore(engine)
        self.session_ids: list[str] = []
        self.legacy_run_ids: list[str] = []

    async def create_session(self, title: str = "新会话") -> dict[str, Any]:
        session = await self.store.create_session(title)
        self.session_ids.append(str(session["id"]))
        return session


@pytest.fixture
async def database() -> AsyncIterator[SessionDatabase]:
    engine = create_async_engine(get_settings().database_url)
    fixture = SessionDatabase(engine)
    try:
        yield fixture
    finally:
        async with engine.begin() as connection:
            # Child events, steps and approvals cascade when their Run is removed.
            for session_id in fixture.session_ids:
                await connection.execute(
                    text("DELETE FROM runs WHERE session_id = :id"), {"id": session_id}
                )
            for run_id in fixture.legacy_run_ids:
                await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
            for session_id in fixture.session_ids:
                await connection.execute(
                    text("DELETE FROM sessions WHERE id = :id"), {"id": session_id}
                )
        await engine.dispose()


@pytest.mark.asyncio
async def test_first_turn_retry_and_approval_block_until_terminal(
    database: SessionDatabase,
) -> None:
    session = await database.create_session()
    session_id = str(session["id"])
    client_turn_id = str(uuid4())
    run_id = str(uuid4())
    store = database.store
    worker = PostgresRunStore(database.engine)

    first, created = await store.create_run(session_id, run_id, "分析今日质量异常", client_turn_id)
    assert created
    assert first == {
        "id": run_id,
        "status": "queued",
        "session_id": session_id,
        "turn_index": 1,
        "model_provider": "demo",
        "model_name": "manufacturing-demo",
        "prompt_version": "demo-rules-v1",
        "agent_version_id": None,
    }
    assert (await store.get_session(session_id))["title"] == "分析今日质量异常"

    # A retried request reuses the original Run and cannot create another first event.
    retry, created = await store.create_run(
        session_id, str(uuid4()), "分析今日质量异常", client_turn_id
    )
    assert not created
    assert retry == first
    with pytest.raises(ValueError, match="another prompt"):
        await store.create_run(session_id, str(uuid4()), "分析设备异常", client_turn_id)
    with pytest.raises(ValueError, match="active Run"):
        await store.create_run(session_id, str(uuid4()), "分析设备异常", str(uuid4()))

    assert await worker.claim(run_id)
    assert await worker.request_approval(run_id, "等待主管审核")
    with pytest.raises(ValueError, match="active Run"):
        await store.create_run(session_id, str(uuid4()), "继续下一轮", str(uuid4()))
    assert await worker.decide_approval(run_id, "approved") == (True, "queued", "approved")
    with pytest.raises(ValueError, match="active Run"):
        await store.create_run(session_id, str(uuid4()), "继续下一轮", str(uuid4()))
    assert await worker.claim(run_id)
    assert await worker.finish(run_id, "completed", "质量异常已分析")

    second, created = await store.create_run(session_id, str(uuid4()), "继续下一轮", str(uuid4()))
    assert created
    assert second["turn_index"] == 2
    assert [event["kind"] for event in await worker.events_after(run_id, 0)].count(
        "run_queued"
    ) == 1


@pytest.mark.asyncio
async def test_concurrent_retries_and_distinct_turns_are_serialized(
    database: SessionDatabase,
) -> None:
    same_key_session = await database.create_session()
    session_id = str(same_key_session["id"])
    client_turn_id = str(uuid4())
    results = await asyncio.gather(
        database.store.create_run(session_id, str(uuid4()), "同一轮", client_turn_id),
        database.store.create_run(session_id, str(uuid4()), "同一轮", client_turn_id),
    )
    assert sorted(created for _run, created in results) == [False, True]
    assert results[0][0]["id"] == results[1][0]["id"]
    runs = await database.store.list_runs(session_id)
    assert runs is not None
    assert len(runs["items"]) == 1
    assert runs["items"][0]["turn_index"] == 1

    distinct_session = await database.create_session()
    distinct_id = str(distinct_session["id"])
    outcomes = await asyncio.gather(
        database.store.create_run(distinct_id, str(uuid4()), "第一轮", str(uuid4())),
        database.store.create_run(distinct_id, str(uuid4()), "另一轮", str(uuid4())),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, ValueError) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, tuple) and outcome[1] for outcome in outcomes) == 1
    stored = await database.store.list_runs(distinct_id)
    assert stored is not None
    assert [item["turn_index"] for item in stored["items"]] == [1]


@pytest.mark.asyncio
async def test_session_and_run_keyset_pages(database: SessionDatabase) -> None:
    sessions = [await database.create_session(f"测试会话 {index}") for index in range(3)]
    ids = [str(session["id"]) for session in sessions]
    # Stable future timestamps keep unrelated demo sessions out of the first pages.
    async with database.engine.begin() as connection:
        for session_id in ids[:2]:
            await connection.execute(
                text("UPDATE sessions SET updated_at = '2099-01-02 00:00:00+00' WHERE id = :id"),
                {"id": session_id},
            )
        await connection.execute(
            text("UPDATE sessions SET updated_at = '2099-01-01 00:00:00+00' WHERE id = :id"),
            {"id": ids[2]},
        )
    first_page = await database.store.list_sessions(limit=2)
    assert [item["id"] for item in first_page["items"]] == sorted(ids[:2], reverse=True)
    assert first_page["next_cursor"] is not None
    second_page = await database.store.list_sessions(limit=2, cursor=first_page["next_cursor"])
    assert second_page["items"][0]["id"] == ids[2]

    worker = PostgresRunStore(database.engine)
    for index in range(3):
        run_id = str(uuid4())
        run, created = await database.store.create_run(
            ids[2], run_id, f"第 {index + 1} 轮", str(uuid4())
        )
        assert created
        assert run["turn_index"] == index + 1
        assert await worker.claim(run_id)
        assert await worker.finish(run_id, "completed", f"结果 {index + 1}")
    first_runs = await database.store.list_runs(ids[2], limit=2)
    assert first_runs is not None
    assert [item["turn_index"] for item in first_runs["items"]] == [3, 2]
    assert first_runs["next_before_turn"] == 2
    older_runs = await database.store.list_runs(
        ids[2], limit=2, before_turn=first_runs["next_before_turn"]
    )
    assert older_runs is not None
    assert [item["turn_index"] for item in older_runs["items"]] == [1]
    assert older_runs["next_before_turn"] is None


@pytest.mark.asyncio
async def test_invalid_cursor_missing_session_and_legacy_run(database: SessionDatabase) -> None:
    for cursor in ("a", "%%%%", "WyIxMjMiLDFd"):
        with pytest.raises(ValueError, match="Invalid session cursor"):
            await database.store.list_sessions(cursor=cursor)
    unknown_id = str(uuid4())
    assert await database.store.get_session(unknown_id) is None
    assert await database.store.list_runs(unknown_id) is None
    with pytest.raises(LookupError, match="not found"):
        await database.store.create_run(unknown_id, str(uuid4()), "文本", str(uuid4()))

    # Old M1–M3 Runs keep nullable session fields and their original lookup path.
    legacy_id = str(uuid4())
    database.legacy_run_ids.append(legacy_id)
    run_store = PostgresRunStore(database.engine)
    await run_store.create(legacy_id, "旧 Run")
    legacy = await run_store.get(legacy_id)
    assert legacy is not None
    assert legacy["session_id"] is None
    assert legacy["turn_index"] is None
    assert legacy["model_provider"] == "demo"


@pytest.mark.asyncio
async def test_session_retry_preserves_saved_model_binding(database: SessionDatabase) -> None:
    session = await database.create_session()
    session_id = str(session["id"])
    run_id, client_turn_id = str(uuid4()), str(uuid4())
    flash = ModelBinding("deepseek", "deepseek-flash", "m5.4-v1")
    created_run, created = await database.store.create_run(
        session_id,
        run_id,
        "分析质量异常",
        client_turn_id,
        model_binding=flash,
        enforce_model_availability=True,
        allowed_external_model_name="deepseek-flash",
    )
    assert created
    retry, created = await database.store.create_run(
        session_id,
        str(uuid4()),
        "分析质量异常",
        client_turn_id,
        model_binding=flash,
        enforce_model_availability=True,
    )
    assert not created
    assert retry == created_run
    retry_after_model_switch, created = await database.store.create_run(
        session_id,
        str(uuid4()),
        "分析质量异常",
        client_turn_id,
        model_binding=flash,
        enforce_model_availability=True,
        allowed_external_model_name="deepseek-v4-pro",
    )
    assert not created
    assert retry_after_model_switch == created_run
    assert retry["model_provider"] == "deepseek"
    assert retry["model_name"] == "deepseek-flash"
    assert retry["prompt_version"] == "m5.4-v1"
    with pytest.raises(ValueError, match="another model binding"):
        await database.store.create_run(
            session_id,
            str(uuid4()),
            "分析质量异常",
            client_turn_id,
            model_binding=ModelBinding.demo(),
        )
    for available in (None, "deepseek-v4-pro"):
        with pytest.raises(ValueError, match="Selected model is unavailable"):
            await database.store.create_run(
                session_id,
                str(uuid4()),
                "新轮次",
                str(uuid4()),
                model_binding=flash,
                enforce_model_availability=True,
                allowed_external_model_name=available,
            )
    runs = await database.store.list_runs(session_id)
    assert runs is not None
    assert len(runs["items"]) == 1
    assert runs["items"][0]["model_name"] == "deepseek-flash"

    # Historical NULL binding is effectively demo when the API retries it.
    legacy_session = await database.create_session()
    legacy_id = str(legacy_session["id"])
    legacy_key, legacy_run_id = str(uuid4()), str(uuid4())
    await database.store.create_run(legacy_id, legacy_run_id, "旧轮次", legacy_key)
    old_retry, created = await database.store.create_run(
        legacy_id, str(uuid4()), "旧轮次", legacy_key, model_binding=ModelBinding.demo()
    )
    assert not created
    assert old_retry["id"] == legacy_run_id
    assert old_retry["model_name"] == "manufacturing-demo"
    old_page = await database.store.list_runs(legacy_id)
    assert old_page is not None
    assert old_page["items"][0]["model_provider"] == "demo"
    async with database.engine.connect() as connection:
        physical = (
            await connection.execute(
                text("SELECT model_provider, model_name, prompt_version FROM runs WHERE id = :id"),
                {"id": legacy_run_id},
            )
        ).one()
    assert physical == (None, None, None)


@pytest.mark.asyncio
async def test_database_rejects_partial_session_fields(database: SessionDatabase) -> None:
    session = await database.create_session()
    # SQL CHECK must explicitly reject NULL turn_index (SQL UNKNOWN otherwise passes).
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("""INSERT INTO runs
                        (id, prompt, status, session_id, client_turn_id)
                        VALUES (:id, 'bad', 'queued', :session_id, :client_turn_id)"""),
                {
                    "id": str(uuid4()),
                    "session_id": session["id"],
                    "client_turn_id": str(uuid4()),
                },
            )


@pytest.mark.asyncio
async def test_context_query_excludes_other_sessions_failed_and_current_runs(
    database: SessionDatabase,
) -> None:
    session = await database.create_session("目标会话")
    session_id = str(session["id"])
    other = await database.create_session("其他会话")
    worker = PostgresRunStore(database.engine)

    first_id = str(uuid4())
    await database.store.create_run(session_id, first_id, "生产日报 2026-12-01 A", str(uuid4()))
    assert await worker.claim(first_id)
    assert await worker.finish(first_id, "completed", "A 线日报")

    failed_id = str(uuid4())
    await database.store.create_run(session_id, failed_id, "失败轮次", str(uuid4()))
    assert await worker.claim(failed_id)
    assert await worker.finish(failed_id, "failed", "模拟失败")

    other_id = str(uuid4())
    await database.store.create_run(str(other["id"]), other_id, "其他会话", str(uuid4()))
    assert await worker.claim(other_id)
    assert await worker.finish(other_id, "completed", "其他会话结果")

    legacy_id = str(uuid4())
    database.legacy_run_ids.append(legacy_id)
    await worker.create(legacy_id, "旧独立轮次")
    assert await worker.claim(legacy_id)
    assert await worker.finish(legacy_id, "completed", "旧独立结果")

    current_id = str(uuid4())
    current, _created = await database.store.create_run(
        session_id, current_id, "那昨天呢？", str(uuid4())
    )
    candidates, total = await load_completed_turns(
        database.engine, session_id, current["turn_index"]
    )
    context = ContextBuilder().build(
        session_id, current["turn_index"], candidates, total_completed=total
    )

    assert total == 1
    assert context.source_run_ids == (first_id,)
    assert context.turns[0].prompt == "生产日报 2026-12-01 A"


@pytest.mark.asyncio
async def test_worker_uses_persisted_previous_turn_for_exact_followup(
    database: SessionDatabase,
) -> None:
    session = await database.create_session("追问测试")
    session_id = str(session["id"])
    first_id, second_id = str(uuid4()), str(uuid4())
    store = PostgresRunStore(database.engine)
    async with AsyncPostgresSaver.from_conn_string(
        _checkpointer_url(get_settings().database_url)
    ) as saver:
        await saver.setup()
        workflow = ApprovalWorkflow(saver)
        await database.store.create_run(session_id, first_id, "生产日报 2026-12-02 A", str(uuid4()))
        await process_run(first_id, database.engine, workflow)
        first = await store.get(first_id)
        assert first is not None and first["status"] == "completed"
        assert "没有生产记录" in first["result"]

        await database.store.create_run(session_id, second_id, "那昨天呢？", str(uuid4()))
        await process_run(second_id, database.engine, workflow)

    second = await store.get(second_id)
    assert second is not None and second["status"] == "completed"
    assert "94.44" in second["result"]
    assert second["steps"][0]["payload"]["name"] == "production_daily_kpis"
    assert second["steps"][0]["payload"]["arguments"] == {
        "production_date": "2026-12-01",
        "line_id": "A",
    }
    assert second["steps"][0]["payload"]["context"]["source_run_ids"] == [first_id]
