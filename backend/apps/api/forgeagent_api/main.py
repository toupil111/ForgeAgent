"""组装 HTTP 入口：创建依赖，并把 Run 路由接到 FastAPI。"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request, Response
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.infrastructure.redis_queue import RedisRunQueue
from harness_core.observability import configure_json_logging, configure_tracing, get_tracer
from opentelemetry.context import Context
from opentelemetry.trace import SpanKind
from platform_services.audit.repository import PostgresAuditStore
from platform_services.configuration.governance_repository import PostgresGovernanceConfigStore
from platform_services.configuration.repository import PostgresAgentConfigStore
from platform_services.configuration.tool_repository import PostgresToolConfigStore
from platform_services.conversations.repository import PostgresConversationStore
from platform_services.files import LocalObjectStore
from platform_services.governance.repository import PostgresGovernanceStore
from platform_services.identity import OidcClient, OidcConfig
from platform_services.identity.rate_limit import RedisLoginRateLimiter
from platform_services.identity.repository import PostgresIdentityStore
from platform_services.knowledge import PostgresKnowledgeStore
from platform_services.manufacturing_access.repository import PostgresManufacturingAccessStore
from platform_services.tutorials import PostgresEquipmentTutorialStore
from platform_services.workspace.queries import PostgresOperationsStore
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from forgeagent_api.agent_configs import router as agent_configs_router
from forgeagent_api.auth import router as auth_router
from forgeagent_api.config import get_settings
from forgeagent_api.governance import router as governance_router
from forgeagent_api.governance_configs import router as governance_configs_router
from forgeagent_api.identity_admin import router as identity_admin_router
from forgeagent_api.knowledge import router as knowledge_router
from forgeagent_api.knowledge import search_router as knowledge_search_router
from forgeagent_api.manufacturing_access import router as manufacturing_access_router
from forgeagent_api.operations import router as operations_router
from forgeagent_api.runs import router as runs_router
from forgeagent_api.sessions import router as sessions_router
from forgeagent_api.tool_configs import router as tool_configs_router
from forgeagent_api.tutorials import router as tutorials_router


class HealthResponse(BaseModel):
    status: str
    environment: str
    timestamp: datetime


def create_app() -> FastAPI:
    """构造应用；业务执行由 Worker 负责，HTTP 请求只负责提交和查询。"""
    settings = get_settings()
    # Provider 属于进程；SDK 在进程退出时冲刷，重复进入 lifespan 不会复用已关闭导出器。
    # 未配置导出端点时仍生成本地上下文，但不向外部系统发送跨度。
    configure_tracing(
        "forgeagent-api",
        endpoint=settings.otel_exporter_otlp_traces_endpoint,
        sample_ratio=settings.otel_trace_sample_ratio,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_json_logging("forgeagent-api")
        # 一个应用进程共享连接池；退出时统一释放，避免每个 Run 请求重复创建连接。
        engine = create_async_engine(settings.database_url)
        redis = Redis.from_url(settings.redis_url)
        app.state.run_store = PostgresRunStore(engine)
        app.state.audit_store = PostgresAuditStore(engine)
        app.state.identity_store = PostgresIdentityStore(engine)
        app.state.oidc_config = OidcConfig.from_settings(settings)
        app.state.oidc_client = (
            OidcClient(app.state.oidc_config) if app.state.oidc_config is not None else None
        )
        app.state.conversation_store = PostgresConversationStore(engine)
        app.state.operations_store = PostgresOperationsStore(engine)
        app.state.agent_config_store = PostgresAgentConfigStore(engine)
        app.state.tool_config_store = PostgresToolConfigStore(engine)
        app.state.governance_config_store = PostgresGovernanceConfigStore(engine)
        app.state.manufacturing_access_store = PostgresManufacturingAccessStore(engine)
        app.state.knowledge_store = PostgresKnowledgeStore(engine)
        app.state.tutorial_store = PostgresEquipmentTutorialStore(engine)
        app.state.knowledge_objects = LocalObjectStore(settings.knowledge_storage_root)
        app.state.governance_store = PostgresGovernanceStore(engine)
        app.state.report_objects = LocalObjectStore(settings.report_storage_root)
        app.state.run_queue = RedisRunQueue(redis)
        app.state.login_rate_limiter = RedisLoginRateLimiter(
            redis,
            attempts=settings.login_rate_limit_attempts,
            window_seconds=settings.login_rate_limit_window_seconds,
            lock_seconds=settings.login_rate_limit_lock_seconds,
        )
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()

    app = FastAPI(
        title="ForgeAgent API",
        version="0.1.0",
        description="Enterprise intelligent production operations Agent platform",
        lifespan=lifespan,
        # FastAPI 默认遥测会采集 url.query 和异常正文；请求元数据由下方白名单跨度记录。
        telemetry={"tracing": False, "metrics": False, "logs": False, "operation_spans": False},
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_host_list)
    if settings.require_https:
        app.add_middleware(HTTPSRedirectMiddleware)

    @app.middleware("http")
    async def trace_http_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        method = (
            request.method
            if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE"}
            else "OTHER"
        )
        with get_tracer("forgeagent.api.http").start_as_current_span(
            "forgeagent.http.request",
            context=Context(),
            kind=SpanKind.SERVER,
            attributes={"http.request.method": method},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                response = await call_next(request)
            except Exception as exc:
                span.set_attribute("http.response.status_code", 500)
                span.set_attribute("error.type", type(exc).__name__)
                raise
            route = request.scope.get("route")
            route_template = getattr(route, "path_format", None)
            if isinstance(route_template, str):
                span.set_attribute("http.route", route_template)
            span.set_attribute("http.response.status_code", response.status_code)
            return response

    app.include_router(runs_router)
    app.include_router(auth_router)
    app.include_router(identity_admin_router)
    app.include_router(sessions_router)
    app.include_router(operations_router)
    app.include_router(agent_configs_router)
    app.include_router(tool_configs_router)
    app.include_router(governance_configs_router)
    app.include_router(governance_router)
    app.include_router(manufacturing_access_router)
    app.include_router(knowledge_search_router)
    app.include_router(knowledge_router)
    app.include_router(tutorials_router)

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        # 只说明 API 进程能够响应，不依赖数据库或 Redis。
        return HealthResponse(
            status="ok",
            environment=settings.app_env,
            timestamp=datetime.now(UTC),
        )

    @app.get("/ready", response_model=HealthResponse, tags=["system"])
    async def ready() -> HealthResponse:
        # 就绪检查实际访问两项依赖；任一不可用就返回 503。
        engine = create_async_engine(settings.database_url, connect_args={"timeout": 2})
        redis = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            await redis.ping()
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Dependencies unavailable") from exc
        finally:
            await redis.aclose()
            await engine.dispose()
        return HealthResponse(
            status="ready",
            environment=settings.app_env,
            timestamp=datetime.now(UTC),
        )

    return app


app = create_app()
