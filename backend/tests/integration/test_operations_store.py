"""真实 PostgreSQL 上核对全局审批和报告投影的分页资格。"""

import os
from collections.abc import AsyncIterator
from datetime import datetime
from uuid import uuid4

import pytest
from domain_services.equipment.demo_data import demo_records as equipment_demo_records
from domain_services.equipment.repository import InMemoryEquipmentRepository
from domain_services.equipment.service import EquipmentSummaryService
from domain_services.manufacturing.access import demo_manufacturing_scope
from domain_services.production.demo_data import demo_records as production_demo_records
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.quality.demo_data import demo_records as quality_demo_records
from domain_services.quality.repository import InMemoryQualityRepository
from domain_services.quality.service import QualitySummaryService
from domain_services.reporting.analysis import OperationalAnalysisService
from domain_services.reporting.service import DailyReportService
from forgeagent_worker.manufacturing_demo import (
    ManufacturingDailyAnalysisTool,
    ProductionDailyKpisArguments,
)
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from platform_services.conversations.repository import PostgresConversationStore
from platform_services.workspace.queries import PostgresOperationsStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


class WorkspaceDatabase:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.runs = PostgresRunStore(engine)
        self.conversations = PostgresConversationStore(engine)
        self.operations = PostgresOperationsStore(engine)
        self.run_ids: list[str] = []
        self.session_ids: list[str] = []

    async def legacy_run(self, prompt: str) -> str:
        run_id = str(uuid4())
        await self.runs.create(run_id, prompt)
        self.run_ids.append(run_id)
        return run_id

    async def session_run(self, prompt: str) -> tuple[str, str]:
        session = await self.conversations.create_session()
        session_id = str(session["id"])
        self.session_ids.append(session_id)
        run_id = str(uuid4())
        await self.conversations.create_run(session_id, run_id, prompt, str(uuid4()))
        self.run_ids.append(run_id)
        return run_id, session_id

    async def set_created_at(self, run_id: str, timestamp: str) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                text("UPDATE runs SET created_at = :stamp WHERE id = :id"),
                {"stamp": datetime.fromisoformat(timestamp), "id": run_id},
            )

    async def set_approval_created_at(self, run_id: str, timestamp: str) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                text("UPDATE approvals SET created_at = :stamp WHERE run_id = :id"),
                {"stamp": datetime.fromisoformat(timestamp), "id": run_id},
            )


@pytest.fixture
async def database() -> AsyncIterator[WorkspaceDatabase]:
    engine = create_async_engine(get_settings().database_url)
    fixture = WorkspaceDatabase(engine)
    try:
        yield fixture
    finally:
        async with engine.begin() as connection:
            for run_id in fixture.run_ids:
                await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
            for session_id in fixture.session_ids:
                await connection.execute(
                    text("DELETE FROM sessions WHERE id = :id"), {"id": session_id}
                )
        await engine.dispose()


async def _snapshot(day: str = "2026-12-01") -> dict[str, object]:
    """使用真实业务 Tool 构造快照，验证列表与下载端点使用同一契约。"""
    scope = demo_manufacturing_scope()
    production = DailyReportService(InMemoryProductionRepository(production_demo_records()), scope)
    quality = QualitySummaryService(InMemoryQualityRepository(quality_demo_records()), scope)
    equipment = EquipmentSummaryService(
        InMemoryEquipmentRepository(equipment_demo_records()), scope
    )
    tool = ManufacturingDailyAnalysisTool(
        OperationalAnalysisService(production, quality, equipment)
    )
    arguments = ProductionDailyKpisArguments.model_validate(
        {"production_date": day, "line_id": "A"}
    )
    return dict(await tool.execute(arguments))


async def _finish_with_snapshot(
    database: WorkspaceDatabase, run_id: str, snapshot: object, *, approval: bool = False
) -> None:
    worker = PostgresRunStore(database.engine)
    assert await worker.claim(run_id)
    await worker.record_step(
        run_id,
        1,
        "tool",
        "completed",
        {"name": "manufacturing_daily_analysis", "result": snapshot},
    )
    if approval:
        assert await worker.request_approval(run_id, "待审核草稿")
        assert await database.runs.decide_approval(run_id, "approved") == (
            True,
            "queued",
            "approved",
        )
        worker = PostgresRunStore(database.engine)
        assert await worker.claim(run_id)
    assert await worker.finish(run_id, "completed", "演示结果")


@pytest.mark.asyncio
async def test_approval_filter_precedes_cursor_page_and_rejects_mismatched_cursor(
    database: WorkspaceDatabase,
) -> None:
    pending_ids: list[str] = []
    for ordinal in (1, 2):
        run_id = await database.legacy_run("生产分析 2026-12-01 A")
        worker = PostgresRunStore(database.engine)
        assert await worker.claim(run_id)
        assert await worker.request_approval(run_id, "待审核")
        await database.set_approval_created_at(run_id, f"2099-01-0{ordinal} 00:00:00+00")
        pending_ids.append(run_id)

    decided_id = await database.legacy_run("生产分析 2026-12-01 A")
    worker = PostgresRunStore(database.engine)
    assert await worker.claim(decided_id)
    assert await worker.request_approval(decided_id, "待审核")
    assert await database.runs.decide_approval(decided_id, "approved") == (
        True,
        "queued",
        "approved",
    )
    await database.set_approval_created_at(decided_id, "2099-01-03 00:00:00+00")

    first = await database.operations.list_approvals(limit=1, status="pending")
    assert [item["run_id"] for item in first["items"]] == [pending_ids[1]]
    assert first["items"][0]["status"] == "waiting_approval"
    assert first["next_cursor"] is not None
    second = await database.operations.list_approvals(
        limit=1, cursor=first["next_cursor"], status="pending"
    )
    assert [item["run_id"] for item in second["items"]] == [pending_ids[0]]
    approved = await database.operations.list_approvals(limit=1, status="approved")
    assert approved["items"][0]["run_id"] == decided_id
    assert approved["items"][0]["approval_status"] == "approved"
    with pytest.raises(ValueError, match="Invalid operations cursor"):
        await database.operations.list_approvals(
            limit=1, cursor=first["next_cursor"], status="approved"
        )
    with pytest.raises(ValueError, match="Invalid operations cursor"):
        await database.operations.list_approvals(cursor="%%%")


@pytest.mark.asyncio
async def test_report_page_only_includes_downloadable_saved_analysis(
    database: WorkspaceDatabase,
) -> None:
    valid = await _snapshot()
    approved_id, session_id = await database.session_run("生产分析 2026-12-01 A")
    await _finish_with_snapshot(database, approved_id, valid, approval=True)
    await database.set_created_at(approved_id, "2099-01-06 00:00:00+00")

    legacy_id = await database.legacy_run("生产分析 2026-12-01 A")
    await _finish_with_snapshot(database, legacy_id, valid)
    await database.set_created_at(legacy_id, "2099-01-05 00:00:00+00")

    invalid_id = await database.legacy_run("生产分析 2026-12-01 A")
    await _finish_with_snapshot(database, invalid_id, {"found": True})
    # 损坏快照位于两个有效条目之间，下一页仍必须找到后面的合法报告。
    await database.set_created_at(invalid_id, "2099-01-05 12:00:00+00")

    no_data_id = await database.legacy_run("生产分析 2026-12-02 A")
    await _finish_with_snapshot(database, no_data_id, await _snapshot("2026-12-02"))
    await database.set_created_at(no_data_id, "2099-01-03 00:00:00+00")

    pending_id = await database.legacy_run("生产分析 2026-12-01 A")
    pending_worker = PostgresRunStore(database.engine)
    assert await pending_worker.claim(pending_id)
    await pending_worker.record_step(
        pending_id,
        1,
        "tool",
        "completed",
        {"name": "manufacturing_daily_analysis", "result": valid},
    )
    assert await pending_worker.request_approval(pending_id, "待审核")
    await database.set_created_at(pending_id, "2099-01-07 00:00:00+00")

    first = await database.operations.list_reports(limit=1)
    assert [item["run_id"] for item in first["items"]] == [approved_id]
    assert first["items"][0]["session_id"] == session_id
    assert first["items"][0]["approval_status"] == "approved"
    assert first["items"][0]["download_url"] == f"/api/runs/{approved_id}/report.xlsx"
    second = await database.operations.list_reports(limit=1, cursor=first["next_cursor"])
    assert [item["run_id"] for item in second["items"]] == [legacy_id]
    assert second["items"][0]["approval_status"] is None
    current = await database.operations.list_reports(limit=50)
    visible_ids = {item["run_id"] for item in current["items"]}
    assert {approved_id, legacy_id} <= visible_ids
    assert {invalid_id, no_data_id, pending_id}.isdisjoint(visible_ids)
    with pytest.raises(ValueError, match="Invalid operations cursor"):
        await database.operations.list_reports(cursor="bad")
