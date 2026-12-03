"""M4 工作台列表的 HTTP 参数与只读能力目录契约。"""

from datetime import UTC, datetime
from typing import Any

import pytest
from forgeagent_api.main import create_app
from harness_core.adapters.demo import EchoTool


class FakeOperationsStore:
    def __init__(self) -> None:
        self.approval_calls: list[tuple[int, str | None, str]] = []
        self.report_calls: list[tuple[int, str | None]] = []

    async def list_approvals(
        self, limit: int, cursor: str | None, status: str, *, tenant_id: str
    ) -> dict[str, Any]:
        assert tenant_id == "test-tenant"
        self.approval_calls.append((limit, cursor, status))
        if cursor == "bad":
            raise ValueError("Invalid operations cursor")
        return {
            "items": [
                {
                    "run_id": "00000000-0000-0000-0000-000000000001",
                    "session_id": None,
                    "turn_index": None,
                    "prompt": "生产分析 2026-12-01 A",
                    "status": "waiting_approval",
                    "approval_status": "pending",
                    "actor": None,
                    "decided_at": None,
                    "created_at": datetime(2026, 12, 1, tzinfo=UTC),
                    "updated_at": datetime(2026, 12, 1, tzinfo=UTC),
                }
            ],
            "next_cursor": None,
        }

    async def list_reports(
        self, limit: int, cursor: str | None, *, tenant_id: str
    ) -> dict[str, Any]:
        assert tenant_id == "test-tenant"
        self.report_calls.append((limit, cursor))
        if cursor == "bad":
            raise ValueError("Invalid operations cursor")
        return {"items": [], "next_cursor": None}


@pytest.mark.asyncio
async def test_operations_api_validates_filters_and_exposes_read_only_pages(
    authenticated_client,
) -> None:
    app = create_app()
    store = FakeOperationsStore()
    app.state.operations_store = store
    async with authenticated_client(app) as client:
        approvals = await client.get("/operations/approvals?status=pending&limit=2")
        reports = await client.get("/operations/reports?limit=1")
        invalid_filter = await client.get("/operations/approvals?status=unknown")
        invalid_limit = await client.get("/operations/reports?limit=51")
        invalid_approval_cursor = await client.get("/operations/approvals?cursor=bad")
        invalid_report_cursor = await client.get("/operations/reports?cursor=bad")

    assert approvals.status_code == 200
    assert approvals.json()["items"][0]["approval_status"] == "pending"
    assert approvals.json()["items"][0]["status"] == "waiting_approval"
    assert store.approval_calls[0] == (2, None, "pending")
    assert reports.status_code == 200
    assert store.report_calls[0] == (1, None)
    assert invalid_filter.status_code == invalid_limit.status_code == 422
    assert invalid_approval_cursor.status_code == invalid_report_cursor.status_code == 422


@pytest.mark.asyncio
async def test_catalog_names_and_schema_match_current_demo_tools(authenticated_client) -> None:
    # 目录作为只读演示说明，直接读取真实 Tool 声明。
    from forgeagent_worker.manufacturing_demo import (
        ManufacturingDailyAnalysisTool,
        ProductionDailyKpisTool,
    )

    app = create_app()
    async with authenticated_client(app) as client:
        response = await client.get("/operations/catalog")

    assert response.status_code == 200
    catalog = response.json()
    assert [agent["id"] for agent in catalog["agents"]] == ["manufacturing_demo"]
    assert catalog["agents"][0]["status"] == "configured"
    assert "受限跨轮引用" in catalog["agents"][0]["model_mode"]
    assert "那昨天呢？" in catalog["agents"][0]["description"]
    actual_tools = (EchoTool, ProductionDailyKpisTool, ManufacturingDailyAnalysisTool)
    assert {tool["name"] for tool in catalog["tools"]} == {
        tool_class.name for tool_class in actual_tools
    }
    assert all(tool["read_only"] for tool in catalog["tools"])
    for item in catalog["tools"]:
        tool_class = next(tool for tool in actual_tools if tool.name == item["name"])
        assert item["input_schema"] == tool_class.arguments_model.model_json_schema()
