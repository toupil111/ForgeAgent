"""Worker 每次领取独立计时，使用 Link 而非跨人工等待的父跨度。"""

from typing import Any

import pytest
from forgeagent_worker import main as worker_module
from harness_core.infrastructure.llm import ModelSettings
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


@pytest.mark.asyncio
async def test_worker_attempts_link_origin_and_legacy_run_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(worker_module, "get_tracer", provider.get_tracer)
    origin = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"

    class FakeStore:
        def __init__(self) -> None:
            self.origin: str | None = origin
            self.approval: dict[str, str] | None = None
            self.status = "running"

        async def claim(self, _run_id: str, *, stale_after_seconds: int) -> bool:
            assert stale_after_seconds > 0
            return True

        async def get(self, _run_id: str) -> dict[str, Any]:
            return {
                "origin_traceparent": self.origin,
                "tenant_id": "tenant-1",
                "approval": self.approval,
                "steps": [],
                "status": self.status,
            }

    store = FakeStore()
    monkeypatch.setattr(worker_module, "PostgresRunStore", lambda _engine: store)

    async def execute(
        _run_id: str, _run: dict[str, Any], _store: Any, _engine: Any, _workflow: Any
    ) -> None:
        store.status = "completed"

    monkeypatch.setattr(worker_module, "_process_claimed_run", execute)
    await worker_module.process_run("run-1", None, None)  # type: ignore[arg-type]
    store.status = "running"
    store.approval = {"status": "approved"}
    await worker_module.process_run("run-1", None, None)  # type: ignore[arg-type]
    store.status = "running"
    store.origin = None
    await worker_module.process_run("run-1", None, None)  # type: ignore[arg-type]

    spans = exporter.get_finished_spans()
    assert len(spans) == 3
    assert len({span.context.trace_id for span in spans}) == 3
    assert [span.attributes["attempt.kind"] for span in spans] == [
        "initial",
        "approval_resume",
        "approval_resume",
    ]
    assert [len(span.links) for span in spans] == [1, 1, 0]
    assert all(span.parent is None for span in spans)
    assert all(span.attributes["run.id"] == "run-1" for span in spans)
    assert all(span.attributes["tenant.id"] == "tenant-1" for span in spans)
    assert all(span.attributes["run.status"] == "completed" for span in spans)
    assert spans[0].links[0].context.trace_id == int("1" * 32, 16)


@pytest.mark.asyncio
async def test_worker_passes_configured_model_capability_to_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """配置切换后，只有与已存 Flash Run 匹配的 Worker 能进入执行。"""
    claimed_with: list[str | None] = []
    executed: list[str] = []

    class FakeStore:
        async def claim(
            self, _run_id: str, *, stale_after_seconds: int, external_model_name: str | None
        ) -> bool:
            assert stale_after_seconds > 0
            claimed_with.append(external_model_name)
            return external_model_name == "deepseek-flash"

        async def get(self, _run_id: str) -> dict[str, Any]:
            return {
                "origin_traceparent": None,
                "tenant_id": "tenant-1",
                "approval": None,
                "steps": [],
                "status": "running",
                "model_provider": "deepseek",
                "model_name": "deepseek-flash",
                "prompt_version": "m5.4-v1",
            }

    monkeypatch.setattr(worker_module, "PostgresRunStore", lambda _engine: FakeStore())

    async def execute(
        run_id: str,
        _run: dict[str, Any],
        _store: Any,
        _engine: Any,
        _workflow: Any,
        _settings: ModelSettings,
    ) -> None:
        executed.append(run_id)

    monkeypatch.setattr(worker_module, "_process_claimed_run", execute)
    for provider, name in (
        ("demo", "deepseek-flash"),
        ("deepseek", "deepseek-v4-pro"),
        ("deepseek", "deepseek-flash"),
    ):
        settings = ModelSettings(
            _env_file=None,
            model_provider=provider,
            model_name=name,
            deepseek_api_key="test-only-secret-key",
        )
        await worker_module.process_run("run-flash", None, None, settings)  # type: ignore[arg-type]

    assert claimed_with == [None, "deepseek-v4-pro", "deepseek-flash"]
    assert executed == ["run-flash"]
