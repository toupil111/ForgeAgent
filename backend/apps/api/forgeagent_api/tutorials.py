"""Evidence-bound equipment tutorial configuration and stateful learning commands."""

from datetime import date, datetime
from typing import Literal

from domain_services.tutorials import TutorialStepInput, TutorialStepView, parse_tutorial_command
from fastapi import APIRouter, Depends, HTTPException, Request
from platform_services.identity.models import Principal
from platform_services.tutorials import EquipmentTutorialInput, PostgresEquipmentTutorialStore
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError

from forgeagent_api.auth import current_principal, require_csrf, require_role

router = APIRouter(prefix="/knowledge/tutorials", tags=["equipment-tutorials"])


class CreateTutorialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=100)
    document_version_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    trigger_question: str = Field(min_length=2, max_length=200)
    steps: list[TutorialStepInput] = Field(min_length=1, max_length=50)

    @field_validator("title", "trigger_question")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Tutorial text must not be blank")
        return normalized


class TutorialSummaryResponse(BaseModel):
    id: str
    title: str
    trigger_question: str
    status: Literal["draft", "published", "retired"]
    document_id: str
    document_version_id: str
    asset_code: str | None = None
    asset_name: str | None = None
    manufacturer: str | None = None
    equipment_model: str | None = None
    equipment_type: str | None = None
    line_code: str | None = None
    document_title: str | None = None
    business_version: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    version_number: int | None = None
    original_filename: str | None = None
    step_count: int
    has_high_risk: bool = False
    created_by: str | None = None
    published_by: str | None = None
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime | None = None


class TutorialCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interaction_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}$")
    command: str = Field(min_length=2, max_length=300)


class TutorialCommandResponse(BaseModel):
    interaction_id: str | None
    tutorial_id: str
    status: Literal["active", "completed", "invalidated"]
    action: Literal["start", "next", "repeat", "why", "back", "confirm"]
    blocked: bool
    confirmation_token: str | None
    step: TutorialStepView | None
    answer: str


def _store(request: Request) -> PostgresEquipmentTutorialStore:
    return request.app.state.tutorial_store  # type: ignore[no-any-return]


@router.get("", response_model=list[TutorialSummaryResponse])
async def list_tutorials(
    request: Request,
    principal: Principal = Depends(current_principal),
) -> list[TutorialSummaryResponse]:
    rows = await _store(request).list_tutorials(
        principal.tenant_id,
        principal.user_id,
        include_all=principal.role == "admin",
    )
    return [TutorialSummaryResponse.model_validate(row) for row in rows]


@router.post("", response_model=TutorialSummaryResponse, status_code=201)
async def create_tutorial(
    body: CreateTutorialRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> TutorialSummaryResponse:
    require_csrf(request, principal)
    try:
        row = await _store(request).create_tutorial(
            principal.tenant_id,
            principal.user_id,
            EquipmentTutorialInput(
                document_id=body.document_id,
                document_version_id=body.document_version_id,
                title=body.title,
                trigger_question=body.trigger_question,
                steps=tuple(body.steps),
            ),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, IntegrityError) as exc:
        raise HTTPException(status_code=409, detail="Tutorial configuration is invalid") from exc
    return TutorialSummaryResponse.model_validate(row)


@router.post("/{tutorial_id}/retire", status_code=200)
async def retire_tutorial(
    tutorial_id: str,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    if not await _store(request).retire_tutorial(principal.tenant_id, tutorial_id):
        raise HTTPException(status_code=404, detail="Published tutorial not found")
    return {"id": tutorial_id, "status": "retired"}


@router.post("/command", response_model=TutorialCommandResponse)
async def command_tutorial(
    body: TutorialCommandRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> TutorialCommandResponse:
    require_csrf(request, principal)
    command = parse_tutorial_command(body.command)
    if command is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "Use: 设备教程 <资产编码> <问题>、下一步、重复、为什么、"
                "返回上一步 or 确认安全条件 <令牌>"
            ),
        )
    try:
        result = await _store(request).command(
            principal.tenant_id,
            principal.user_id,
            body.interaction_id,
            command,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return TutorialCommandResponse.model_validate(result)
