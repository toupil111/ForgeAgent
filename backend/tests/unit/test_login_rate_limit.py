"""M9 登录限流和部署密钥读取的确定性契约测试。"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from forgeagent_api.auth import router
from httpx import ASGITransport, AsyncClient
from platform_services.governance.langfuse_sink import LangfuseSettings
from platform_services.identity.rate_limit import (
    LoginRateLimitDecision,
    LoginRateLimitUnavailable,
    RedisLoginRateLimiter,
)
from pydantic import ValidationError
from shared_kernel.config import Settings
from shared_kernel.secrets import read_secret_file


class StubLimiter:
    def __init__(self, attempts: int = 2) -> None:
        self.attempts = attempts
        self.failures: dict[str, int] = {}

    async def check(self, subject: str) -> LoginRateLimitDecision:
        blocked = self.failures.get(subject, 0) >= self.attempts
        return LoginRateLimitDecision(blocked, 60 if blocked else 0)

    async def record_failure(self, subject: str) -> LoginRateLimitDecision:
        self.failures[subject] = self.failures.get(subject, 0) + 1
        return await self.check(subject)

    async def clear(self, subject: str) -> None:
        self.failures.pop(subject, None)


class StubStore:
    async def login(self, email: str, password: str):
        if password == "correct":
            from platform_services.identity.models import Principal

            return (
                "token",
                Principal(
                    user_id="user-1",
                    email=email,
                    tenant_id="tenant-1",
                    tenant_name="Tenant",
                    role="operator",
                    csrf_token="csrf",
                    session_hash="a" * 64,
                ),
            )
        return None


def make_app(limiter: object) -> FastAPI:
    app = FastAPI()
    app.state.identity_store = StubStore()
    app.state.login_rate_limiter = limiter
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_failed_logins_lock_subject_and_emit_retry_after() -> None:
    limiter = StubLimiter()
    async with AsyncClient(
        transport=ASGITransport(app=make_app(limiter), client=("192.0.2.10", 1234)),
        base_url="http://test",
    ) as client:
        first = await client.post("/auth/login", json={"email": "A@EXAMPLE.TEST", "password": "x"})
        second = await client.post("/auth/login", json={"email": "a@example.test", "password": "x"})
        blocked = await client.post(
            "/auth/login", json={"email": "a@example.test", "password": "correct"}
        )
    assert first.status_code == 401
    assert second.status_code == 429
    assert second.headers["retry-after"] == "60"
    assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_successful_login_clears_previous_failure() -> None:
    limiter = StubLimiter(attempts=3)
    app = make_app(limiter)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post("/auth/login", json={"email": "a@example.test", "password": "x"})
        ).status_code == 401
        assert (
            await client.post(
                "/auth/login", json={"email": "a@example.test", "password": "correct"}
            )
        ).status_code == 200
    assert limiter.failures == {}


@pytest.mark.asyncio
async def test_limiter_failure_closes_login() -> None:
    class BrokenLimiter(StubLimiter):
        async def check(self, subject: str) -> LoginRateLimitDecision:
            raise LoginRateLimitUnavailable

    async with AsyncClient(
        transport=ASGITransport(app=make_app(BrokenLimiter())), base_url="http://test"
    ) as client:
        response = await client.post(
            "/auth/login", json={"email": "a@example.test", "password": "correct"}
        )
    assert response.status_code == 503
    assert "set-cookie" not in response.headers


def test_subject_key_does_not_contain_identity() -> None:
    subject = RedisLoginRateLimiter.subject("Person@Example.Test", "192.0.2.2")
    assert len(subject) == 64
    assert "person" not in subject
    assert subject == RedisLoginRateLimiter.subject("person@example.test", "192.0.2.2")


def test_secret_file_and_production_validation(tmp_path: Path) -> None:
    secret = tmp_path / "database-url"
    secret.write_text("postgresql+asyncpg://service:strong@db.internal/forgeagent\n")
    settings = Settings(
        app_env="production",
        database_url_file=secret,
        require_https=True,
        trusted_hosts="agent.example.com",
    )
    assert settings.database_url.endswith("@db.internal/forgeagent")
    assert read_secret_file(secret, setting_name="DATABASE_URL") == settings.database_url

    with pytest.raises(ValidationError, match="REQUIRE_HTTPS"):
        Settings(
            app_env="production",
            database_url="postgresql+asyncpg://service:strong@db.internal/forgeagent",
            trusted_hosts="agent.example.com",
        )
    with pytest.raises(ValidationError, match="local defaults"):
        Settings(app_env="production", require_https=True, trusted_hosts="agent.example.com")
    with pytest.raises(ValidationError, match="explicit host"):
        Settings(trusted_hosts="*")


def test_worker_secret_settings_read_file(tmp_path: Path) -> None:
    secret = tmp_path / "langfuse-secret"
    secret.write_text("worker-only-value\n")
    settings = LangfuseSettings(langfuse_secret_key_file=secret)
    assert settings.langfuse_secret_key is not None
    assert settings.langfuse_secret_key.get_secret_value() == "worker-only-value"
