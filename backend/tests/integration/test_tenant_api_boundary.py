"""Use two real PostgreSQL tenants to exercise every Run data boundary through HTTP."""

import asyncio
import os
import re
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from forgeagent_api import model_selection
from forgeagent_api.main import create_app
from forgeagent_api.runs import stream_events
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from httpx import ASGITransport, AsyncClient
from platform_services.audit.repository import PostgresAuditStore
from platform_services.conversations.repository import PostgresConversationStore
from platform_services.files import LocalObjectStore
from platform_services.governance.repository import PostgresGovernanceStore
from platform_services.identity.repository import PostgresIdentityStore
from platform_services.workspace.queries import PostgresOperationsStore
from shared_kernel.config import Settings, get_settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


class FakeQueue:
    async def enqueue(self, _run_id: str) -> None:
        pass


@pytest.fixture
async def tenant_app(tmp_path: Path) -> AsyncIterator[tuple[object, AsyncEngine, dict[str, str]]]:
    engine = create_async_engine(get_settings().database_url)
    identities = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:12]
    a_email = f"tenant-a-{suffix}@example.test"
    b_email = f"tenant-b-{suffix}@example.test"
    a_tenant, a_admin = await identities.create_tenant_admin(
        f"boundary-a-{suffix}", "Tenant A", a_email, "tenant-a-password"
    )
    b_tenant, _b_admin = await identities.create_tenant_admin(
        f"boundary-b-{suffix}", "Tenant B", b_email, "tenant-b-password"
    )
    viewer_email = f"viewer-{suffix}@example.test"
    approver_email = f"approver-{suffix}@example.test"
    await identities.create_user(a_tenant, viewer_email, "viewer-password-123", "viewer")
    approver_id = await identities.create_user(
        a_tenant, approver_email, "approver-password-123", "approver"
    )
    app = create_app()
    app.state.identity_store = identities
    app.state.run_store = PostgresRunStore(engine)
    app.state.audit_store = PostgresAuditStore(engine)
    app.state.conversation_store = PostgresConversationStore(engine)
    app.state.operations_store = PostgresOperationsStore(engine)
    app.state.governance_store = PostgresGovernanceStore(engine)
    app.state.report_objects = LocalObjectStore(tmp_path / "reports")
    app.state.run_queue = FakeQueue()
    legacy_run_id = str(uuid4())
    await app.state.run_store.create(legacy_run_id, "legacy unowned")
    try:
        yield (
            app,
            engine,
            {
                "a_tenant": a_tenant,
                "a_admin": a_admin,
                "a_email": a_email,
                "b_tenant": b_tenant,
                "b_email": b_email,
                "viewer_email": viewer_email,
                "approver_email": approver_email,
                "approver_id": approver_id,
                "legacy_run_id": legacy_run_id,
            },
        )
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM report_deliveries WHERE tenant_id IN (:a, :b)"),
                {"a": a_tenant, "b": b_tenant},
            )
            await connection.execute(
                text("DELETE FROM reports WHERE tenant_id IN (:a, :b)"),
                {"a": a_tenant, "b": b_tenant},
            )
            await connection.execute(
                text("DELETE FROM runs WHERE tenant_id IN (:a, :b) OR id = :legacy"),
                {"a": a_tenant, "b": b_tenant, "legacy": legacy_run_id},
            )
            await connection.execute(
                text("DELETE FROM sessions WHERE tenant_id IN (:a, :b)"),
                {"a": a_tenant, "b": b_tenant},
            )
            await connection.execute(
                text("DELETE FROM users WHERE tenant_id IN (:a, :b)"),
                {"a": a_tenant, "b": b_tenant},
            )
            await connection.execute(
                text("DELETE FROM tenants WHERE id IN (:a, :b)"),
                {"a": a_tenant, "b": b_tenant},
            )
        await engine.dispose()


async def _login(client: AsyncClient, email: str, password: str) -> str:
    response = await client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return str(response.json()["csrf_token"])


@pytest.mark.asyncio
async def test_http_model_choice_is_saved_and_retry_survives_config_change(
    tenant_app: tuple[object, AsyncEngine, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, engine, ids = tenant_app
    monkeypatch.setattr(
        model_selection,
        "get_settings",
        lambda: Settings(_env_file=None, model_provider="deepseek", model_name="deepseek-flash"),
    )
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with (
        AsyncClient(transport=transport, base_url="http://test") as a,
        AsyncClient(transport=transport, base_url="http://test") as b,
    ):
        a_csrf = await _login(a, ids["a_email"], "tenant-a-password")
        await _login(b, ids["b_email"], "tenant-b-password")
        options = await a.get("/runs/model-options")
        assert [item["id"] for item in options.json()["options"]] == ["demo", "deepseek-flash"]
        session = await a.post(
            "/sessions", json={"title": "Model binding"}, headers={"X-CSRF-Token": a_csrf}
        )
        endpoint = f"/sessions/{session.json()['id']}/runs"
        body = {
            "prompt": "分析质量异常",
            "client_turn_id": str(uuid4()),
            "model": "deepseek-flash",
        }
        created = await a.post(endpoint, json=body, headers={"X-CSRF-Token": a_csrf})
        assert created.status_code == 202
        run_id = created.json()["id"]
        assert created.json()["model_name"] == "deepseek-flash"
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text("""SELECT model_provider, model_name, prompt_version
                            FROM runs WHERE id = :id"""),
                    {"id": run_id},
                )
            ).one()
        assert row == ("deepseek", "deepseek-flash", "m5.4-v1")
        assert (await a.get(f"/runs/{run_id}")).json()["model_name"] == "deepseek-flash"
        assert (await b.get(f"/runs/{run_id}")).status_code == 404

        monkeypatch.setattr(
            model_selection,
            "get_settings",
            lambda: Settings(_env_file=None, model_provider="demo"),
        )
        retry = await a.post(endpoint, json=body, headers={"X-CSRF-Token": a_csrf})
        assert retry.status_code == 202
        assert retry.json()["id"] == run_id
        unavailable = await a.post(
            endpoint,
            json={**body, "client_turn_id": str(uuid4())},
            headers={"X-CSRF-Token": a_csrf},
        )
        assert unavailable.status_code == 422


@pytest.mark.asyncio
async def test_tenant_scope_roles_audit_report_and_event_stream(
    tenant_app: tuple[object, AsyncEngine, dict[str, str]],
) -> None:
    app, engine, ids = tenant_app
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with (
        AsyncClient(transport=transport, base_url="http://test") as a,
        AsyncClient(transport=transport, base_url="http://test") as b,
        AsyncClient(transport=transport, base_url="http://test") as viewer,
        AsyncClient(transport=transport, base_url="http://test") as approver,
    ):
        assert (await a.get("/sessions")).status_code == 401
        a_csrf = await _login(a, ids["a_email"], "tenant-a-password")
        b_csrf = await _login(b, ids["b_email"], "tenant-b-password")
        await _login(viewer, ids["viewer_email"], "viewer-password-123")
        approver_csrf = await _login(approver, ids["approver_email"], "approver-password-123")

        assert (await a.post("/sessions", json={"title": "No CSRF"})).status_code == 403
        a_session = await a.post(
            "/sessions", json={"title": "A scope"}, headers={"X-CSRF-Token": a_csrf}
        )
        b_session = await b.post(
            "/sessions", json={"title": "B scope"}, headers={"X-CSRF-Token": b_csrf}
        )
        assert a_session.status_code == b_session.status_code == 201
        a_session_id, b_session_id = a_session.json()["id"], b_session.json()["id"]
        assert [row["id"] for row in (await a.get("/sessions")).json()["items"]] == [a_session_id]
        assert [row["id"] for row in (await b.get("/sessions")).json()["items"]] == [b_session_id]
        assert (await a.get(f"/sessions/{b_session_id}")).status_code == 404
        assert (await b.get(f"/sessions/{a_session_id}/runs")).status_code == 404

        turn_idempotency_key = str(uuid4())
        turn = await a.post(
            f"/sessions/{a_session_id}/runs",
            json={"prompt": "生产分析 2026-12-01 A", "client_turn_id": turn_idempotency_key},
            headers={"X-CSRF-Token": a_csrf},
        )
        assert turn.status_code == 202
        assert "origin_traceparent" not in turn.json()
        run_id = turn.json()["id"]
        # A browser-supplied traceparent must not become the persisted origin.
        forged_traceparent = "00-" + "f" * 32 + "-" + "e" * 16 + "-01"
        standalone = await a.post(
            "/runs",
            json={"prompt": "standalone analysis"},
            headers={"X-CSRF-Token": a_csrf, "traceparent": forged_traceparent},
        )
        assert standalone.status_code == 202
        assert "origin_traceparent" not in standalone.json()
        assert "origin_traceparent" not in (await a.get(f"/runs/{run_id}")).json()
        listed_turns = (await a.get(f"/sessions/{a_session_id}/runs")).json()["items"]
        assert listed_turns and "origin_traceparent" not in listed_turns[0]
        async with engine.connect() as connection:
            for table, record_id in (
                ("sessions", a_session_id),
                ("runs", run_id),
                ("runs", standalone.json()["id"]),
            ):
                # Table names are constants; bound IDs prove each public create path
                # persisted the authenticated actor and tenant.
                ownership = (
                    await connection.execute(
                        text(
                            f"SELECT tenant_id, created_by, origin_traceparent "
                            f"FROM {table} WHERE id = :id"
                        )
                        if table == "runs"
                        else text("SELECT tenant_id, created_by FROM sessions WHERE id = :id"),
                        {"id": record_id},
                    )
                ).one()
                assert tuple(ownership)[:2] == (ids["a_tenant"], ids["a_admin"])
                if table == "runs":
                    assert re.fullmatch(
                        r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}",
                        ownership.origin_traceparent,
                    )
                    assert ownership.origin_traceparent != forged_traceparent
            legacy = await connection.execute(
                text("SELECT origin_traceparent FROM runs WHERE id = :id"),
                {"id": ids["legacy_run_id"]},
            )
            assert legacy.scalar_one() is None
            original = await connection.execute(
                text("SELECT origin_traceparent FROM runs WHERE id = :id"),
                {"id": run_id},
            )
            original_traceparent = original.scalar_one()
        retry = await a.post(
            f"/sessions/{a_session_id}/runs",
            json={"prompt": "生产分析 2026-12-01 A", "client_turn_id": turn_idempotency_key},
            headers={"X-CSRF-Token": a_csrf, "traceparent": forged_traceparent},
        )
        assert retry.status_code == 202 and retry.json()["id"] == run_id
        assert "origin_traceparent" not in retry.json()
        async with engine.connect() as connection:
            unchanged = await connection.execute(
                text("SELECT origin_traceparent FROM runs WHERE id = :id"),
                {"id": run_id},
            )
            assert unchanged.scalar_one() == original_traceparent
        b_turn = await b.post(
            f"/sessions/{b_session_id}/runs",
            json={"prompt": "other tenant run", "client_turn_id": str(uuid4())},
            headers={"X-CSRF-Token": b_csrf},
        )
        assert b_turn.status_code == 202
        b_run_id = b_turn.json()["id"]
        denied_turn = await b.post(
            f"/sessions/{a_session_id}/runs",
            json={"prompt": "cross tenant", "client_turn_id": str(uuid4())},
            headers={"X-CSRF-Token": b_csrf},
        )
        assert denied_turn.status_code == 404
        assert (await viewer.post("/sessions", json={"title": "forbidden"})).status_code == 403
        assert (await viewer.get(f"/runs/{run_id}")).status_code == 200
        assert (await viewer.post(f"/runs/{run_id}/cancel")).status_code == 403
        assert (
            await viewer.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
        ).status_code == 403
        # Unknown IDs and foreign-tenant IDs are concealed before role checks.
        assert (
            await viewer.post(
                f"/sessions/{b_session_id}/runs",
                json={"prompt": "cross tenant", "client_turn_id": str(uuid4())},
            )
        ).status_code == 404
        assert (await viewer.post(f"/runs/{b_run_id}/cancel")).status_code == 404
        assert (
            await b.get(f"/runs/{run_id}", headers={"X-Tenant-ID": ids["a_tenant"]})
        ).status_code == 404
        assert (
            await viewer.post(f"/runs/{b_run_id}/approval", json={"decision": "approved"})
        ).status_code == 404
        assert (
            await approver.post(
                f"/runs/{b_run_id}/approval",
                json={"decision": "approved"},
                headers={"X-CSRF-Token": approver_csrf},
            )
        ).status_code == 404

        for path in (
            f"/runs/{run_id}",
            f"/runs/{run_id}/audit",
            f"/runs/{run_id}/report.xlsx",
            f"/runs/{run_id}/events/history",
            f"/runs/{run_id}/events",
            f"/runs/{ids['legacy_run_id']}",
        ):
            assert (await b.get(path)).status_code == 404, path
        assert (await a.get(f"/runs/{ids['legacy_run_id']}")).status_code == 404
        assert (
            await b.post(f"/runs/{run_id}/cancel", headers={"X-CSRF-Token": b_csrf})
        ).status_code == 404
        assert (
            await b.post(
                f"/runs/{run_id}/approval",
                json={"decision": "approved"},
                headers={"X-CSRF-Token": b_csrf},
            )
        ).status_code == 404

        worker = app.state.run_store
        assert await worker.claim(run_id)
        await worker.record_step(
            run_id,
            1,
            "tool",
            "completed",
            {
                "name": "manufacturing_daily_analysis",
                "result": {
                    "date": "2026-12-01",
                    "line_id": "A",
                    "found": True,
                    "production": {
                        "planned_quantity": 180,
                        "produced_quantity": 170,
                        "good_quantity": 161,
                        "downtime_minutes": 30,
                        "attainment_percent": "94.44",
                        "first_pass_yield_percent": "94.71",
                    },
                    "quality": None,
                    "equipment": None,
                    "issues": [],
                },
            },
        )
        assert await worker.request_approval(run_id, "draft")
        decision = await approver.post(
            f"/runs/{run_id}/approval",
            json={"decision": "approved"},
            headers={"X-CSRF-Token": approver_csrf},
        )
        assert decision.status_code == 202 and decision.json()["accepted"]
        assert await worker.claim(run_id)
        assert await worker.finish(run_id, "completed", "approved answer")
        downloaded = await a.get(f"/runs/{run_id}/report.xlsx")
        assert downloaded.status_code == 200
        assert downloaded.content.startswith(b"PK")
        audit = (await a.get(f"/runs/{run_id}/audit")).json()["items"]
        assert [row["action"] for row in audit] == ["report_generated", "approval_decided"]
        assert audit[0]["actor"] == ids["a_admin"]
        assert audit[1]["actor"] == ids["approver_id"]
        assert (await b.get(f"/runs/{run_id}/audit")).status_code == 404
        assert [row["run_id"] for row in (await a.get("/operations/reports")).json()["items"]] == [
            run_id
        ]
        assert (await b.get("/operations/reports")).json()["items"] == []
        assert [
            row["run_id"] for row in (await a.get("/operations/approvals")).json()["items"]
        ] == [run_id]
        assert (await b.get("/operations/approvals")).json()["items"] == []
        events = await a.get(f"/runs/{run_id}/events")
        assert events.status_code == 200 and "event: approval_decided" in events.text


@pytest.mark.asyncio
async def test_tenant_filters_apply_before_each_list_page(
    tenant_app: tuple[object, AsyncEngine, dict[str, str]],
) -> None:
    app, _engine, ids = tenant_app
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with (
        AsyncClient(transport=transport, base_url="http://test") as a,
        AsyncClient(transport=transport, base_url="http://test") as b,
    ):
        a_csrf = await _login(a, ids["a_email"], "tenant-a-password")
        b_csrf = await _login(b, ids["b_email"], "tenant-b-password")
        session_ids: dict[str, set[str]] = {"a": set(), "b": set()}
        approval_ids: dict[str, set[str]] = {"a": set(), "b": set()}
        for client, csrf, tenant in ((a, a_csrf, "a"), (b, b_csrf, "b")):
            for index in range(2):
                session = await client.post(
                    "/sessions",
                    json={"title": f"{tenant} page {index}"},
                    headers={"X-CSRF-Token": csrf},
                )
                assert session.status_code == 201
                session_ids[tenant].add(session.json()["id"])
                run = await client.post(
                    "/runs",
                    json={"prompt": f"{tenant} approval {index}"},
                    headers={"X-CSRF-Token": csrf},
                )
                assert run.status_code == 202
                run_id = run.json()["id"]
                assert await app.state.run_store.claim(run_id)
                assert await app.state.run_store.request_approval(run_id, "draft")
                approval_ids[tenant].add(run_id)

        for client, tenant in ((a, "a"), (b, "b")):
            seen_sessions: set[str] = set()
            seen_approvals: set[str] = set()
            cursor: str | None = None
            while True:
                page = await client.get(
                    "/sessions", params={"limit": 1, **({"cursor": cursor} if cursor else {})}
                )
                assert page.status_code == 200
                seen_sessions.update(item["id"] for item in page.json()["items"])
                cursor = page.json()["next_cursor"]
                if cursor is None:
                    break
            cursor = None
            while True:
                page = await client.get(
                    "/operations/approvals",
                    params={"limit": 1, **({"cursor": cursor} if cursor else {})},
                )
                assert page.status_code == 200
                seen_approvals.update(item["run_id"] for item in page.json()["items"])
                cursor = page.json()["next_cursor"]
                if cursor is None:
                    break
            assert seen_sessions == session_ids[tenant]
            assert seen_approvals == approval_ids[tenant]

        a_first = await a.get("/operations/approvals", params={"limit": 1})
        a_cursor = a_first.json()["next_cursor"]
        assert a_cursor is not None
        # Operations cursors bind both the filter and tenant; a copied cursor is unusable.
        assert (
            await b.get("/operations/approvals", params={"limit": 1, "cursor": a_cursor})
        ).status_code == 422


@pytest.mark.asyncio
async def test_existing_event_stream_stops_after_logout(
    tenant_app: tuple[object, AsyncEngine, dict[str, str]],
) -> None:
    app, _engine, ids = tenant_app
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, ids["a_email"], "tenant-a-password")
        run = await client.post(
            "/runs", json={"prompt": "SSE revocation"}, headers={"X-CSRF-Token": csrf}
        )
        assert run.status_code == 202
        run_id = run.json()["id"]
        assert await app.state.run_store.claim(run_id)
        principal = await app.state.identity_store.resolve_session(
            client.cookies.get("forgeagent_session")
        )
        assert principal is not None

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": f"/runs/{run_id}/events",
                "headers": [],
                "query_string": b"",
                "app": app,
            },
            receive=receive,
        )
        response = await stream_events(UUID(run_id), request, None, principal)
        first = await asyncio.wait_for(anext(response.body_iterator), timeout=2)
        assert "event: run_queued" in first
        assert (
            await client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
        ).status_code == 204
        # The second event was already selected in the batch; revocation is checked
        # again before yielding it to the established SSE connection.
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(response.body_iterator), timeout=2)
