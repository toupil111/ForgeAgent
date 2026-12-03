"""认证 Cookie、角色与 CSRF 的 HTTP 契约，不依赖真实数据库。"""

import pytest
from fastapi import Depends, FastAPI, Request
from forgeagent_api.auth import (
    Principal,
    current_principal,
    require_csrf,
    require_role,
    router,
    session_is_active,
)
from httpx import ASGITransport, AsyncClient
from platform_services.identity.oidc import (
    OidcAuthorization,
    OidcClient,
    OidcConfig,
    VerifiedOidcIdentity,
)


class FakeIdentityStore:
    def __init__(self, role: str = "operator") -> None:
        self.role = role
        self.revoked = False

    def principal(self) -> Principal:
        return Principal(
            user_id="user-1",
            email="person@example.test",
            tenant_id="tenant-1",
            tenant_name="演示租户",
            role=self.role,  # type: ignore[arg-type]
            csrf_token="csrf-value",
            session_hash="a" * 64,
        )

    async def login(self, email: str, password: str) -> tuple[str, Principal] | None:
        if email == "person@example.test" and password == "correct password":
            return "random-cookie-token", self.principal()
        return None

    async def resolve_session(self, token: str | None) -> Principal | None:
        return self.principal() if token == "random-cookie-token" and not self.revoked else None

    async def session_is_active(self, session_hash: str) -> bool:
        return session_hash == "a" * 64 and not self.revoked

    async def revoke_session(self, session_hash: str) -> None:
        assert session_hash == "a" * 64
        self.revoked = True

    async def create_oidc_state(
        self, state: str, nonce: str, code_verifier: str, *, seconds: int = 600
    ) -> None:
        self.oidc_state = (state, nonce, code_verifier, seconds)

    async def consume_oidc_state(self, state: str) -> tuple[str, str] | None:
        saved = getattr(self, "oidc_state", None)
        if saved is None or saved[0] != state:
            return None
        del self.oidc_state
        return saved[1], saved[2]

    async def login_oidc(self, **kwargs: object) -> tuple[str, Principal]:
        principal = self.principal()
        return "oidc-cookie-token", Principal(
            user_id=principal.user_id,
            email=principal.email,
            tenant_id=principal.tenant_id,
            tenant_name=principal.tenant_name,
            role=principal.role,
            csrf_token=principal.csrf_token,
            session_hash=principal.session_hash,
            auth_method="oidc",
        )


def make_app(store: FakeIdentityStore) -> FastAPI:
    app = FastAPI()
    app.state.identity_store = store
    app.include_router(router)

    @app.post("/write")
    async def write(
        request: Request, principal: Principal = Depends(current_principal)
    ) -> dict[str, str]:
        require_csrf(request, principal)
        return {"tenant_id": principal.tenant_id}

    @app.post("/approve")
    async def approve(
        request: Request,
        principal: Principal = Depends(require_role("approver", "admin")),
    ) -> dict[str, str]:
        require_csrf(request, principal)
        return {"actor": principal.user_id}

    @app.get("/stream-check")
    async def stream_check(
        request: Request, principal: Principal = Depends(current_principal)
    ) -> dict[str, bool]:
        return {"active": await session_is_active(request, principal)}

    return app


class FakeOidcClient(OidcClient):
    """Avoid network calls while preserving the production client's route contract."""

    def __init__(self, config: OidcConfig) -> None:
        self.config = config
        self.callback: tuple[str, str, str] | None = None

    async def authorization(self) -> OidcAuthorization:
        return OidcAuthorization(
            "https://identity.example.test/authorize?state=state-value-123456",
            "state-value-123456",
            "nonce-value",
            "verifier-value",
        )

    async def verify_callback(
        self, *, code: str, nonce: str, code_verifier: str
    ) -> VerifiedOidcIdentity:
        self.callback = (code, nonce, code_verifier)
        return VerifiedOidcIdentity(
            "https://identity.example.test", "subject-1", "person@example.test", "operator"
        )


def configure_oidc(app: FastAPI) -> FakeOidcClient:
    config = OidcConfig(
        discovery_url="https://identity.example.test/.well-known/openid-configuration",
        client_id="forgeagent",
        client_secret="test-only-secret",
        redirect_uri="https://forgeagent.example.test/auth/oidc/callback",
        tenant_slug="tenant-a",
        groups_claim="groups",
        admin_group=None,
        approver_group=None,
        operator_group="forgeagent-operators",
        session_seconds=3600,
    )
    client = FakeOidcClient(config)
    app.state.oidc_config = config
    app.state.oidc_client = client
    return client


@pytest.mark.asyncio
async def test_login_me_csrf_role_and_logout() -> None:
    store = FakeIdentityStore()
    async with AsyncClient(
        transport=ASGITransport(app=make_app(store)), base_url="http://test"
    ) as client:
        assert (await client.get("/auth/me")).status_code == 401
        invalid = await client.post(
            "/auth/login", json={"email": "person@example.test", "password": "wrong"}
        )
        assert invalid.status_code == 401
        assert "set-cookie" not in invalid.headers

        logged_in = await client.post(
            "/auth/login",
            json={"email": "person@example.test", "password": "correct password"},
        )
        assert logged_in.status_code == 200
        cookie = logged_in.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        assert "csrf-value" == logged_in.json()["csrf_token"]
        assert logged_in.json()["auth_method"] == "local"
        assert "session_hash" not in logged_in.json()
        assert (await client.get("/auth/me")).json()["role"] == "operator"
        assert (await client.get("/stream-check")).json() == {"active": True}

        assert (await client.post("/write")).status_code == 403
        assert (await client.post("/write", headers={"X-CSRF-Token": "wrong"})).status_code == 403
        allowed = await client.post("/write", headers={"X-CSRF-Token": "csrf-value"})
        assert allowed.json() == {"tenant_id": "tenant-1"}
        assert (
            await client.post("/approve", headers={"X-CSRF-Token": "csrf-value"})
        ).status_code == 403
        assert (
            await client.post("/approve", headers={"X-CSRF-Token": "csrf-value", "X-Role": "admin"})
        ).status_code == 403
        assert (await client.post("/auth/logout")).status_code == 403
        assert (
            await client.post("/auth/logout", headers={"X-CSRF-Token": "csrf-value"})
        ).status_code == 204
        assert (await client.get("/auth/me")).status_code == 401


@pytest.mark.asyncio
async def test_approver_role_uses_server_identity() -> None:
    store = FakeIdentityStore(role="approver")
    async with AsyncClient(
        transport=ASGITransport(app=make_app(store)), base_url="http://test"
    ) as client:
        await client.post(
            "/auth/login",
            json={"email": "person@example.test", "password": "correct password"},
        )
        response = await client.post("/approve", headers={"X-CSRF-Token": "csrf-value"})
        assert response.status_code == 200
        assert response.json() == {"actor": "user-1"}


@pytest.mark.asyncio
async def test_auth_capabilities_default_to_local() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=make_app(FakeIdentityStore())), base_url="http://test"
    ) as client:
        result = await client.get("/auth/capabilities")
        assert result.json() == {"mode": "local", "local_login": True, "oidc_login": False}


@pytest.mark.asyncio
async def test_oidc_login_and_callback_consume_state_once() -> None:
    store = FakeIdentityStore()
    app = make_app(store)
    oidc = configure_oidc(app)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", follow_redirects=False
    ) as client:
        started = await client.get("/auth/oidc/login")
        assert started.status_code == 302
        assert started.headers["location"].startswith("https://identity.example.test/authorize")
        assert "forgeagent_oidc_state=state-value-123456" in started.headers["set-cookie"]
        assert "samesite=lax" in started.headers["set-cookie"].lower()
        assert store.oidc_state[:3] == (
            "state-value-123456",
            "nonce-value",
            "verifier-value",
        )

        completed = await client.get(
            "/auth/oidc/callback", params={"state": "state-value-123456", "code": "code-1"}
        )
        assert completed.status_code == 303
        assert completed.headers["location"] == "/"
        assert "forgeagent_session=oidc-cookie-token" in completed.headers["set-cookie"]
        assert "httponly" in completed.headers["set-cookie"].lower()
        assert oidc.callback == ("code-1", "nonce-value", "verifier-value")

        replay = await client.get(
            "/auth/oidc/callback", params={"state": "state-value-123456", "code": "code-2"}
        )
        assert replay.status_code == 401
        assert oidc.callback == ("code-1", "nonce-value", "verifier-value")


@pytest.mark.asyncio
async def test_oidc_callback_rejects_unknown_state_before_token_exchange() -> None:
    app = make_app(FakeIdentityStore())
    oidc = configure_oidc(app)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", follow_redirects=False
    ) as client:
        result = await client.get(
            "/auth/oidc/callback", params={"state": "unknown-state-123", "code": "code-1"}
        )
    assert result.status_code == 401
    assert oidc.callback is None


@pytest.mark.asyncio
async def test_oidc_callback_rejects_state_from_another_browser() -> None:
    store = FakeIdentityStore()
    app = make_app(store)
    oidc = configure_oidc(app)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", follow_redirects=False
    ) as initiating_browser:
        assert (await initiating_browser.get("/auth/oidc/login")).status_code == 302

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", follow_redirects=False
    ) as other_browser:
        result = await other_browser.get(
            "/auth/oidc/callback", params={"state": "state-value-123456", "code": "code-1"}
        )
    assert result.status_code == 401
    assert oidc.callback is None
    assert await store.consume_oidc_state("state-value-123456") == (
        "nonce-value",
        "verifier-value",
    )
