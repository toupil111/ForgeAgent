"""用存储和队列替身验证 Run 的 HTTP 协议，不依赖真实 PostgreSQL/Redis。"""

import asyncio
import re
from typing import Any
from uuid import UUID

import pytest
from fastapi import Request
from forgeagent_api.auth import Principal
from forgeagent_api.main import create_app
from forgeagent_api.runs import stream_events
from harness_core.application.model_binding import ModelBinding
from harness_core.application.runs import RunCommands
from shared_kernel.config import Settings


class FakeStore:
    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}

    async def create(
        self,
        run_id: str,
        prompt: str,
        *,
        tenant_id: str | None = None,
        created_by: str | None = None,
        origin_traceparent: str | None = None,
        model_binding: ModelBinding | None = None,
    ) -> None:
        binding = model_binding or ModelBinding.demo()
        self.runs[run_id] = {
            "id": run_id,
            "prompt": prompt,
            "status": "queued",
            "steps": [],
            "tenant_id": tenant_id,
            "created_by": created_by,
            "origin_traceparent": origin_traceparent,
            "model_provider": binding.provider,
            "model_name": binding.name,
            "prompt_version": binding.prompt_version,
        }

    async def get(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        return (
            run
            if run is not None and (tenant_id is None or run["tenant_id"] == tenant_id)
            else None
        )

    async def cancel(self, run_id: str, *, tenant_id: str | None = None) -> bool:
        run = await self.get(run_id, tenant_id=tenant_id)
        if run is None or run["status"] != "queued":
            return False
        run["status"] = "cancelled"
        return True

    async def events_after(
        self, run_id: str, after_id: int, *, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        if await self.get(run_id, tenant_id=tenant_id) is None:
            return []
        return [
            {"id": 1, "kind": "run_queued", "payload": {}},
            {"id": 2, "kind": "run_cancelled", "payload": {}},
        ][after_id:]


class FakeQueue:
    def __init__(self) -> None:
        self.items: list[str] = []

    async def enqueue(self, run_id: str) -> None:
        self.items.append(run_id)


def test_queue_failure_cancels_new_run() -> None:
    class BrokenQueue:
        async def enqueue(self, run_id: str) -> None:
            raise RuntimeError("queue unavailable")

    async def exercise() -> None:
        store = FakeStore()
        commands = RunCommands(store, BrokenQueue())
        try:
            await commands.create("test")
        except RuntimeError:
            pass
        else:
            raise AssertionError("Queue failure should be reported")
        assert len(store.runs) == 1
        assert next(iter(store.runs.values()))["status"] == "cancelled"

    asyncio.run(exercise())


@pytest.mark.asyncio
async def test_event_stream_stops_mid_batch_after_logout() -> None:
    """Logout between buffered SSE events must prevent delivery of the next event."""

    class RevocableIdentityStore:
        active = True

        async def session_is_active(self, session_hash: str) -> bool:
            assert session_hash == "a" * 64
            return self.active

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    app = create_app()
    identity = RevocableIdentityStore()
    app.state.identity_store = identity
    store = FakeStore()
    run_id = "00000000-0000-0000-0000-000000000001"
    await store.create(run_id, "report", tenant_id="test-tenant", created_by="test-admin")
    app.state.run_store = store
    request = Request(
        {"type": "http", "method": "GET", "path": f"/runs/{run_id}/events", "app": app},
        receive,
    )
    principal = Principal(
        user_id="test-admin",
        email="admin@example.test",
        tenant_id="test-tenant",
        tenant_name="Test",
        role="admin",
        csrf_token="csrf",
        session_hash="a" * 64,
    )
    response = await stream_events(UUID(run_id), request, None, principal)
    assert "event: run_queued" in await anext(response.body_iterator)
    identity.active = False
    with pytest.raises(StopAsyncIteration):
        await anext(response.body_iterator)


def test_run_api_creates_queries_cancels_and_streams_events(
    authenticated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Last-Event-ID=1 表示客户端已收到首个事件，续读只应看到后续事件。
    from forgeagent_api import model_selection

    monkeypatch.setattr(
        model_selection, "get_settings", lambda: Settings(_env_file=None, model_provider="demo")
    )

    async def exercise() -> None:
        app = create_app()
        store = FakeStore()
        queue = FakeQueue()
        app.state.run_store = store
        app.state.run_queue = queue

        async with authenticated_client(app) as client:
            options = await client.get("/runs/model-options")
            assert options.status_code == 200
            assert options.json() == {
                "options": [
                    {
                        "id": "demo",
                        "label": "本地规则演示",
                        "external": False,
                        "disclosure": None,
                    }
                ]
            }
            invalid = await client.post("/runs", json={"prompt": ""})
            assert invalid.status_code == 422
            assert (
                await client.post("/runs", json={"prompt": "A 产线", "model": "unknown"})
            ).status_code == 422
            assert (
                await client.post("/runs", json={"prompt": "A 产线", "model": "deepseek-flash"})
            ).status_code == 422
            assert (
                await client.post("/runs", json={"prompt": "A 产线", "deepseek_api_key": "x"})
            ).status_code == 422
            assert (
                await client.post("/runs", json={"prompt": "A 产线", "base_url": "https://bad"})
            ).status_code == 422

            supplied_trace_id = "1" * 32
            created = await client.post(
                "/runs",
                json={"prompt": "A 产线"},
                headers={"traceparent": f"00-{supplied_trace_id}-{'2' * 16}-01"},
            )
            assert created.status_code == 202
            run_id = created.json()["id"]
            assert str(UUID(run_id)) == run_id
            assert {
                field: created.json()[field]
                for field in ("model_provider", "model_name", "prompt_version")
            } == {
                "model_provider": "demo",
                "model_name": "manufacturing-demo",
                "prompt_version": "demo-rules-v1",
            }
            assert queue.items == [run_id]
            assert store.runs[run_id]["tenant_id"] == "test-tenant"
            assert store.runs[run_id]["created_by"] == "test-admin"
            assert (
                store.runs[run_id]["model_provider"],
                store.runs[run_id]["model_name"],
                store.runs[run_id]["prompt_version"],
            ) == ("demo", "manufacturing-demo", "demo-rules-v1")
            assert re.fullmatch(
                r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}",
                store.runs[run_id]["origin_traceparent"],
            )
            assert store.runs[run_id]["origin_traceparent"].split("-")[1] != supplied_trace_id

            queried = await client.get(f"/runs/{run_id}")
            assert queried.json()["status"] == "queued"
            assert {
                field: queried.json()[field]
                for field in ("model_provider", "model_name", "prompt_version")
            } == {
                "model_provider": "demo",
                "model_name": "manufacturing-demo",
                "prompt_version": "demo-rules-v1",
            }
            assert "origin_traceparent" not in queried.json()

            cancelled = await client.post(f"/runs/{run_id}/cancel")
            assert cancelled.json() == {"cancelled": True, "status": "cancelled"}
            again = await client.post(f"/runs/{run_id}/cancel")
            assert again.json() == {"cancelled": False, "status": "cancelled"}

            events = await client.get(f"/runs/{run_id}/events", headers={"Last-Event-ID": "1"})
            assert events.status_code == 200
            assert "event: run_cancelled" in events.text
            assert "event: run_queued" not in events.text

            missing = await client.get(f"/runs/{UUID(int=0)}")
            assert missing.status_code == 404

    asyncio.run(exercise())


@pytest.mark.asyncio
async def test_explicit_external_model_is_offered_and_bound_to_run(
    authenticated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from forgeagent_api import model_selection

    # API 只需要非密钥的部署开关；测试不实例化 Worker 凭据配置。
    settings = Settings(_env_file=None, model_provider="deepseek", model_name="deepseek-flash")
    monkeypatch.setattr(model_selection, "get_settings", lambda: settings)
    app = create_app()
    store = FakeStore()
    app.state.run_store = store
    app.state.run_queue = FakeQueue()

    async with authenticated_client(app) as client:
        offered = await client.get("/runs/model-options")
        assert offered.status_code == 200
        options = offered.json()["options"]
        assert [option["id"] for option in options] == ["demo", "deepseek-flash"]
        assert options[1]["external"] is True
        assert all(part in options[1]["disclosure"] for part in ("输入", "历史", "工具结果"))

        # 部署仅开放一个外部模型，另一个合法模型名也不得直接提交。
        assert (
            await client.post("/runs", json={"prompt": "分析", "model": "deepseek-v4-pro"})
        ).status_code == 422
        default_run = await client.post("/runs", json={"prompt": "分析"})
        assert default_run.status_code == 202
        assert store.runs[default_run.json()["id"]]["model_provider"] == "demo"
        created = await client.post("/runs", json={"prompt": "分析", "model": "deepseek-flash"})
        assert created.status_code == 202
        run_id = created.json()["id"]
        assert created.json()["model_name"] == "deepseek-flash"
        assert (
            store.runs[run_id]["model_provider"],
            store.runs[run_id]["model_name"],
            store.runs[run_id]["prompt_version"],
        ) == ("deepseek", "deepseek-flash", "m5.4-v1")

        # 历史 Run 按已保存值呈现，当前部署选项变化不改写身份。
        monkeypatch.setattr(
            model_selection, "get_settings", lambda: Settings(_env_file=None, model_provider="demo")
        )
        queried = await client.get(f"/runs/{run_id}")
        assert queried.json()["model_provider"] == "deepseek"
        assert queried.json()["model_name"] == "deepseek-flash"
        assert queried.json()["prompt_version"] == "m5.4-v1"
