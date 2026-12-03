"""M4 本地运营工作台的只读 HTTP 协议。"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from platform_services.workspace.queries import PostgresOperationsStore

from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.demo_catalog import demo_catalog

router = APIRouter(prefix="/operations", tags=["operations"])


def _store(request: Request) -> PostgresOperationsStore:
    return request.app.state.operations_store  # type: ignore[no-any-return]


@router.get("/approvals")
async def list_approvals(
    request: Request,
    status: Literal["all", "pending", "approved", "rejected", "cancelled"] = "all",
    limit: int = Query(default=30, ge=1, le=50),
    cursor: str | None = None,
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """筛选在分页前进行；游标绑定筛选状态以防切换标签时误用。"""
    try:
        result = await _store(request).list_approvals(
            limit, cursor, status, tenant_id=principal.tenant_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid approvals cursor or filter") from exc
    return jsonable_encoder(result)  # type: ignore[no-any-return]


@router.get("/reports")
async def list_reports(
    request: Request,
    limit: int = Query(default=30, ge=1, le=50),
    cursor: str | None = None,
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """列出可即时下载的分析 Run；文件由原下载端点按需生成。"""
    try:
        result = await _store(request).list_reports(limit, cursor, tenant_id=principal.tenant_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid reports cursor") from exc
    return jsonable_encoder(result)  # type: ignore[no-any-return]


@router.get("/catalog")
async def get_catalog(_principal: Principal = Depends(current_principal)) -> dict[str, object]:
    return demo_catalog()
