"""在真实 PostgreSQL 上验证报告审计的追加、约束和倒序分页。"""

import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from platform_services.audit.repository import PostgresAuditStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@pytest.fixture
async def database() -> AsyncIterator[tuple[AsyncEngine, PostgresAuditStore, str]]:
    engine = create_async_engine(get_settings().database_url)
    run_id = str(uuid4())
    await PostgresRunStore(engine).create(run_id, "审计存储测试")
    try:
        yield engine, PostgresAuditStore(engine), run_id
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        await engine.dispose()


@pytest.mark.asyncio
async def test_report_generation_appends_distinct_events_and_pages_by_id(
    database: tuple[AsyncEngine, PostgresAuditStore, str],
) -> None:
    _, store, run_id = database
    for size_bytes, digest in ((120, "a" * 64), (121, "b" * 64), (122, "c" * 64)):
        await store.record_report_generated(run_id, size_bytes=size_bytes, sha256=digest)

    first = await store.list_for_run(run_id, limit=2)
    assert [item["details"]["size_bytes"] for item in first["items"]] == [122, 121]
    assert [item["action"] for item in first["items"]] == [
        "report_generated",
        "report_generated",
    ]
    assert all(item["actor"] is None for item in first["items"])
    assert all(item["run_id"] == run_id for item in first["items"])
    assert first["items"][0]["details"]["sha256"] == "c" * 64
    assert first["items"][0]["created_at"].tzinfo is not None
    assert first["next_before_id"] == first["items"][-1]["id"]

    second = await store.list_for_run(run_id, limit=2, before_id=first["next_before_id"])
    assert [item["details"]["size_bytes"] for item in second["items"]] == [120]
    assert second["next_before_id"] is None
    assert await store.list_for_run(run_id, before_id=second["items"][0]["id"]) == {
        "items": [],
        "next_before_id": None,
    }


@pytest.mark.asyncio
async def test_report_audit_rejects_invalid_metadata_and_unknown_run(
    database: tuple[AsyncEngine, PostgresAuditStore, str],
) -> None:
    _, store, run_id = database
    with pytest.raises(ValueError, match="positive byte size"):
        await store.record_report_generated(run_id, size_bytes=0, sha256="a" * 64)
    with pytest.raises(ValueError, match="SHA-256"):
        await store.record_report_generated(run_id, size_bytes=1, sha256="not-a-digest")
    with pytest.raises(ValueError, match="page size"):
        await store.list_for_run(run_id, limit=51)
    with pytest.raises(ValueError, match="cursor"):
        await store.list_for_run(run_id, before_id=0)
    with pytest.raises(LookupError, match="Run not found in tenant"):
        await store.record_report_generated(str(uuid4()), size_bytes=1, sha256="a" * 64)
    assert (await store.list_for_run(run_id))["items"] == []


@pytest.mark.asyncio
async def test_audit_pages_stay_with_one_run_when_new_events_arrive(
    database: tuple[AsyncEngine, PostgresAuditStore, str],
) -> None:
    engine, store, run_id = database
    other_run_id = str(uuid4())
    await PostgresRunStore(engine).create(other_run_id, "另一条审计测试 Run")
    try:
        for size in (100, 101, 102):
            await store.record_report_generated(run_id, size_bytes=size, sha256="a" * 64)
        await store.record_report_generated(other_run_id, size_bytes=999, sha256="b" * 64)

        first = await store.list_for_run(run_id, limit=2)
        assert [event["details"]["size_bytes"] for event in first["items"]] == [102, 101]
        assert first["next_before_id"] is not None

        # 翻页期间新事件属于第一页之后的时间点，旧游标仍能取回剩余记录。
        await store.record_report_generated(run_id, size_bytes=103, sha256="c" * 64)
        second = await store.list_for_run(run_id, limit=2, before_id=first["next_before_id"])
        assert [event["details"]["size_bytes"] for event in second["items"]] == [100]
        assert second["next_before_id"] is None
        assert [
            event["details"]["size_bytes"]
            for event in (await store.list_for_run(other_run_id))["items"]
        ] == [999]
        assert [
            event["details"]["size_bytes"] for event in (await store.list_for_run(run_id))["items"]
        ] == [103, 102, 101, 100]
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": other_run_id})
