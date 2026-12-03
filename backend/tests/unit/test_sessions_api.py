"""用会话与队列替身验证 M4 HTTP 契约，避免单元测试依赖数据库。"""

import re
from typing import Any
from uuid import UUID, uuid4

import pytest
from forgeagent_api.main import create_app
from harness_core.application.model_binding import ModelBinding, ModelUnavailableError
from shared_kernel.config import Settings

TEST_TENANT_ID = "test-tenant"
TEST_USER_ID = "test-admin"


class FakeConversationStore:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.by_key: dict[tuple[str, str], str] = {}
        self.last_list: tuple[int, str | None] | None = None
        self.last_turn_list: tuple[str, int, int | None] | None = None

    async def create_session(
        self, title: str = "新会话", *, tenant_id: str, created_by: str
    ) -> dict[str, Any]:
        session_id = str(uuid4())
        session = {
            "id": session_id,
            "title": title,
            "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-01T00:00:00Z",
            "tenant_id": tenant_id,
            "created_by": created_by,
        }
        self.sessions[session_id] = session
        return session

    async def get_session(self, session_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        session = self.sessions.get(session_id)
        return session if session is not None and session["tenant_id"] == tenant_id else None

    async def list_sessions(
        self, limit: int = 30, cursor: str | None = None, *, tenant_id: str
    ) -> dict[str, Any]:
        self.last_list = (limit, cursor)
        if cursor == "invalid":
            raise ValueError("bad cursor")
        return {
            "items": [item for item in self.sessions.values() if item["tenant_id"] == tenant_id][
                :limit
            ],
            "next_cursor": None,
        }

    async def create_run(
        self,
        session_id: str,
        run_id: str,
        prompt: str,
        client_turn_id: str,
        *,
        tenant_id: str,
        created_by: str,
        origin_traceparent: str | None = None,
        model_binding: ModelBinding | None = None,
        agent_version_id: str | None = None,
        enforce_model_availability: bool = False,
        allowed_external_model_name: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        if await self.get_session(session_id, tenant_id=tenant_id) is None:
            raise LookupError("missing session")
        if not prompt:
            raise ValueError("empty prompt")
        binding = model_binding or ModelBinding.demo()
        key = (session_id, client_turn_id)
        prior = self.by_key.get(key)
        if prior is not None:
            run = self.runs[prior]
            if run["prompt"] != prompt or (
                run["model_provider"],
                run["model_name"],
                run["prompt_version"],
            ) != (binding.provider, binding.name, binding.prompt_version):
                raise ValueError("client_turn_id used with another prompt or model")
            return self._summary(run), False
        if (
            enforce_model_availability
            and binding.provider == "deepseek"
            and binding.name != allowed_external_model_name
        ):
            raise ModelUnavailableError("Selected model is unavailable")
        if any(
            run["session_id"] == session_id
            and run["status"] in {"queued", "running", "waiting_approval"}
            for run in self.runs.values()
        ):
            raise ValueError("Session already has an active Run")
        turn_index = sum(run["session_id"] == session_id for run in self.runs.values()) + 1
        run = {
            "id": run_id,
            "session_id": session_id,
            "turn_index": turn_index,
            "client_turn_id": client_turn_id,
            "prompt": prompt,
            "status": "queued",
            "result": None,
            "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-01T00:00:00Z",
            "approval_status": None,
            "tenant_id": tenant_id,
            "created_by": created_by,
            "origin_traceparent": origin_traceparent,
            "model_provider": binding.provider,
            "model_name": binding.name,
            "prompt_version": binding.prompt_version,
        }
        self.runs[run_id] = run
        self.by_key[key] = run_id
        return self._summary(run), True

    @staticmethod
    def _summary(run: dict[str, Any]) -> dict[str, Any]:
        return {
            name: run[name]
            for name in (
                "id",
                "status",
                "session_id",
                "turn_index",
                "model_provider",
                "model_name",
                "prompt_version",
            )
        }

    async def list_runs(
        self,
        session_id: str,
        limit: int = 30,
        before_turn: int | None = None,
        *,
        tenant_id: str,
    ) -> dict[str, Any] | None:
        self.last_turn_list = (session_id, limit, before_turn)
        if await self.get_session(session_id, tenant_id=tenant_id) is None:
            return None
        items = [
            run
            for run in self.runs.values()
            if run["session_id"] == session_id
            and run["tenant_id"] == tenant_id
            and (before_turn is None or run["turn_index"] < before_turn)
        ]
        items.sort(key=lambda run: run["turn_index"], reverse=True)
        return {"items": items[:limit], "next_before_turn": None}


class FakeQueue:
    def __init__(self, fail: bool = False) -> None:
        self.items: list[str] = []
        self.fail = fail

    async def enqueue(self, run_id: str) -> None:
        if self.fail:
            raise RuntimeError("Redis unavailable")
        self.items.append(run_id)


@pytest.mark.asyncio
async def test_session_api_creates_lists_and_reads_with_pagination_arguments(
    authenticated_client,
) -> None:
    app = create_app()
    store = FakeConversationStore()
    app.state.conversation_store = store
    app.state.run_queue = FakeQueue()
    async with authenticated_client(app) as client:
        created = await client.post("/sessions", json={"title": "A 产线日报"})
        assert created.status_code == 201
        session_id = created.json()["id"]
        assert str(UUID(session_id)) == session_id
        assert store.sessions[session_id]["tenant_id"] == TEST_TENANT_ID
        assert store.sessions[session_id]["created_by"] == TEST_USER_ID

        listed = await client.get("/sessions", params={"limit": 1, "cursor": "older"})
        assert listed.status_code == 200
        assert listed.json()["items"][0]["id"] == session_id
        assert listed.json()["next_cursor"] is None
        assert store.last_list == (1, "older")

        found = await client.get(f"/sessions/{session_id}")
        assert found.json()["title"] == "A 产线日报"
        turns = await client.get(
            f"/sessions/{session_id}/runs", params={"limit": 2, "before_turn": 3}
        )
        assert turns.json() == {"items": [], "next_before_turn": None}
        assert store.last_turn_list == (session_id, 2, 3)

        missing = await client.get(f"/sessions/{UUID(int=0)}")
        missing_turns = await client.get(f"/sessions/{UUID(int=0)}/runs")
        assert missing.status_code == missing_turns.status_code == 404
        assert (await client.get("/sessions", params={"limit": 0})).status_code == 422
        assert (await client.get("/sessions", params={"cursor": "invalid"})).status_code == 422
        assert (
            await client.get(f"/sessions/{session_id}/runs", params={"before_turn": 0})
        ).status_code == 422


@pytest.mark.asyncio
async def test_session_run_is_idempotent_and_active_turn_blocks_new_key(
    authenticated_client,
) -> None:
    app = create_app()
    store = FakeConversationStore()
    queue = FakeQueue()
    app.state.conversation_store = store
    app.state.run_queue = queue
    session = await store.create_session(tenant_id=TEST_TENANT_ID, created_by=TEST_USER_ID)
    endpoint = f"/sessions/{session['id']}/runs"
    client_turn_id = str(uuid4())
    body = {"prompt": "生产分析 2026-12-01 A", "client_turn_id": client_turn_id}
    async with authenticated_client(app) as client:
        supplied_trace_id = "1" * 32
        first = await client.post(
            endpoint,
            json=body,
            headers={"traceparent": f"00-{supplied_trace_id}-{'2' * 16}-01"},
        )
        repeat = await client.post(endpoint, json=body)
        changed_prompt = await client.post(endpoint, json={**body, "prompt": "其他问题"})
        another_active = await client.post(endpoint, json={**body, "client_turn_id": str(uuid4())})
        assert first.status_code == repeat.status_code == 202
        assert {
            field: first.json()[field]
            for field in ("model_provider", "model_name", "prompt_version")
        } == {
            "model_provider": "demo",
            "model_name": "manufacturing-demo",
            "prompt_version": "demo-rules-v1",
        }
        assert store.runs[first.json()["id"]]["tenant_id"] == TEST_TENANT_ID
        assert store.runs[first.json()["id"]]["created_by"] == TEST_USER_ID
        assert re.fullmatch(
            r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}",
            store.runs[first.json()["id"]]["origin_traceparent"],
        )
        assert (
            store.runs[first.json()["id"]]["origin_traceparent"].split("-")[1] != supplied_trace_id
        )
        assert first.json() == repeat.json()
        assert changed_prompt.status_code == another_active.status_code == 409
        assert queue.items == [first.json()["id"], first.json()["id"]]

        listed = await client.get(endpoint)
        assert len(listed.json()["items"]) == 1
        assert listed.json()["items"][0]["turn_index"] == 1
        store.runs[first.json()["id"]]["status"] = "waiting_approval"
        still_blocked = await client.post(endpoint, json={**body, "client_turn_id": str(uuid4())})
        assert still_blocked.status_code == 409

        store.runs[first.json()["id"]]["status"] = "completed"
        completed_retry = await client.post(endpoint, json=body)
        assert completed_retry.json()["id"] == first.json()["id"]
        assert queue.items == [first.json()["id"], first.json()["id"]]
        second = await client.post(endpoint, json={**body, "client_turn_id": str(uuid4())})
        assert second.status_code == 202
        assert second.json()["turn_index"] == 2
        assert len(store.runs) == 2


@pytest.mark.asyncio
async def test_session_run_rejects_same_turn_key_with_changed_model(
    authenticated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from forgeagent_api import model_selection

    settings = Settings(_env_file=None, model_provider="deepseek", model_name="deepseek-flash")
    monkeypatch.setattr(model_selection, "get_settings", lambda: settings)
    app = create_app()
    store = FakeConversationStore()
    queue = FakeQueue()
    app.state.conversation_store = store
    app.state.run_queue = queue
    session = await store.create_session(tenant_id=TEST_TENANT_ID, created_by=TEST_USER_ID)
    endpoint = f"/sessions/{session['id']}/runs"
    body = {
        "prompt": "生产分析 2026-12-01 A",
        "client_turn_id": str(uuid4()),
        "model": "deepseek-flash",
    }

    async with authenticated_client(app) as client:
        unavailable = await client.post(endpoint, json={**body, "model": "deepseek-v4-pro"})
        unknown = await client.post(endpoint, json={**body, "model": "unknown"})
        key_field = await client.post(endpoint, json={**body, "deepseek_api_key": "x"})
        endpoint_field = await client.post(endpoint, json={**body, "base_url": "https://bad"})
        assert [
            response.status_code for response in (unavailable, unknown, key_field, endpoint_field)
        ] == [
            422,
            422,
            422,
            422,
        ]

        created = await client.post(endpoint, json=body)
        repeated = await client.post(endpoint, json=body)
        changed_model = await client.post(endpoint, json={**body, "model": "demo"})
        assert created.status_code == repeated.status_code == 202
        assert created.json() == repeated.json()
        assert created.json()["model_provider"] == "deepseek"
        assert created.json()["model_name"] == "deepseek-flash"
        assert created.json()["prompt_version"] == "m5.4-v1"
        assert changed_model.status_code == 409
        assert len(store.runs) == 1
        assert queue.items == [created.json()["id"], created.json()["id"]]

        # 部署停止提供 Flash 后，同一幂等请求仍应读回原 Run，不能改绑 demo；
        # 新幂等键则不能借重试通道创建一个已停用的外部模型任务。
        monkeypatch.setattr(
            model_selection, "get_settings", lambda: Settings(_env_file=None, model_provider="demo")
        )
        retry_after_config_change = await client.post(endpoint, json=body)
        new_after_config_change = await client.post(
            endpoint, json={**body, "client_turn_id": str(uuid4())}
        )
        assert retry_after_config_change.status_code == 202
        assert retry_after_config_change.json() == created.json()
        assert new_after_config_change.status_code == 422
        assert len(store.runs) == 1


@pytest.mark.asyncio
async def test_session_run_validates_input_and_keeps_queued_when_queue_fails(
    authenticated_client,
) -> None:
    app = create_app()
    store = FakeConversationStore()
    app.state.conversation_store = store
    app.state.run_queue = FakeQueue(fail=True)
    session = await store.create_session(tenant_id=TEST_TENANT_ID, created_by=TEST_USER_ID)
    endpoint = f"/sessions/{session['id']}/runs"
    async with authenticated_client(app) as client:
        trimmed = await client.post("/sessions", json={"title": "  A 产线  "})
        assert trimmed.json()["title"] == "A 产线"
        assert (await client.post("/sessions", json={"title": ""})).status_code == 422
        assert (await client.post("/sessions", json={"title": "   "})).status_code == 422
        assert (
            await client.post(endpoint, json={"prompt": "", "client_turn_id": str(uuid4())})
        ).status_code == 422
        assert (
            await client.post(endpoint, json={"prompt": "   ", "client_turn_id": str(uuid4())})
        ).status_code == 422
        assert (
            await client.post(endpoint, json={"prompt": "ok", "client_turn_id": "bad"})
        ).status_code == 422
        assert (
            await client.post(
                f"/sessions/{UUID(int=0)}/runs",
                json={"prompt": "ok", "client_turn_id": str(uuid4())},
            )
        ).status_code == 404
        valid = await client.post(
            endpoint, json={"prompt": "  生产日报 2026-12-01 A  ", "client_turn_id": str(uuid4())}
        )
        assert valid.status_code == 202
        assert valid.json()["status"] == "queued"
        assert store.runs[valid.json()["id"]]["status"] == "queued"
        assert store.runs[valid.json()["id"]]["prompt"] == "生产日报 2026-12-01 A"


class FakeRunStore:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.events = [
            {"id": number, "kind": "step_recorded", "payload": {"sequence": number}}
            for number in range(1, 106)
        ]

    async def get(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        assert tenant_id == TEST_TENANT_ID
        return {"id": run_id} if run_id == self.run_id else None

    async def events_after(
        self, run_id: str, after_id: int, *, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        assert tenant_id == TEST_TENANT_ID
        return [event for event in self.events if event["id"] > after_id][:100]


@pytest.mark.asyncio
async def test_event_history_uses_global_event_id_as_cursor(authenticated_client) -> None:
    app = create_app()
    run_id = str(uuid4())
    app.state.run_store = FakeRunStore(run_id)
    async with authenticated_client(app) as client:
        first = await client.get(f"/runs/{run_id}/events/history")
        assert first.status_code == 200
        assert len(first.json()["items"]) == 100
        assert first.json()["next_after_id"] == 100
        second = await client.get(f"/runs/{run_id}/events/history", params={"after_id": 100})
        assert [event["id"] for event in second.json()["items"]] == [101, 102, 103, 104, 105]
        assert second.json()["next_after_id"] is None
        assert (
            await client.get(f"/runs/{run_id}/events/history", params={"after_id": -1})
        ).status_code == 422
        assert (await client.get(f"/runs/{uuid4()}/events/history")).status_code == 404
