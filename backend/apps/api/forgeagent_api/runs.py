"""Run 的 HTTP 协议层：校验请求、调用应用服务、提供查询和事件流。"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from hashlib import sha256
from typing import Literal, cast
from uuid import UUID, uuid4

from domain_services.reporting.excel_report import AnalysisReportSnapshot, render_analysis_excel
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response, StreamingResponse
from harness_core.application.model_binding import ModelChoice, ModelUnavailableError
from harness_core.application.runs import RunCommands
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.observability import current_traceparent, get_tracer
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link
from platform_services.audit.repository import PostgresAuditStore
from platform_services.configuration.repository import ConfigurationUnavailableError
from platform_services.files import LocalObjectStore
from platform_services.governance.repository import PostgresGovernanceStore
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import IntegrityError

from forgeagent_api.auth import (
    Principal,
    check_role,
    current_principal,
    require_csrf,
    require_role,
    session_is_active,
)
from forgeagent_api.governance import durable_report_response
from forgeagent_api.model_selection import available_model_options, resolve_model_binding

router = APIRouter(prefix="/runs", tags=["runs"])
logger = logging.getLogger(__name__)


class CreateRunRequest(BaseModel):
    # 短文本限制演示输入；身份由路由依赖校验，业务内容仍只用于本地演示。
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=500)
    model: ModelChoice = "demo"
    agent_version_id: UUID | None = None


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]


def _json_object(value: object) -> dict[str, object]:
    """Encode an API payload while preserving its object-shaped contract."""

    encoded = jsonable_encoder(value)
    if not isinstance(encoded, dict):
        raise TypeError("API payload must encode to a JSON object")
    return cast(dict[str, object], encoded)


def store_from(request: Request) -> PostgresRunStore:
    return request.app.state.run_store  # type: ignore[no-any-return]


def audit_store_from(request: Request) -> PostgresAuditStore:
    return request.app.state.audit_store  # type: ignore[no-any-return]


def governance_store_from(request: Request) -> PostgresGovernanceStore:
    return request.app.state.governance_store  # type: ignore[no-any-return]


def report_objects_from(request: Request) -> LocalObjectStore:
    return request.app.state.report_objects  # type: ignore[no-any-return]


@router.get("/model-options")
async def get_model_options(
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """工作台加载选择器时读取可用选项；不传递 Worker 凭据。"""
    return {"options": available_model_options()}


@router.post("", status_code=202)
async def create_run(
    body: CreateRunRequest,
    request: Request,
    principal: Principal = Depends(require_role("operator", "admin")),
) -> dict[str, str]:
    # 202 表示已入队；真正的模型与工具调用在 Worker 中异步执行。
    require_csrf(request, principal)
    try:
        model_binding = resolve_model_binding(body.model)
        if body.agent_version_id is not None:
            model_binding = await request.app.state.agent_config_store.resolve_for_new(
                str(body.agent_version_id), principal.tenant_id, model_binding
            )
    except (ModelUnavailableError, ConfigurationUnavailableError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    commands = RunCommands(store_from(request), request.app.state.run_queue)
    request_span = trace.get_current_span().get_span_context()
    # HTTP Trace 可继承客户端 traceparent；Run 起点必须开启服务端新 Trace。
    with get_tracer("forgeagent.api.runs").start_as_current_span(
        "forgeagent.run.create",
        context=Context(),
        links=[Link(request_span)] if request_span.is_valid else (),
        attributes={"tenant.id": principal.tenant_id, "user.id": principal.user_id},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            run_id = await commands.create(
                body.prompt,
                tenant_id=principal.tenant_id,
                created_by=principal.user_id,
                origin_traceparent=current_traceparent(),
                model_binding=model_binding,
            )
        except IntegrityError as exc:
            span.set_attribute("error.type", type(exc).__name__)
            if body.agent_version_id is not None:
                # 发布状态在创建事务中再次检查；停用竞态按不可用版本返回。
                raise HTTPException(status_code=422, detail="Agent version is unavailable") from exc
            raise HTTPException(status_code=503, detail="Run creation unavailable") from exc
        except Exception as exc:
            span.set_attribute("error.type", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Run creation unavailable") from exc
        span.set_attribute("run.id", run_id)
        span.set_attribute("run.status", "queued")
    created = {
        "id": run_id,
        "status": "queued",
        "model_provider": model_binding.provider,
        "model_name": model_binding.name,
        "prompt_version": model_binding.prompt_version,
    }
    if model_binding.agent_version_id is not None:
        created["agent_version_id"] = model_binding.agent_version_id
    return created


@router.get("/{run_id}")
async def get_run(
    run_id: UUID, request: Request, principal: Principal = Depends(current_principal)
) -> dict[str, object]:
    run = await store_from(request).get(str(run_id), tenant_id=principal.tenant_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    # Trace origin links internal async attempts and is not part of the Run API payload.
    return _json_object({key: value for key, value in run.items() if key != "origin_traceparent"})


@router.get("/{run_id}/audit")
async def get_run_audit(
    run_id: UUID,
    request: Request,
    limit: int = Query(default=30, ge=1, le=50),
    before_id: int | None = Query(default=None, gt=0),
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """按事件 ID 倒序读取本地演示审计；正式授权留待身份切片。"""
    if await store_from(request).get(str(run_id), tenant_id=principal.tenant_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")
    page = await audit_store_from(request).list_for_run(
        str(run_id), limit=limit, before_id=before_id, tenant_id=principal.tenant_id
    )
    return jsonable_encoder(page)  # type: ignore[no-any-return]


@router.get("/{run_id}/report.xlsx")
async def download_analysis_report(
    run_id: UUID, request: Request, principal: Principal = Depends(current_principal)
) -> Response:
    """从已完成 Run 的 Tool 快照生成附件，避免重查变化后的业务数据。"""

    run = await store_from(request).get(str(run_id), tenant_id=principal.tenant_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if run["status"] != "completed":
        raise HTTPException(status_code=409, detail="Run is not completed")
    approval = run.get("approval")
    if approval is not None and approval["status"] != "approved":
        raise HTTPException(status_code=409, detail="Report approval is incomplete")

    governance_store = governance_store_from(request)
    existing = await governance_store.latest_report(principal.tenant_id, str(run_id))
    if existing is not None:
        try:
            stored = report_objects_from(request).read(str(existing["object_key"]))
            response = durable_report_response(stored, existing)
            await governance_store.record_delivery(
                principal.tenant_id, str(existing["id"]), principal.user_id
            )
            return response
        except HTTPException:
            raise
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=503, detail="Stored report unavailable") from exc

    # 只读取真实执行过的分析 Tool Step；不能凭用户输入或模型回答生成报告。
    missing = object()
    result: object = missing
    source_step_sequence = 0
    for step in run["steps"]:
        if step["kind"] != "tool" or step["status"] != "completed":
            continue
        payload = step["payload"]
        if isinstance(payload, dict) and payload.get("name") == "manufacturing_daily_analysis":
            result = payload.get("result")
            source_step_sequence = int(step["sequence"])
            break
    if result is missing:
        raise HTTPException(status_code=404, detail="Analysis report not available for this Run")

    try:
        snapshot = AnalysisReportSnapshot.model_validate(result)
        if not snapshot.found:
            raise HTTPException(status_code=409, detail="Analysis has no data to report")
        # 只有服务端已保存的审批决定能改变工作簿标记。
        content = render_analysis_excel(snapshot, str(run_id), approved=approval is not None)
    except (ValidationError, ValueError, TypeError) as exc:
        # 损坏或不兼容的历史 Step 不应被包装成一份看似有效的报告。
        raise HTTPException(status_code=500, detail="Analysis snapshot is invalid") from exc

    # 来自 Step 的产线名仍要经过文件名白名单；文件只在内存中生成。
    line_token = re.sub(r"[^A-Za-z0-9_-]", "_", snapshot.line_id or "all")[:32]
    filename = (
        f"forgeagent-analysis-{snapshot.date.isoformat()}-{line_token}-{str(run_id)[:8]}.xlsx"
    )
    # 先原子发布文件，再提交元数据；数据库失败时补偿删除未签发对象。
    object_key = f"reports/{principal.tenant_id}/{uuid4()}.xlsx"
    try:
        report_objects_from(request).put(object_key, content)
        report = await governance_store.issue_report(
            principal.tenant_id,
            str(run_id),
            principal.user_id,
            filename,
            object_key,
            content,
            str(approval["status"]) if approval is not None else None,
            source_step_sequence,
        )
    except Exception as exc:
        report_objects_from(request).delete(object_key)
        logger.error(
            "report_persistence_failed",
            extra={
                "event_name": "report_persistence_failed",
                "run_id": str(run_id),
                "error_type": type(exc).__name__,
            },
        )
        raise HTTPException(status_code=503, detail="Report persistence unavailable") from exc

    try:
        # 保留旧 Run 审计入口兼容；治理审计链才是签发与交付的权威证据。
        await audit_store_from(request).record_report_generated(
            str(run_id),
            size_bytes=len(content),
            sha256=sha256(content).hexdigest(),
            actor=principal.user_id,
            tenant_id=principal.tenant_id,
        )
        await governance_store.record_delivery(
            principal.tenant_id, str(report["id"]), principal.user_id
        )
    except Exception as exc:
        logger.error(
            "report_audit_write_failed",
            extra={
                "event_name": "report_audit_write_failed",
                "run_id": str(run_id),
                "error_type": type(exc).__name__,
            },
        )
        raise HTTPException(status_code=503, detail="Report delivery audit unavailable") from exc
    return durable_report_response(content, report)


@router.post("/{run_id}/cancel")
async def cancel_run(
    run_id: UUID,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    # 取消是持久化状态更新；已经开始的计算可能稍后才观察到该状态。
    store = store_from(request)
    if await store.get(str(run_id), tenant_id=principal.tenant_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")
    check_role(principal, "operator", "admin")
    require_csrf(request, principal)
    cancelled = await store.cancel(str(run_id), tenant_id=principal.tenant_id)
    run = await store.get(str(run_id), tenant_id=principal.tenant_id)
    return {"cancelled": cancelled, "status": run["status"] if run else "unknown"}


@router.post("/{run_id}/approval", status_code=202)
async def decide_approval(
    run_id: UUID,
    body: ApprovalDecisionRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """先持久化唯一决定，再通知 Worker；丢失的队列消息由恢复扫描补投。"""
    store = store_from(request)
    run = await store.get(str(run_id), tenant_id=principal.tenant_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    governance = None
    if run.get("agent_version_id") is not None:
        try:
            governance = await request.app.state.governance_config_store.load_for_run(
                run.get("agent_version_id"), principal.tenant_id
            )
        except RuntimeError as exc:
            raise HTTPException(
                status_code=409, detail="Run approval Policy is unavailable"
            ) from exc
    allowed_roles = (
        ("approver", "admin") if governance is None else tuple(governance["decision_roles"])
    )
    if principal.role not in allowed_roles:
        raise HTTPException(status_code=403, detail="Insufficient role")
    require_csrf(request, principal)
    with get_tracer("forgeagent.api.runs").start_as_current_span(
        "forgeagent.approval.decide",
        attributes={
            "run.id": str(run_id),
            "tenant.id": principal.tenant_id,
            "user.id": principal.user_id,
            "approval.decision": body.decision,
        },
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            accepted, status, decision = await store.decide_approval(
                str(run_id),
                body.decision,
                actor=principal.user_id,
                tenant_id=principal.tenant_id,
            )
        except ValueError as exc:
            span.set_attribute("error.type", type(exc).__name__)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        span.set_attribute("run.status", status)
        span.set_attribute("approval.accepted", accepted)
        if accepted:
            with get_tracer("forgeagent.api.runs").start_as_current_span(
                "forgeagent.queue.enqueue",
                attributes={"run.id": str(run_id), "queue.reason": "approval_resume"},
                record_exception=False,
                set_status_on_exception=False,
            ) as queue_span:
                try:
                    await request.app.state.run_queue.enqueue(str(run_id))
                except Exception as exc:
                    # DB 已提交决定，不能撤回成 pending。Worker 定时扫描 queued Run。
                    queue_span.set_attribute("queue.delivery", "failed")
                    queue_span.set_attribute("error.type", type(exc).__name__)
                    logger.warning(
                        "approval_queue_delivery_failed",
                        extra={
                            "event_name": "approval_queue_delivery_failed",
                            "run_id": str(run_id),
                            "error_type": type(exc).__name__,
                        },
                    )
                else:
                    queue_span.set_attribute("queue.delivery", "sent")
    return {"accepted": accepted, "status": status, "decision": decision}


@router.get("/{run_id}/events/history")
async def event_history(
    run_id: UUID,
    request: Request,
    after_id: int = Query(default=0, ge=0),
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """刷新工作台时读取已保存事件；每页最多 100 条，游标为最后一条 ID。"""
    store = store_from(request)
    if await store.get(str(run_id), tenant_id=principal.tenant_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")
    events = await store.events_after(str(run_id), after_id, tenant_id=principal.tenant_id)
    return _json_object(
        {
            "items": events,
            "next_after_id": int(events[-1]["id"]) if len(events) == 100 else None,
        }
    )


@router.get("/{run_id}/events")
async def stream_events(
    run_id: UUID,
    request: Request,
    last_event_id: int | None = Header(default=None),
    principal: Principal = Depends(current_principal),
) -> StreamingResponse:
    # 客户端断线重连时用 Last-Event-ID 从上次收到的事件后继续读取。
    store = store_from(request)
    if await store.get(str(run_id), tenant_id=principal.tenant_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    async def event_stream() -> AsyncIterator[str]:
        cursor = max(last_event_id or 0, 0)
        while not await request.is_disconnected():
            # Logout or session expiry closes an established event stream as well.
            if not await session_is_active(request, principal):
                return
            # 当前实现轮询 PostgreSQL；事件 ID 是全局递增的，按 Run ID 过滤。
            events = await store.events_after(str(run_id), cursor, tenant_id=principal.tenant_id)
            for event in events:
                # A batch can contain many events; revoke must stop delivery
                # even when logout happens after its first event.
                if not await session_is_active(request, principal):
                    return
                cursor = int(event["id"])
                data = json.dumps(jsonable_encoder(event), ensure_ascii=False)
                yield f"id: {cursor}\nevent: {event['kind']}\ndata: {data}\n\n"
            run = await store.get(str(run_id), tenant_id=principal.tenant_id)
            # 终态仍先发完剩余事件，再结束 SSE 响应。
            if (
                run
                and run["status"] in {"completed", "rejected", "failed", "cancelled"}
                and not events
            ):
                return
            if not events:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
