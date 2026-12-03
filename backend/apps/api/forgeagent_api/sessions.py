"""持久会话的 HTTP 协议；执行仍由原 Run Worker 承担。"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from harness_core.application.model_binding import ModelBinding, ModelChoice, ModelUnavailableError
from harness_core.application.ports import RunQueue
from harness_core.observability import current_traceparent, get_tracer
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link
from platform_services.configuration.repository import ConfigurationUnavailableError
from platform_services.conversations.application import ConversationCommands
from platform_services.conversations.repository import PostgresConversationStore
from pydantic import BaseModel, ConfigDict, Field, field_validator

from forgeagent_api.auth import Principal, check_role, current_principal, require_csrf, require_role
from forgeagent_api.model_selection import allowed_external_model_name

router = APIRouter(prefix="/sessions", tags=["sessions"])


class CreateSessionRequest(BaseModel):
    title: str = Field(default="新会话", min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def nonblank_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Session title must not be blank")
        return cleaned


class CreateSessionRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=500)
    client_turn_id: UUID
    model: ModelChoice = "demo"
    agent_version_id: UUID | None = None

    @field_validator("prompt")
    @classmethod
    def nonblank_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Prompt must not be blank")
        return cleaned


def _store(request: Request) -> PostgresConversationStore:
    return request.app.state.conversation_store  # type: ignore[no-any-return]


def _queue(request: Request) -> RunQueue:
    return request.app.state.run_queue  # type: ignore[no-any-return]


@router.post("", status_code=201)
async def create_session(
    body: CreateSessionRequest,
    request: Request,
    principal: Principal = Depends(require_role("operator", "admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    created = await _store(request).create_session(
        body.title, tenant_id=principal.tenant_id, created_by=principal.user_id
    )
    return jsonable_encoder(created)  # type: ignore[no-any-return]


@router.get("")
async def list_sessions(
    request: Request,
    limit: int = Query(default=30, ge=1, le=50),
    cursor: str | None = None,
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    try:
        result = await _store(request).list_sessions(limit, cursor, tenant_id=principal.tenant_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid session cursor") from exc
    return jsonable_encoder(result)  # type: ignore[no-any-return]


@router.get("/{session_id}")
async def get_session(
    session_id: UUID, request: Request, principal: Principal = Depends(current_principal)
) -> dict[str, object]:
    session = await _store(request).get_session(str(session_id), tenant_id=principal.tenant_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return jsonable_encoder(session)  # type: ignore[no-any-return]


@router.get("/{session_id}/runs")
async def list_session_runs(
    session_id: UUID,
    request: Request,
    limit: int = Query(default=30, ge=1, le=50),
    before_turn: int | None = Query(default=None, ge=1),
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    result = await _store(request).list_runs(
        str(session_id), limit, before_turn, tenant_id=principal.tenant_id
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return jsonable_encoder(result)  # type: ignore[no-any-return]


@router.post("/{session_id}/runs", status_code=202)
async def create_session_run(
    session_id: UUID,
    body: CreateSessionRunRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    if await _store(request).get_session(str(session_id), tenant_id=principal.tenant_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")
    check_role(principal, "operator", "admin")
    require_csrf(request, principal)
    # 同键重试应先由数据库比较旧 Run 的绑定，再对新 Run 检查部署可用性。
    model_binding = ModelBinding.requested(body.model)
    commands = ConversationCommands(_store(request), _queue(request))
    request_span = trace.get_current_span().get_span_context()
    # 幂等重试可来自不同 HTTP Trace；新 Run 的起点始终由服务端创建。
    with get_tracer("forgeagent.api.sessions").start_as_current_span(
        "forgeagent.session_run.create",
        context=Context(),
        links=[Link(request_span)] if request_span.is_valid else (),
        attributes={
            "session.id": str(session_id),
            "tenant.id": principal.tenant_id,
            "user.id": principal.user_id,
        },
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            run = await commands.create_run(
                str(session_id),
                body.prompt,
                str(body.client_turn_id),
                tenant_id=principal.tenant_id,
                created_by=principal.user_id,
                origin_traceparent=current_traceparent(),
                model_binding=model_binding,
                agent_version_id=(
                    str(body.agent_version_id) if body.agent_version_id is not None else None
                ),
                enforce_model_availability=True,
                allowed_external_model_name=allowed_external_model_name(),
            )
        except LookupError as exc:
            span.set_attribute("error.type", type(exc).__name__)
            raise HTTPException(status_code=404, detail="Session not found") from exc
        except (ModelUnavailableError, ConfigurationUnavailableError) as exc:
            span.set_attribute("error.type", type(exc).__name__)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            span.set_attribute("error.type", type(exc).__name__)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        span.set_attribute("run.id", str(run["id"]))
        span.set_attribute("run.status", str(run["status"]))
    return jsonable_encoder(run)  # type: ignore[no-any-return]
