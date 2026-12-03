"""独立制造测试源的认证、过滤和只读 HTTP 合同。"""

import pytest
from forgeagent_manufacturing_source.main import create_app
from httpx import ASGITransport, AsyncClient

_KEY = "unit-test-source-key"


@pytest.mark.asyncio
async def test_health_is_public_but_business_endpoints_require_worker_token() -> None:
    app = create_app(_KEY)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://source") as client:
        health = await client.get("/health")
        denied = await client.get(
            "/erp/v1/production-plans",
            params={
                "tenant_id": "tenant-a",
                "production_date": "2026-12-01",
                "scope": "DEMO:A",
            },
        )

    assert health.json() == {"status": "healthy", "kind": "local-test-source"}
    assert denied.status_code == 401
    assert _KEY not in denied.text


@pytest.mark.asyncio
async def test_authorized_queries_return_only_requested_scope_and_read_methods() -> None:
    app = create_app(_KEY)
    headers = {"Authorization": f"Bearer {_KEY}"}
    params = [
        ("tenant_id", "tenant-a"),
        ("production_date", "2026-12-01"),
        ("scope", "DEMO:A"),
    ]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://source") as client:
        responses = [
            await client.get(path, params=params, headers=headers)
            for path in (
                "/erp/v1/production-plans",
                "/mes/v1/production-actuals",
                "/mes/v1/quality-inspections",
                "/mes/v1/equipment-statuses",
            )
        ]
        write_attempt = await client.post("/mes/v1/production-actuals", headers=headers)

    assert [response.status_code for response in responses] == [200, 200, 200, 200]
    for response in responses:
        payload = response.json()
        assert payload["snapshotId"].startswith("test-")
        assert payload["items"]
        assert {item["tenantId"] for item in payload["items"]} == {"tenant-a"}
        assert {item["lineCode"] for item in payload["items"]} == {"A"}
    assert write_attempt.status_code == 405


@pytest.mark.asyncio
async def test_source_rejects_duplicate_or_invalid_scope() -> None:
    app = create_app(_KEY)
    headers = {"Authorization": f"Bearer {_KEY}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://source") as client:
        duplicate = await client.get(
            "/erp/v1/production-plans",
            params=[
                ("tenant_id", "tenant-a"),
                ("production_date", "2026-12-01"),
                ("scope", "DEMO:A"),
                ("scope", "DEMO:A"),
            ],
            headers=headers,
        )
        invalid = await client.get(
            "/erp/v1/production-plans",
            params={
                "tenant_id": "tenant-a",
                "production_date": "2026-12-01",
                "scope": "DEMO:A/../../secret",
            },
            headers=headers,
        )

    assert duplicate.status_code == 422
    assert invalid.status_code == 422
