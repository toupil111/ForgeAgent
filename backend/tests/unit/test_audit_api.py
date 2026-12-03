"""Run 审计 HTTP 契约：先确认资源存在，再按事件 ID 倒序分页。"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from forgeagent_api.main import create_app


class AuditRunStore:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id

    async def get(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, str] | None:
        assert tenant_id == "test-tenant"
        return {"id": run_id} if run_id == self.run_id else None


class AuditStore:
    def __init__(self, run_id: str) -> None:
        self.calls: list[tuple[str, int, int | None]] = []
        self.events = [
            {
                "id": event_id,
                "run_id": run_id,
                "action": "report_generated",
                "actor": None,
                "details": {"size_bytes": event_id, "sha256": "a" * 64},
                "created_at": datetime(2026, 12, 1, tzinfo=UTC),
            }
            for event_id in (3, 2, 1)
        ]

    async def list_for_run(
        self,
        run_id: str,
        limit: int = 30,
        before_id: int | None = None,
        *,
        tenant_id: str,
    ) -> dict[str, object]:
        assert tenant_id == "test-tenant"
        self.calls.append((run_id, limit, before_id))
        eligible = [event for event in self.events if before_id is None or event["id"] < before_id]
        items = eligible[:limit]
        return {
            "items": items,
            "next_before_id": items[-1]["id"] if len(eligible) > limit else None,
        }


@pytest.mark.asyncio
async def test_audit_api_returns_paginated_events_and_encodes_timestamps(
    authenticated_client,
) -> None:
    run_id = str(uuid4())
    app = create_app()
    audit = AuditStore(run_id)
    app.state.run_store = AuditRunStore(run_id)
    app.state.audit_store = audit

    async with authenticated_client(app) as client:
        first = await client.get(f"/runs/{run_id}/audit", params={"limit": 1})
        second = await client.get(f"/runs/{run_id}/audit", params={"limit": 1, "before_id": 3})

    assert first.status_code == second.status_code == 200
    assert [item["id"] for item in first.json()["items"]] == [3]
    assert first.json()["next_before_id"] == 3
    assert first.json()["items"][0]["created_at"] == "2026-12-01T00:00:00+00:00"
    assert [item["id"] for item in second.json()["items"]] == [2]
    assert second.json()["next_before_id"] == 2
    assert audit.calls == [(run_id, 1, None), (run_id, 1, 3)]


@pytest.mark.asyncio
async def test_audit_api_rejects_missing_run_and_invalid_page_parameters(
    authenticated_client,
) -> None:
    run_id = str(uuid4())
    app = create_app()
    audit = AuditStore(run_id)
    app.state.run_store = AuditRunStore(run_id)
    app.state.audit_store = audit

    async with authenticated_client(app) as client:
        missing = await client.get(f"/runs/{uuid4()}/audit")
        invalid = [
            await client.get(f"/runs/{run_id}/audit", params=query)
            for query in (
                {"limit": 0},
                {"limit": 51},
                {"before_id": 0},
                {"before_id": -1},
            )
        ]

    assert missing.status_code == 404
    assert all(response.status_code == 422 for response in invalid)
    assert audit.calls == []
