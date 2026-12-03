"""真实 PostgreSQL 中验证账号、会话撤销及跨租户外键约束。"""

import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from platform_services.identity.repository import PostgresIdentityStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@pytest.fixture
async def identity_database() -> AsyncIterator[
    tuple[AsyncEngine, PostgresIdentityStore, tuple[str, str], tuple[str, str]]
]:
    engine = create_async_engine(get_settings().database_url)
    store = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:12]
    first = await store.create_tenant_admin(
        f"auth-a-{suffix}", "Tenant A", f"a-{suffix}@example.test", "tenant-a-password"
    )
    second = await store.create_tenant_admin(
        f"auth-b-{suffix}", "Tenant B", f"b-{suffix}@example.test", "tenant-b-password"
    )
    try:
        yield engine, store, first, second
    finally:
        async with engine.begin() as connection:
            tenants = {"a": first[0], "b": second[0]}
            await connection.execute(text("DELETE FROM runs WHERE tenant_id IN (:a, :b)"), tenants)
            await connection.execute(
                text("DELETE FROM sessions WHERE tenant_id IN (:a, :b)"), tenants
            )
            await connection.execute(text("DELETE FROM users WHERE tenant_id IN (:a, :b)"), tenants)
            await connection.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), tenants)
        await engine.dispose()


@pytest.mark.asyncio
async def test_login_session_expiry_revoke_and_disabled_user(
    identity_database: tuple[AsyncEngine, PostgresIdentityStore, tuple[str, str], tuple[str, str]],
) -> None:
    engine, store, first, _ = identity_database
    async with engine.connect() as connection:
        row = await connection.execute(
            text("SELECT password_hash FROM users WHERE id = :id"), {"id": first[1]}
        )
        assert "tenant-a-password" not in row.scalar_one()

    # Unknown account has same outcome as wrong password.
    assert await store.login("UNKNOWN@example.test", "tenant-a-password") is None
    async with engine.connect() as connection:
        row = await connection.execute(
            text("SELECT email FROM users WHERE id = :id"), {"id": first[1]}
        )
        email = row.scalar_one()
    assert await store.login(email, "wrong-password") is None
    logged_in = await store.login(email.upper(), "tenant-a-password")
    assert logged_in is not None
    token, principal = logged_in
    assert principal.tenant_id == first[0]
    assert principal.role == "admin"
    assert principal.email == email
    assert await store.resolve_session(token) == principal
    assert await store.session_is_active(principal.session_hash)

    await store.revoke_session(principal.session_hash)
    assert await store.resolve_session(token) is None
    assert not await store.session_is_active(principal.session_hash)

    again = await store.login(email, "tenant-a-password")
    assert again is not None
    token, principal = again
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE auth_sessions SET expires_at = now() - interval '1 second' "
                "WHERE token_hash = :hash"
            ),
            {"hash": principal.session_hash},
        )
    assert await store.resolve_session(token) is None

    active = await store.login(email, "tenant-a-password")
    assert active is not None
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET active = false WHERE id = :id"), {"id": first[1]}
        )
    assert await store.resolve_session(active[0]) is None
    assert await store.login(email, "tenant-a-password") is None


@pytest.mark.asyncio
async def test_database_rejects_wrong_creator_or_cross_tenant_session_run(
    identity_database: tuple[AsyncEngine, PostgresIdentityStore, tuple[str, str], tuple[str, str]],
) -> None:
    engine, store, first, second = identity_database
    viewer_id = await store.create_user(
        first[0], f"viewer-{uuid4().hex[:12]}@example.test", "viewer-password-123", "viewer"
    )
    assert viewer_id != first[1]
    session_id = str(uuid4())
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text("""INSERT INTO sessions (id, title, tenant_id, created_by)
                        VALUES (:id, 'wrong creator', :tenant_id, :created_by)"""),
                {"id": str(uuid4()), "tenant_id": first[0], "created_by": second[1]},
            )
    async with engine.begin() as connection:
        await connection.execute(
            text("""INSERT INTO sessions (id, title, tenant_id, created_by)
                    VALUES (:id, 'valid', :tenant_id, :created_by)"""),
            {"id": session_id, "tenant_id": first[0], "created_by": viewer_id},
        )
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text("""INSERT INTO runs (id, prompt, status, session_id,
                        turn_index, client_turn_id, tenant_id, created_by)
                        VALUES (:id, 'cross tenant', 'queued', :session_id,
                                1, :client_turn_id, :tenant_id, :created_by)"""),
                {
                    "id": str(uuid4()),
                    "session_id": session_id,
                    "client_turn_id": str(uuid4()),
                    "tenant_id": second[0],
                    "created_by": second[1],
                },
            )
    async with engine.connect() as connection:
        row = await connection.execute(
            text("SELECT tenant_id, created_by FROM sessions WHERE id = :id"), {"id": session_id}
        )
        assert tuple(row.one()) == (first[0], viewer_id)


@pytest.mark.asyncio
async def test_oidc_jit_sync_state_and_admin_lifecycle(
    identity_database: tuple[AsyncEngine, PostgresIdentityStore, tuple[str, str], tuple[str, str]],
) -> None:
    engine, store, first, _ = identity_database
    async with engine.connect() as connection:
        tenant_slug = (
            await connection.execute(
                text("SELECT slug FROM tenants WHERE id=:id"), {"id": first[0]}
            )
        ).scalar_one()

    await store.create_oidc_state("state-value", "nonce-value", "verifier-value")
    assert await store.consume_oidc_state("wrong-state") is None
    assert await store.consume_oidc_state("state-value") == ("nonce-value", "verifier-value")
    assert await store.consume_oidc_state("state-value") is None

    token, principal = await store.login_oidc(
        tenant_slug=tenant_slug,
        issuer="https://identity.example.test",
        subject="subject-1",
        email=f"oidc-{uuid4().hex[:8]}@example.test",
        role="viewer",
        session_seconds=900,
    )
    assert principal.auth_method == "oidc"
    assert (await store.resolve_session(token)) == principal
    users = await store.list_users(first[0])
    external = next(item for item in users if item["id"] == principal.user_id)
    assert external["auth_source"] == "oidc" and external["role"] == "viewer"

    # Role changes revoke the old local session and a new OIDC login receives the new role.
    _, updated = await store.login_oidc(
        tenant_slug=tenant_slug,
        issuer="https://identity.example.test",
        subject="subject-1",
        email=principal.email,
        role="operator",
        session_seconds=900,
    )
    assert updated.role == "operator"
    assert await store.resolve_session(token) is None

    disabled = await store.update_user(first[0], principal.user_id, role="operator", active=False)
    assert disabled is not None and disabled["active"] is False
    with pytest.raises(PermissionError):
        await store.login_oidc(
            tenant_slug=tenant_slug,
            issuer="https://identity.example.test",
            subject="subject-1",
            email=principal.email,
            role="operator",
            session_seconds=900,
        )

    with pytest.raises(ValueError, match="active admin"):
        await store.update_user(first[0], first[1], role="viewer", active=True)
