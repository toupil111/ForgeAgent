"""MES / ERP HTTP 适配器的字段映射、范围和故障合同。"""

from datetime import date

import httpx
import pytest
from adapters.manufacturing_http import (
    HttpEquipmentRepository,
    HttpManufacturingSourceClient,
    HttpProductionRepository,
    HttpQualityRepository,
    ManufacturingSourceAuthenticationError,
    ManufacturingSourceContractError,
    ManufacturingSourceReconciliationError,
    ManufacturingSourceRejectedError,
    ManufacturingSourceUnavailable,
)
from adapters.manufacturing_http.config import ManufacturingSourceSettings
from domain_services.equipment.service import EquipmentSummaryService
from domain_services.manufacturing.access import demo_manufacturing_scope
from domain_services.quality.service import QualitySummaryService
from domain_services.reporting.analysis import OperationalAnalysisService
from domain_services.reporting.service import DailyReportService
from forgeagent_manufacturing_source.main import create_app
from forgeagent_worker.manufacturing_demo import (
    ManufacturingDailyAnalysisTool,
    ProductionDailyKpisArguments,
)

_KEY = "unit-test-source-key"
_DATE = date(2026, 12, 1)


def _query():  # type: ignore[no-untyped-def]
    return demo_manufacturing_scope(
        tenant_id="tenant-a", user_id="user-a", line_ids=("A",)
    ).authorize(_DATE)


def _envelope(items: list[dict[str, object]], snapshot: str = "snapshot-1") -> dict[str, object]:
    return {
        "snapshotId": snapshot,
        "generatedAt": "2026-12-02T00:00:00Z",
        "items": items,
    }


def _plan(*, tenant: str = "tenant-a", shift: str = "day") -> dict[str, object]:
    return {
        "tenantId": tenant,
        "factoryCode": "DEMO",
        "lineCode": "A",
        "productionDate": "2026-12-01",
        "shiftCode": shift,
        "plannedQuantity": 100,
    }


def _actual(*, shift: str = "day") -> dict[str, object]:
    return {
        "tenantId": "tenant-a",
        "factoryCode": "DEMO",
        "lineCode": "A",
        "productionDate": "2026-12-01",
        "shiftCode": shift,
        "producedQuantity": 90,
        "goodQuantity": 85,
        "downtimeMinutes": 10,
    }


@pytest.mark.asyncio
async def test_test_source_maps_all_datasets_and_preserves_provenance() -> None:
    transport = httpx.ASGITransport(app=create_app(_KEY))
    client = HttpManufacturingSourceClient("http://source", _KEY, transport=transport)
    query = _query()

    production = await client.production(query)
    quality = await client.quality(query)
    equipment = await client.equipment(query)

    assert [(item.line_id, item.shift_id) for item in production.records] == [
        ("A", "day"),
        ("A", "night"),
    ]
    assert production.records[0].tenant_id == "tenant-a"
    assert [(item.system, item.dataset, item.record_count) for item in production.sources] == [
        ("erp", "production_plans", 2),
        ("mes", "production_actuals", 2),
    ]
    assert sum(item.inspected_quantity for item in quality.records) == 170
    assert quality.sources[0].dataset == "quality_inspections"
    assert len(equipment.records) == 2
    assert equipment.sources[0].dataset == "equipment_statuses"


@pytest.mark.asyncio
async def test_analysis_tool_persists_all_http_source_evidence() -> None:
    scope = demo_manufacturing_scope(tenant_id="tenant-a", user_id="user-a", line_ids=("A",))
    client = HttpManufacturingSourceClient(
        "http://source", _KEY, transport=httpx.ASGITransport(app=create_app(_KEY))
    )
    production = DailyReportService(HttpProductionRepository(client), scope)
    analysis = OperationalAnalysisService(
        production,
        QualitySummaryService(HttpQualityRepository(client), scope),
        EquipmentSummaryService(HttpEquipmentRepository(client), scope),
    )

    result = await ManufacturingDailyAnalysisTool(analysis).execute(
        ProductionDailyKpisArguments(production_date=_DATE, line_id="A")
    )

    assert result["found"] is True
    assert result["data_scope"] == {"factory_ids": ["DEMO"], "line_ids": ["A"]}
    sources = result["data_sources"]
    assert isinstance(sources, list)
    assert [(item["system"], item["dataset"]) for item in sources] == [
        ("erp", "production_plans"),
        ("mes", "equipment_statuses"),
        ("mes", "production_actuals"),
        ("mes", "quality_inspections"),
    ]


@pytest.mark.asyncio
async def test_adapter_sends_only_authorized_scope_and_rejects_out_of_scope_rows() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("production-plans"):
            return httpx.Response(200, json=_envelope([_plan(tenant="tenant-b")], "erp-1"))
        return httpx.Response(200, json=_envelope([_actual()], "mes-1"))

    client = HttpManufacturingSourceClient(
        "https://source.invalid/base", _KEY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ManufacturingSourceContractError, match="out-of-scope"):
        await client.production(_query())

    assert len(requests) == 2
    for request in requests:
        assert request.url.params.get_list("scope") == ["DEMO:A"]
        assert request.url.params["tenant_id"] == "tenant-a"
        assert request.headers["Authorization"] == f"Bearer {_KEY}"


@pytest.mark.asyncio
async def test_erp_and_mes_business_keys_must_reconcile() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("production-plans"):
            return httpx.Response(200, json=_envelope([_plan()], "erp-1"))
        return httpx.Response(200, json=_envelope([_actual(shift="night")], "mes-1"))

    client = HttpManufacturingSourceClient(
        "https://source.invalid", _KEY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ManufacturingSourceReconciliationError, match="business keys"):
        await client.production(_query())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ManufacturingSourceAuthenticationError),
        (403, ManufacturingSourceAuthenticationError),
        (404, ManufacturingSourceRejectedError),
        (422, ManufacturingSourceRejectedError),
        (500, ManufacturingSourceUnavailable),
        (503, ManufacturingSourceUnavailable),
    ],
)
async def test_http_failures_are_classified_without_remote_body(
    status: int, error: type[Exception]
) -> None:
    private_body = "remote-private-body"
    client = HttpManufacturingSourceClient(
        "https://source.invalid",
        _KEY,
        transport=httpx.MockTransport(lambda request: httpx.Response(status, text=private_body)),
    )
    with pytest.raises(error) as caught:
        await client.quality(_query())
    assert private_body not in str(caught.value)
    assert _KEY not in str(caught.value)


@pytest.mark.asyncio
async def test_timeout_and_malformed_contract_are_safe_failures() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("private timeout detail", request=request)

    unavailable = HttpManufacturingSourceClient(
        "https://source.invalid", _KEY, transport=httpx.MockTransport(timeout)
    )
    with pytest.raises(ManufacturingSourceUnavailable) as caught:
        await unavailable.quality(_query())
    assert "private timeout detail" not in str(caught.value)

    malformed = HttpManufacturingSourceClient(
        "https://source.invalid",
        _KEY,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"unexpected": "private"})
        ),
    )
    with pytest.raises(ManufacturingSourceContractError):
        await malformed.quality(_query())


def test_source_settings_default_off_and_require_complete_test_connection() -> None:
    assert ManufacturingSourceSettings(_env_file=None).manufacturing_source_mode == "demo"
    with pytest.raises(ValueError, match="BASE_URL"):
        ManufacturingSourceSettings(_env_file=None, manufacturing_source_mode="test_http")
    with pytest.raises(ValueError, match="API_KEY"):
        ManufacturingSourceSettings(
            _env_file=None,
            manufacturing_source_mode="test_http",
            manufacturing_source_base_url="http://source",
        )
    settings = ManufacturingSourceSettings(
        _env_file=None,
        manufacturing_source_mode="test_http",
        manufacturing_source_base_url="http://source",
        manufacturing_source_api_key=_KEY,
    )
    assert settings.manufacturing_source_api_key is not None
    assert settings.manufacturing_source_api_key.get_secret_value() == _KEY
    with pytest.raises(ValueError, match="base URL"):
        HttpManufacturingSourceClient("https://user:password@source", _KEY)
