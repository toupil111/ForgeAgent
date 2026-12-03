"""M6.2 运行时只声明和执行 Run 固定的已核对只读 Tool。"""

import asyncio
from collections.abc import Mapping
from uuid import UUID

import pytest
from forgeagent_worker.main import _build_registry
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.llm.responses_model import DeepSeekResponsesModel
from harness_core.tools.registry import ToolError
from platform_services.configuration.tool_catalog import get_adapter
from pydantic import BaseModel


def _version(key: str, timeout: float = 1.0) -> dict[str, object]:
    adapter = get_adapter(key)
    assert adapter is not None
    return {
        "adapter_key": key,
        "arguments_schema": adapter.arguments_schema,
        "timeout_seconds": timeout,
    }


@pytest.mark.asyncio
async def test_configured_registry_only_advertises_and_invokes_bound_adapter() -> None:
    registry = _build_registry([_version("echo")])
    model = DeepSeekResponsesModel("test-key", "deepseek-flash", registry)
    assert [item["name"] for item in model._tool_definitions()] == ["echo"]
    assert [item.name for item in registry.registered_tools()] == ["echo"]
    assert await registry.invoke("echo", {"text": "hello"}) == {"text": "hello"}
    with pytest.raises(ToolError, match="not registered"):
        await registry.invoke("production_daily_kpis", {"production_date": "2026-12-01"})
    with pytest.raises(ToolError, match="invalid"):
        await registry.invoke("echo", {"text": "ok", "extra": "forbidden"})


def test_schema_drift_and_unknown_adapter_fail_closed() -> None:
    changed = _version("echo")
    changed["arguments_schema"] = {"type": "object", "additionalProperties": True}
    with pytest.raises(RuntimeError, match="does not match"):
        _build_registry([changed])
    with pytest.raises(RuntimeError, match="does not match"):
        _build_registry(
            [{"adapter_key": "unknown", "arguments_schema": {}, "timeout_seconds": 1.0}]
        )
    with pytest.raises(RuntimeError, match="does not match"):
        _build_registry([_version("echo", timeout=100.0)])


@pytest.mark.asyncio
async def test_configured_timeout_is_applied_to_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    from forgeagent_worker import main as worker

    class SlowEcho:
        name = "echo"
        description = get_adapter("echo").description  # type: ignore[union-attr]
        arguments_model: type[BaseModel] = get_adapter("echo").arguments_model  # type: ignore[union-attr]
        timeout_seconds = 3.0

        async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
            await asyncio.sleep(0.2)
            return {"text": "late"}

    monkeypatch.setattr(worker, "_builtin_tools", lambda: {"echo": SlowEcho()})
    registry = _build_registry([_version("echo", timeout=0.1)])
    with pytest.raises(ToolError, match="timed out"):
        await registry.invoke("echo", {"text": "hello"})


@pytest.mark.asyncio
async def test_stored_tool_contract_drift_fails_run_without_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from forgeagent_worker import main as worker

    class AgentStore:
        async def load_for_run(
            self, version_id: str | None, tenant_id: str | None, binding: ModelBinding
        ) -> None:
            return None

    class ToolStore:
        async def load_for_run(
            self, version_id: str | None, tenant_id: str | None
        ) -> list[dict[str, object]]:
            raise ValueError("private contract details")

    class RunStore:
        finished: tuple[str, str | None] | None = None

        async def is_cancelled(self, run_id: str) -> bool:
            return False

        async def finish(self, run_id: str, status: str, result: str | None) -> bool:
            self.finished = (status, result)
            return True

    monkeypatch.setattr(worker, "PostgresAgentConfigStore", lambda engine: AgentStore())
    monkeypatch.setattr(worker, "PostgresToolConfigStore", lambda engine: ToolStore())
    store = RunStore()
    await worker._process_claimed_run(
        "run-id",
        {
            "agent_version_id": str(UUID(int=1)),
            "tenant_id": "tenant-id",
            "model_provider": "demo",
            "model_name": "manufacturing-demo",
            "prompt_version": "demo-rules-v1",
        },
        store,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    assert store.finished == ("failed", "Tool configuration unavailable")
