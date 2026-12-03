"""审批恢复必须把已保存版本的指令传到 Worker 模型装配入口。"""

from typing import Any
from uuid import UUID

import pytest
from forgeagent_worker import main as worker
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.llm import ModelSettings
from harness_core.workflows.approval import ApprovalGraphSnapshot
from platform_services.configuration.tool_catalog import get_adapter


@pytest.mark.asyncio
async def test_approval_replay_uses_run_pinned_prompt_after_version_disable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_version_id = str(UUID(int=1))
    prompt_id = str(UUID(int=2))
    echo_adapter = get_adapter("echo")
    assert echo_adapter is not None
    tool_binding = {
        "adapter_key": "echo",
        "arguments_schema": echo_adapter.arguments_schema,
        "timeout_seconds": 1.0,
    }
    loaded: list[tuple[str | None, str | None, ModelBinding]] = []
    built: list[tuple[ModelBinding | None, str | None, object]] = []
    finished: list[tuple[str, str | None]] = []

    class ConfigStore:
        async def load_for_run(
            self, version_id: str | None, tenant_id: str | None, binding: ModelBinding
        ) -> str:
            loaded.append((version_id, tenant_id, binding))
            return "旧版已停用但内容固定的系统指令"

    class ToolStore:
        async def load_for_run(
            self, version_id: str | None, tenant_id: str | None
        ) -> list[dict[str, object]]:
            assert (version_id, tenant_id) == (agent_version_id, "tenant-1")
            return [tool_binding]

    class Store:
        async def is_cancelled(self, run_id: str) -> bool:
            return False

        async def finish(self, run_id: str, status: str, result: str | None) -> bool:
            finished.append((status, result))
            return True

    class Loop:
        async def run(self, run_id: str, prompt: str, **kwargs: Any) -> str:
            assert kwargs["claimed"] is True
            assert kwargs["previous_steps"] == [{"kind": "model"}]
            return "已保存的审批草稿"

    async def context(*args: Any) -> None:
        return None

    async def graph(*args: Any) -> ApprovalGraphSnapshot:
        assert args[-1] == "approved"
        return ApprovalGraphSnapshot("completed", "approved")

    def build(
        store: Any,
        settings: ModelSettings | None,
        binding: ModelBinding | None,
        instructions: str | None,
        tool_versions: object,
        **kwargs: object,
    ) -> Loop:
        assert kwargs["tenant_id"] == "tenant-1"
        built.append((binding, instructions, tool_versions))
        return Loop()

    monkeypatch.setattr(worker, "PostgresAgentConfigStore", lambda engine: ConfigStore())
    monkeypatch.setattr(worker, "PostgresToolConfigStore", lambda engine: ToolStore())
    monkeypatch.setattr(worker, "_build_loop", build)
    monkeypatch.setattr(worker, "_build_context", context)
    monkeypatch.setattr(worker, "_advance_graph", graph)
    settings = ModelSettings(
        _env_file=None,
        model_provider="deepseek",
        model_name="deepseek-flash",
        deepseek_api_key="test-only-key",
    )
    await worker._process_claimed_run(
        "run-1",
        {
            "tenant_id": "tenant-1",
            "model_provider": "deepseek",
            "model_name": "deepseek-flash",
            "prompt_version": f"prompt-{prompt_id}",
            "agent_version_id": agent_version_id,
            "approval": {"status": "approved"},
            "steps": [{"kind": "model"}],
            "prompt": "生产分析 2026-12-01 A",
            "result": "已保存的审批草稿",
        },
        Store(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        settings,
    )

    assert loaded == [
        (
            agent_version_id,
            "tenant-1",
            ModelBinding("deepseek", "deepseek-flash", f"prompt-{prompt_id}", agent_version_id),
        )
    ]
    assert built == [
        (
            loaded[0][2],
            "旧版已停用但内容固定的系统指令",
            [tool_binding],
        )
    ]
    assert finished == [("completed", "已保存的审批草稿")]
