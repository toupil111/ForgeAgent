"""租户内 Agent 与 Prompt 版本的管理协议。"""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from harness_core.application.model_binding import ModelBinding, ModelChoice
from platform_services.configuration.repository import PostgresAgentConfigStore
from platform_services.configuration.tool_repository import PostgresToolConfigStore
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from forgeagent_api.auth import Principal, current_principal, require_csrf, require_role

router = APIRouter(prefix="/agent-configs", tags=["agent-configs"])


class CreateAgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$")
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Agent name must not be blank")
        return cleaned


class CreatePromptVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["demo_rules", "system"]
    content: str = Field(max_length=6000)

    @field_validator("content")
    @classmethod
    def valid_content(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("kind") == "demo_rules" and value != "":
            raise ValueError("Demo rules Prompt must have empty content")
        if info.data.get("kind") == "system" and not value.strip():
            raise ValueError("System Prompt content must not be blank")
        return value


class CreateAgentVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: ModelChoice
    prompt_version_id: UUID


class ReplaceAgentToolsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_version_ids: list[UUID] = Field(min_length=1, max_length=3)


def _store(request: Request) -> PostgresAgentConfigStore:
    return request.app.state.agent_config_store  # type: ignore[no-any-return]


def _tool_store(request: Request) -> PostgresToolConfigStore:
    return request.app.state.tool_config_store  # type: ignore[no-any-return]


@router.get("")
async def list_agents(
    request: Request, principal: Principal = Depends(current_principal)
) -> dict[str, object]:
    """只列 Agent 元数据；Prompt 正文不向普通登录用户展示。"""
    return {"items": await _store(request).list_agents(principal.tenant_id)}


@router.post("", status_code=201)
async def create_agent(
    body: CreateAgentRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).create_agent(principal.tenant_id, body.slug, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Agent slug already exists") from exc


@router.get("/{agent_id}")
async def get_agent(
    agent_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    """完整配置包含 Prompt 正文，因此只开放给当前租户管理员。"""
    result = await _store(request).get_agent(str(agent_id), principal.tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return result


@router.post("/{agent_id}/prompts", status_code=201)
async def create_prompt_version(
    agent_id: UUID,
    body: CreatePromptVersionRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).create_prompt(
            str(agent_id), principal.tenant_id, body.kind, body.content
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Prompt version") from exc


@router.post("/{agent_id}/versions", status_code=201)
async def create_agent_version(
    agent_id: UUID,
    body: CreateAgentVersionRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    binding = ModelBinding.requested(body.model)
    try:
        return await _store(request).create_version(
            str(agent_id),
            principal.tenant_id,
            binding.provider,
            binding.name,
            str(body.prompt_version_id),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent or Prompt version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Agent version") from exc


@router.post("/{agent_id}/versions/{version_id}/publish")
async def publish_agent_version(
    agent_id: UUID,
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).publish_version(
            str(agent_id), str(version_id), principal.tenant_id, principal.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Agent version cannot be published") from exc


@router.put("/{agent_id}/versions/{version_id}/tools")
async def replace_agent_version_tools(
    agent_id: UUID,
    version_id: UUID,
    body: ReplaceAgentToolsRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    """只在草稿阶段替换固定工具集，发布后不能改写 Run 的执行范围。"""
    require_csrf(request, principal)
    try:
        items = await _tool_store(request).replace_agent_tools(
            str(agent_id),
            str(version_id),
            principal.tenant_id,
            [str(item) for item in body.tool_version_ids],
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent or Tool version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Agent tools cannot be replaced") from exc
    return {"items": items}


@router.post("/{agent_id}/versions/{version_id}/disable")
async def disable_agent_version(
    agent_id: UUID,
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).disable_version(
            str(agent_id), str(version_id), principal.tenant_id, principal.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Agent version cannot be disabled") from exc
