"""Tenant-scoped knowledge document upload, status, chunks and retry APIs."""

import hashlib
from datetime import date, datetime
from pathlib import PurePath
from typing import Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from platform_services.files import LocalObjectStore
from platform_services.identity.models import Principal
from platform_services.knowledge.repository import (
    EquipmentAssetInput,
    EquipmentDocumentInput,
    KnowledgeVersionInput,
    PostgresKnowledgeStore,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError

from forgeagent_api.auth import check_role, current_principal, require_csrf, require_role

router = APIRouter(prefix="/knowledge/documents", tags=["knowledge"])
search_router = APIRouter(prefix="/knowledge", tags=["knowledge"])
_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
_MEDIA_TYPES = {
    "txt": {"text/plain", "application/octet-stream"},
    "md": {"text/markdown", "text/plain", "application/octet-stream"},
    "markdown": {"text/markdown", "text/plain", "application/octet-stream"},
    "pdf": {"application/pdf", "application/octet-stream"},
    "doc": {"application/msword", "application/octet-stream"},
    "docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    },
    "ppt": {"application/vnd.ms-powerpoint", "application/octet-stream"},
    "pptx": {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/octet-stream",
    },
}


class EquipmentDocumentProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=100)
    category: Literal["manual", "sop", "inspection", "troubleshooting", "training", "safety"]
    language_code: str = Field(pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    business_version: str = Field(min_length=1, max_length=50)
    effective_from: date
    effective_to: date | None = None

    @model_validator(mode="after")
    def dates_are_ordered(self) -> "EquipmentDocumentProfileRequest":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to cannot be earlier than effective_from")
        return self


class CreateDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    document_kind: Literal["general", "equipment"] = "general"
    equipment: EquipmentDocumentProfileRequest | None = None

    @field_validator("title")
    @classmethod
    def title_must_have_visible_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Document title must not be blank")
        return normalized

    @model_validator(mode="after")
    def profile_matches_kind(self) -> "CreateDocumentRequest":
        if (self.document_kind == "equipment") != (self.equipment is not None):
            raise ValueError("Equipment profile must match document_kind")
        return self


class CreateEquipmentAssetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: str = Field(min_length=1, max_length=100)
    asset_code: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    name: str = Field(min_length=1, max_length=100)
    manufacturer: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    equipment_type: str = Field(min_length=1, max_length=100)

    @field_validator("name", "manufacturer", "model", "equipment_type")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Equipment field must not be blank")
        return normalized


class EquipmentAssetResponse(BaseModel):
    id: str
    line_id: str
    line_code: str | None = None
    line_name: str | None = None
    asset_code: str
    name: str
    manufacturer: str
    model: str
    equipment_type: str
    active: bool
    created_by: str
    created_at: datetime
    updated_at: datetime


class DocumentResponse(BaseModel):
    id: str
    title: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    document_kind: Literal["general", "equipment"] = "general"
    equipment_asset_id: str | None = None
    asset_code: str | None = None
    line_id: str | None = None
    line_code: str | None = None
    manufacturer: str | None = None
    equipment_model: str | None = None
    equipment_type: str | None = None
    document_category: str | None = None
    language_code: str | None = None
    business_version: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    publication_status: Literal["draft", "approved", "retired"] | None = None
    validity_status: Literal["draft", "future", "effective", "expired", "retired"] | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None


class DocumentSummaryResponse(DocumentResponse):
    latest_version_id: str | None
    version_number: int | None
    original_filename: str | None
    status: Literal["queued", "parsing", "completed", "failed"] | None
    error_code: str | None
    version_created_at: datetime | None


class VersionResponse(BaseModel):
    id: str
    version_number: int
    original_filename: str
    extension: str
    media_type: str
    byte_size: int
    sha256: str
    status: Literal["queued", "parsing", "completed", "failed"]
    parser: str | None
    attempt_count: int
    error_code: str | None
    created_by: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class DocumentDetailResponse(DocumentResponse):
    versions: list[VersionResponse]


class ChunkResponse(BaseModel):
    ordinal: int
    content: str
    char_start: int
    char_end: int
    content_sha256: str
    locator: dict[str, object]


class SearchHitResponse(BaseModel):
    citation_id: str
    document_id: str
    document_title: str
    version_id: str
    version_number: int
    original_filename: str
    chunk_ordinal: int
    content: str
    char_start: int
    char_end: int
    content_sha256: str
    score: int


def _store(request: Request) -> PostgresKnowledgeStore:
    return request.app.state.knowledge_store  # type: ignore[no-any-return]


def _objects(request: Request) -> LocalObjectStore:
    return request.app.state.knowledge_objects  # type: ignore[no-any-return]


@search_router.get("/equipment-assets", response_model=list[EquipmentAssetResponse])
async def list_equipment_assets(
    request: Request,
    principal: Principal = Depends(current_principal),
) -> list[EquipmentAssetResponse]:
    rows = await _store(request).list_assets(
        principal.tenant_id,
        principal.user_id,
        include_all=principal.role == "admin",
    )
    return [EquipmentAssetResponse.model_validate(row) for row in rows]


@search_router.post("/equipment-assets", response_model=EquipmentAssetResponse, status_code=201)
async def create_equipment_asset(
    body: CreateEquipmentAssetRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> EquipmentAssetResponse:
    require_csrf(request, principal)
    try:
        row = await _store(request).create_asset(
            principal.tenant_id,
            principal.user_id,
            EquipmentAssetInput(**body.model_dump()),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Manufacturing line not found") from exc
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="Equipment asset already exists") from exc
    return EquipmentAssetResponse.model_validate(row)


@router.post("", response_model=DocumentResponse, status_code=201)
async def create_document(
    body: CreateDocumentRequest,
    request: Request,
    principal: Principal = Depends(require_role("operator", "approver", "admin")),
) -> DocumentResponse:
    require_csrf(request, principal)
    equipment = None
    if body.equipment is not None:
        check_role(principal, "admin")
        equipment = EquipmentDocumentInput(**body.equipment.model_dump())
    try:
        row = await _store(request).create_document(
            principal.tenant_id, principal.user_id, body.title, equipment
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Equipment asset not found") from exc
    return DocumentResponse.model_validate(row)


@router.get("", response_model=list[DocumentSummaryResponse])
async def list_documents(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    principal: Principal = Depends(current_principal),
) -> list[DocumentSummaryResponse]:
    return [
        DocumentSummaryResponse.model_validate(item)
        for item in await _store(request).list_documents(
            principal.tenant_id,
            limit,
            user_id=principal.user_id,
            include_all=principal.role == "admin",
        )
    ]


@search_router.get("/search", response_model=list[SearchHitResponse])
async def search_documents(
    request: Request,
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=5, ge=1, le=10),
    principal: Principal = Depends(current_principal),
) -> list[SearchHitResponse]:
    hits = await _store(request).search(
        principal.tenant_id, q, limit=limit, user_id=principal.user_id
    )
    return [
        SearchHitResponse.model_validate(hit.citation(index), from_attributes=True)
        for index, hit in enumerate(hits, start=1)
    ]


@router.get("/{document_id}", response_model=DocumentDetailResponse)
async def get_document(
    document_id: str,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> DocumentDetailResponse:
    result = await _store(request).get_document(
        principal.tenant_id,
        document_id,
        user_id=principal.user_id,
        include_all=principal.role == "admin",
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    return DocumentDetailResponse.model_validate(result)


@router.post("/{document_id}/publish", status_code=200)
async def publish_equipment_document(
    document_id: str,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    result = await _store(request).publish_equipment_document(
        principal.tenant_id, document_id, principal.user_id
    )
    if result is not None:
        return result
    document = await _store(request).get_document(principal.tenant_id, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    raise HTTPException(
        status_code=409,
        detail="Equipment document requires a completed version and draft status",
    )


@router.post("/{document_id}/versions", response_model=VersionResponse, status_code=202)
async def upload_version(
    document_id: str,
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    content_type: str | None = Header(default=None, alias="Content-Type"),
    principal: Principal = Depends(require_role("operator", "approver", "admin")),
) -> VersionResponse:
    require_csrf(request, principal)
    visible = await _store(request).get_document(
        principal.tenant_id,
        document_id,
        user_id=principal.user_id,
        include_all=principal.role == "admin",
    )
    if visible is None:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    if visible["document_kind"] == "equipment":
        check_role(principal, "admin")
        if visible["publication_status"] != "draft":
            raise HTTPException(status_code=409, detail="Published equipment document is immutable")
    if PurePath(filename).name != filename or any(
        separator in filename for separator in ("/", "\\")
    ):
        raise HTTPException(status_code=422, detail="Filename must not contain a path")
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    media_type = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if extension not in _MEDIA_TYPES or media_type not in _MEDIA_TYPES[extension]:
        raise HTTPException(status_code=415, detail="Unsupported knowledge document type")
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Knowledge document exceeds 20 MiB")
    if not content:
        raise HTTPException(status_code=422, detail="Knowledge document is empty")
    digest = hashlib.sha256(content).hexdigest()
    object_key = f"{principal.tenant_id}/{document_id}/{uuid4().hex}.{extension}"
    _objects(request).put(object_key, bytes(content))
    try:
        result = await _store(request).create_version(
            principal.tenant_id,
            document_id,
            principal.user_id,
            KnowledgeVersionInput(
                original_filename=filename,
                extension=extension,
                media_type=media_type,
                byte_size=len(content),
                sha256=digest,
                object_key=object_key,
            ),
        )
    except LookupError as exc:
        _objects(request).delete(object_key)
        raise HTTPException(status_code=404, detail="Knowledge document not found") from exc
    except ValueError as exc:
        _objects(request).delete(object_key)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        _objects(request).delete(object_key)
        raise
    return VersionResponse.model_validate(result)


@router.post("/{document_id}/versions/{version_id}/retry", status_code=202)
async def retry_version(
    document_id: str,
    version_id: str,
    request: Request,
    principal: Principal = Depends(require_role("operator", "approver", "admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    visible = await _store(request).get_document(
        principal.tenant_id,
        document_id,
        user_id=principal.user_id,
        include_all=principal.role == "admin",
    )
    if visible is None:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    if visible["document_kind"] == "equipment":
        check_role(principal, "admin")
        if visible["publication_status"] != "draft":
            raise HTTPException(status_code=409, detail="Published equipment document is immutable")
    if not await _store(request).retry(principal.tenant_id, document_id, version_id):
        detail = await _store(request).get_document(principal.tenant_id, document_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Knowledge document not found")
        versions = cast(list[dict[str, object]], detail["versions"])
        if not any(item["id"] == version_id for item in versions):
            raise HTTPException(status_code=404, detail="Knowledge version not found")
        raise HTTPException(status_code=409, detail="Knowledge version is not retryable")
    return {"accepted": True, "status": "queued"}


@router.get("/{document_id}/versions/{version_id}/chunks", response_model=list[ChunkResponse])
async def list_chunks(
    document_id: str,
    version_id: str,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> list[ChunkResponse]:
    if (
        await _store(request).get_document(
            principal.tenant_id,
            document_id,
            user_id=principal.user_id,
            include_all=principal.role == "admin",
        )
        is None
    ):
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    result = await _store(request).list_chunks(principal.tenant_id, document_id, version_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Knowledge version not found")
    return [ChunkResponse.model_validate(item) for item in result]
