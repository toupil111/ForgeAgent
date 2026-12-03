"""PostgreSQL knowledge metadata, immutable versions, chunks and parsing leases."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

from domain_services.knowledge import (
    KnowledgeCandidate,
    KnowledgeSearchHit,
    ParsedDocument,
    rank_candidates,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@dataclass(frozen=True, slots=True)
class KnowledgeVersionInput:
    original_filename: str
    extension: str
    media_type: str
    byte_size: int
    sha256: str
    object_key: str


@dataclass(frozen=True, slots=True)
class EquipmentAssetInput:
    line_id: str
    asset_code: str
    name: str
    manufacturer: str
    model: str
    equipment_type: str


@dataclass(frozen=True, slots=True)
class EquipmentDocumentInput:
    asset_id: str
    category: str
    language_code: str
    business_version: str
    effective_from: date
    effective_to: date | None = None


class PostgresKnowledgeStore:
    """Every public read and mutation requires tenant_id; jobs preserve the same scope."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create_asset(
        self, tenant_id: str, user_id: str, item: EquipmentAssetInput
    ) -> dict[str, object]:
        asset_id = str(uuid4())
        async with self.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """INSERT INTO equipment_assets
                            (id, tenant_id, line_id, asset_code, name, manufacturer, model,
                             equipment_type, created_by)
                            SELECT :id, l.tenant_id, l.id, :asset_code, :name, :manufacturer,
                                   :model, :equipment_type, u.id
                            FROM manufacturing_lines l JOIN users u
                              ON u.id=:user_id AND u.tenant_id=l.tenant_id AND u.active
                            WHERE l.id=:line_id AND l.tenant_id=:tenant_id
                            RETURNING id, tenant_id, line_id, asset_code, name, manufacturer,
                                      model, equipment_type, active, created_by,
                                      created_at, updated_at"""
                        ),
                        {
                            "id": asset_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                            "line_id": item.line_id,
                            "asset_code": item.asset_code,
                            "name": item.name,
                            "manufacturer": item.manufacturer,
                            "model": item.model,
                            "equipment_type": item.equipment_type,
                        },
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise LookupError("Manufacturing line not found in tenant")
        return dict(row)

    async def list_assets(
        self, tenant_id: str, user_id: str, *, include_all: bool = False
    ) -> list[dict[str, object]]:
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        text(
                            """SELECT a.id, a.line_id, l.code AS line_code, l.name AS line_name,
                                      a.asset_code, a.name, a.manufacturer, a.model,
                                      a.equipment_type, a.active, a.created_by,
                                      a.created_at, a.updated_at
                            FROM equipment_assets a
                            JOIN manufacturing_lines l
                              ON l.id=a.line_id AND l.tenant_id=a.tenant_id
                            WHERE a.tenant_id=:tenant_id AND (
                              :include_all OR (a.active AND EXISTS (
                                SELECT 1 FROM manufacturing_access_grants g
                                WHERE g.tenant_id=a.tenant_id AND g.user_id=:user_id
                                  AND g.line_id=a.line_id
                                  AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to
                              )))
                            ORDER BY l.code, a.asset_code"""
                        ),
                        {
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                            "include_all": include_all,
                        },
                    )
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    async def create_document(
        self,
        tenant_id: str,
        user_id: str,
        title: str,
        equipment: EquipmentDocumentInput | None = None,
    ) -> dict[str, object]:
        document_id = str(uuid4())
        async with self.engine.begin() as connection:
            if equipment is not None:
                row = (
                    (
                        await connection.execute(
                            text(
                                """INSERT INTO knowledge_documents
                                (id, tenant_id, title, created_by, document_kind,
                                 equipment_asset_id, line_id, manufacturer, equipment_model,
                                 equipment_type, document_category, language_code,
                                 business_version, effective_from, effective_to, publication_status)
                                SELECT :id, a.tenant_id, :title, u.id, 'equipment',
                                       a.id, a.line_id, a.manufacturer, a.model, a.equipment_type,
                                       :category, :language_code, :business_version,
                                       :effective_from, :effective_to, 'draft'
                                FROM equipment_assets a JOIN users u
                                  ON u.id=:user_id AND u.tenant_id=a.tenant_id AND u.active
                                WHERE a.id=:asset_id AND a.tenant_id=:tenant_id AND a.active
                                RETURNING *"""
                            ),
                            {
                                "id": document_id,
                                "tenant_id": tenant_id,
                                "user_id": user_id,
                                "title": title,
                                "asset_id": equipment.asset_id,
                                "category": equipment.category,
                                "language_code": equipment.language_code,
                                "business_version": equipment.business_version,
                                "effective_from": equipment.effective_from,
                                "effective_to": equipment.effective_to,
                            },
                        )
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    raise LookupError("Equipment asset not found in tenant")
                return dict(row)
            row = (
                (
                    await connection.execute(
                        text(
                            """INSERT INTO knowledge_documents (id, tenant_id, title, created_by)
                        SELECT :id, u.tenant_id, :title, u.id
                        FROM users u WHERE u.id=:user_id AND u.tenant_id=:tenant_id AND u.active
                        RETURNING id, tenant_id, title, created_by, created_at, updated_at"""
                        ),
                        {
                            "id": document_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                            "title": title,
                        },
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise LookupError("User not found in tenant")
        return dict(row)

    async def list_documents(
        self,
        tenant_id: str,
        limit: int = 50,
        *,
        user_id: str | None = None,
        include_all: bool = True,
    ) -> list[dict[str, object]]:
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        text(
                            """SELECT d.id, d.title, d.created_by, d.created_at, d.updated_at,
                               d.document_kind, d.equipment_asset_id, d.line_id,
                               d.manufacturer, d.equipment_model, d.equipment_type,
                               d.document_category, d.language_code, d.business_version,
                               d.effective_from, d.effective_to, d.publication_status,
                               d.approved_by, d.approved_at, a.asset_code, l.code AS line_code,
                               CASE WHEN d.document_kind='general' THEN NULL
                                    WHEN d.publication_status='draft' THEN 'draft'
                                    WHEN d.publication_status='retired' THEN 'retired'
                                    WHEN d.effective_from > CURRENT_DATE THEN 'future'
                                    WHEN d.effective_to IS NOT NULL
                                      AND d.effective_to < CURRENT_DATE
                                      THEN 'expired' ELSE 'effective' END AS validity_status,
                               v.id AS latest_version_id, v.version_number, v.original_filename,
                               v.status, v.error_code, v.created_at AS version_created_at
                        FROM knowledge_documents d
                        LEFT JOIN equipment_assets a ON a.id=d.equipment_asset_id
                          AND a.tenant_id=d.tenant_id
                        LEFT JOIN manufacturing_lines l ON l.id=d.line_id
                          AND l.tenant_id=d.tenant_id
                        LEFT JOIN LATERAL (
                          SELECT id, version_number, original_filename, status,
                                 error_code, created_at
                          FROM knowledge_document_versions
                          WHERE tenant_id=d.tenant_id AND document_id=d.id
                          ORDER BY version_number DESC LIMIT 1
                        ) v ON TRUE
                        WHERE d.tenant_id=:tenant_id AND (
                          :include_all OR d.document_kind='general' OR (
                            d.publication_status='approved'
                            AND d.effective_from <= CURRENT_DATE
                            AND (d.effective_to IS NULL OR d.effective_to >= CURRENT_DATE)
                            AND EXISTS (SELECT 1 FROM manufacturing_access_grants g
                              WHERE g.tenant_id=d.tenant_id AND g.user_id=:user_id
                                AND g.line_id=d.line_id
                                AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to)
                          ))
                        ORDER BY d.updated_at DESC, d.id DESC LIMIT :limit"""
                        ),
                        {
                            "tenant_id": tenant_id,
                            "limit": limit,
                            "user_id": user_id or "",
                            "include_all": include_all,
                        },
                    )
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    async def get_document(
        self,
        tenant_id: str,
        document_id: str,
        *,
        user_id: str | None = None,
        include_all: bool = True,
    ) -> dict[str, object] | None:
        async with self.engine.connect() as connection:
            document = (
                (
                    await connection.execute(
                        text(
                            """SELECT d.id, d.title, d.created_by, d.created_at, d.updated_at,
                               d.document_kind, d.equipment_asset_id, d.line_id,
                               d.manufacturer, d.equipment_model, d.equipment_type,
                               d.document_category, d.language_code, d.business_version,
                               d.effective_from, d.effective_to, d.publication_status,
                               d.approved_by, d.approved_at, a.asset_code, l.code AS line_code,
                               CASE WHEN d.document_kind='general' THEN NULL
                                    WHEN d.publication_status='draft' THEN 'draft'
                                    WHEN d.publication_status='retired' THEN 'retired'
                                    WHEN d.effective_from > CURRENT_DATE THEN 'future'
                                    WHEN d.effective_to IS NOT NULL
                                      AND d.effective_to < CURRENT_DATE
                                      THEN 'expired' ELSE 'effective' END AS validity_status
                        FROM knowledge_documents d
                        LEFT JOIN equipment_assets a ON a.id=d.equipment_asset_id
                          AND a.tenant_id=d.tenant_id
                        LEFT JOIN manufacturing_lines l ON l.id=d.line_id
                          AND l.tenant_id=d.tenant_id
                        WHERE d.id=:id AND d.tenant_id=:tenant_id AND (
                          :include_all OR d.document_kind='general' OR (
                            d.publication_status='approved'
                            AND d.effective_from <= CURRENT_DATE
                            AND (d.effective_to IS NULL OR d.effective_to >= CURRENT_DATE)
                            AND EXISTS (SELECT 1 FROM manufacturing_access_grants g
                              WHERE g.tenant_id=d.tenant_id AND g.user_id=:user_id
                                AND g.line_id=d.line_id
                                AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to)
                          ))"""
                        ),
                        {
                            "id": document_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id or "",
                            "include_all": include_all,
                        },
                    )
                )
                .mappings()
                .first()
            )
            if document is None:
                return None
            versions = (
                (
                    await connection.execute(
                        text(
                            """SELECT id, version_number, original_filename, extension, media_type,
                               byte_size, sha256, status, parser, attempt_count, error_code,
                               created_by, created_at, started_at, finished_at
                        FROM knowledge_document_versions
                        WHERE tenant_id=:tenant_id AND document_id=:document_id
                        ORDER BY version_number DESC"""
                        ),
                        {"tenant_id": tenant_id, "document_id": document_id},
                    )
                )
                .mappings()
                .all()
            )
        result = dict(document)
        result["versions"] = [dict(row) for row in versions]
        return result

    async def publish_equipment_document(
        self, tenant_id: str, document_id: str, user_id: str
    ) -> dict[str, object] | None:
        async with self.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """UPDATE knowledge_documents d
                            SET publication_status='approved', approved_by=u.id,
                                approved_at=now(), updated_at=now()
                            FROM users u
                            WHERE d.id=:document_id AND d.tenant_id=:tenant_id
                              AND d.document_kind='equipment' AND d.publication_status='draft'
                              AND u.id=:user_id AND u.tenant_id=d.tenant_id AND u.active
                              AND EXISTS (SELECT 1 FROM knowledge_document_versions v
                                WHERE v.tenant_id=d.tenant_id AND v.document_id=d.id
                                  AND v.status='completed')
                            RETURNING d.id, d.publication_status, d.approved_by, d.approved_at"""
                        ),
                        {
                            "document_id": document_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                        },
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    async def create_version(
        self, tenant_id: str, document_id: str, user_id: str, item: KnowledgeVersionInput
    ) -> dict[str, object]:
        version_id = str(uuid4())
        async with self.engine.begin() as connection:
            document = (
                await connection.execute(
                    text(
                        """SELECT d.id, d.document_kind, d.publication_status
                        FROM knowledge_documents d JOIN users u
                          ON u.id=:user_id AND u.tenant_id=d.tenant_id AND u.active
                        WHERE d.id=:document_id AND d.tenant_id=:tenant_id FOR UPDATE"""
                    ),
                    {"user_id": user_id, "document_id": document_id, "tenant_id": tenant_id},
                )
            ).first()
            if document is None:
                raise LookupError("Document not found in tenant")
            if document.document_kind == "equipment" and document.publication_status != "draft":
                raise ValueError("Published equipment document is immutable")
            next_version: int = (
                await connection.execute(
                    text(
                        """SELECT COALESCE(MAX(version_number), 0) + 1
                        FROM knowledge_document_versions
                        WHERE tenant_id=:tenant_id AND document_id=:document_id"""
                    ),
                    {"tenant_id": tenant_id, "document_id": document_id},
                )
            ).scalar_one()
            row = (
                (
                    await connection.execute(
                        text(
                            """INSERT INTO knowledge_document_versions
                        (id, tenant_id, document_id, version_number, original_filename, extension,
                         media_type, byte_size, sha256, object_key, created_by)
                        VALUES (:id, :tenant_id, :document_id, :version_number, :original_filename,
                                :extension, :media_type, :byte_size, :sha256,
                                :object_key, :created_by)
                        RETURNING id, version_number, original_filename, extension, media_type,
                                  byte_size, sha256, status, parser, attempt_count, error_code,
                                  created_by, created_at, started_at, finished_at"""
                        ),
                        {
                            "id": version_id,
                            "tenant_id": tenant_id,
                            "document_id": document_id,
                            "version_number": next_version,
                            "original_filename": item.original_filename,
                            "extension": item.extension,
                            "media_type": item.media_type,
                            "byte_size": item.byte_size,
                            "sha256": item.sha256,
                            "object_key": item.object_key,
                            "created_by": user_id,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await connection.execute(
                text(
                    """UPDATE knowledge_documents SET updated_at=now()
                    WHERE id=:id AND tenant_id=:tenant_id"""
                ),
                {"id": document_id, "tenant_id": tenant_id},
            )
        return dict(row)

    async def claim_next(self, lease_seconds: int = 120) -> dict[str, object] | None:
        token = str(uuid4())
        expires = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        async with self.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """WITH candidate AS (
                          SELECT id FROM knowledge_document_versions
                          WHERE status='queued' OR (status='parsing' AND lease_expires_at < now())
                          ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1
                        )
                        UPDATE knowledge_document_versions v
                        SET status='parsing', lease_token=:token, lease_expires_at=:expires,
                            attempt_count=attempt_count+1, started_at=now(), finished_at=NULL,
                            error_code=NULL
                        FROM candidate WHERE v.id=candidate.id
                        RETURNING v.id, v.tenant_id, v.document_id, v.original_filename,
                                  v.extension, v.media_type, v.byte_size, v.sha256,
                                  v.object_key, v.attempt_count, v.lease_token"""
                        ),
                        {"token": token, "expires": expires},
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    async def complete(self, version_id: str, lease_token: str, result: ParsedDocument) -> bool:
        async with self.engine.begin() as connection:
            locked = (
                await connection.execute(
                    text(
                        """SELECT tenant_id FROM knowledge_document_versions
                        WHERE id=:id AND status='parsing' AND lease_token=:token FOR UPDATE"""
                    ),
                    {"id": version_id, "token": lease_token},
                )
            ).first()
            if locked is None:
                return False
            tenant_id = str(locked[0])
            await connection.execute(
                text(
                    """DELETE FROM knowledge_chunks
                    WHERE document_version_id=:id AND tenant_id=:tenant_id"""
                ),
                {"id": version_id, "tenant_id": tenant_id},
            )
            for chunk in result.chunks:
                await connection.execute(
                    text(
                        """INSERT INTO knowledge_chunks
                        (tenant_id, document_version_id, ordinal, content, char_start, char_end,
                         content_sha256, locator)
                        VALUES (:tenant_id, :version_id, :ordinal, :content, :char_start, :char_end,
                                :content_sha256, CAST(:locator AS jsonb))"""
                    ),
                    {
                        "tenant_id": tenant_id,
                        "version_id": version_id,
                        "ordinal": chunk.ordinal,
                        "content": chunk.content,
                        "char_start": chunk.char_start,
                        "char_end": chunk.char_end,
                        "content_sha256": chunk.content_sha256,
                        "locator": __import__("json").dumps(chunk.locator),
                    },
                )
            updated = await connection.execute(
                text(
                    """UPDATE knowledge_document_versions SET status='completed', parser=:parser,
                       lease_token=NULL, lease_expires_at=NULL, error_code=NULL, finished_at=now()
                    WHERE id=:id AND lease_token=:token"""
                ),
                {"id": version_id, "token": lease_token, "parser": result.parser},
            )
        return updated.rowcount == 1

    async def heartbeat(self, version_id: str, lease_token: str, lease_seconds: int = 120) -> bool:
        expires = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        async with self.engine.begin() as connection:
            result = await connection.execute(
                text(
                    """UPDATE knowledge_document_versions SET lease_expires_at=:expires
                    WHERE id=:id AND status='parsing' AND lease_token=:token"""
                ),
                {"id": version_id, "token": lease_token, "expires": expires},
            )
        return result.rowcount == 1

    async def fail(self, version_id: str, lease_token: str, error_code: str) -> bool:
        async with self.engine.begin() as connection:
            result = await connection.execute(
                text(
                    """UPDATE knowledge_document_versions SET status='failed', error_code=:error,
                       lease_token=NULL, lease_expires_at=NULL, finished_at=now()
                    WHERE id=:id AND status='parsing' AND lease_token=:token"""
                ),
                {"id": version_id, "token": lease_token, "error": error_code[:100]},
            )
        return result.rowcount == 1

    async def retry(self, tenant_id: str, document_id: str, version_id: str) -> bool:
        async with self.engine.begin() as connection:
            result = await connection.execute(
                text(
                    """UPDATE knowledge_document_versions v
                    SET status='queued', error_code=NULL, parser=NULL,
                        started_at=NULL, finished_at=NULL
                    FROM knowledge_documents d
                    WHERE v.id=:version_id AND v.tenant_id=:tenant_id
                      AND v.document_id=:document_id AND v.status='failed'
                      AND d.id=v.document_id AND d.tenant_id=v.tenant_id
                      AND (d.document_kind='general' OR d.publication_status='draft')"""
                ),
                {"version_id": version_id, "tenant_id": tenant_id, "document_id": document_id},
            )
        return result.rowcount == 1

    async def list_chunks(
        self, tenant_id: str, document_id: str, version_id: str
    ) -> list[dict[str, Any]] | None:
        async with self.engine.connect() as connection:
            version = (
                await connection.execute(
                    text(
                        """SELECT status FROM knowledge_document_versions
                        WHERE id=:version_id AND document_id=:document_id
                          AND tenant_id=:tenant_id"""
                    ),
                    {"version_id": version_id, "document_id": document_id, "tenant_id": tenant_id},
                )
            ).first()
            if version is None:
                return None
            rows = (
                (
                    await connection.execute(
                        text(
                            """SELECT ordinal, content, char_start, char_end,
                                      content_sha256, locator
                            FROM knowledge_chunks WHERE tenant_id=:tenant_id
                              AND document_version_id=:version_id ORDER BY ordinal"""
                        ),
                        {"tenant_id": tenant_id, "version_id": version_id},
                    )
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    async def search(
        self,
        tenant_id: str,
        query: str,
        *,
        limit: int = 5,
        candidate_limit: int = 500,
        user_id: str | None = None,
    ) -> list[KnowledgeSearchHit]:
        """Read bounded candidates from each document's newest completed version."""
        if not 1 <= candidate_limit <= 1000:
            raise ValueError("KnowledgeCandidateLimitInvalid")
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        text(
                            """WITH latest AS (
                              SELECT DISTINCT ON (tenant_id, document_id)
                                     id, tenant_id, document_id, version_number, original_filename
                              FROM knowledge_document_versions
                              WHERE tenant_id=:tenant_id AND status='completed'
                              ORDER BY tenant_id, document_id, version_number DESC
                            )
                            SELECT d.id AS document_id, d.title AS document_title,
                                   v.id AS version_id, v.version_number, v.original_filename,
                                   c.ordinal AS chunk_ordinal, c.content, c.char_start, c.char_end,
                                   c.content_sha256
                            FROM latest v
                            JOIN knowledge_documents d ON d.id=v.document_id
                              AND d.tenant_id=v.tenant_id
                            JOIN knowledge_chunks c ON c.document_version_id=v.id
                              AND c.tenant_id=v.tenant_id
                            WHERE d.document_kind='general' OR (
                              d.publication_status='approved'
                              AND d.effective_from <= CURRENT_DATE
                              AND (d.effective_to IS NULL OR d.effective_to >= CURRENT_DATE)
                              AND EXISTS (SELECT 1 FROM manufacturing_access_grants g
                                WHERE g.tenant_id=d.tenant_id AND g.user_id=:user_id
                                  AND g.line_id=d.line_id
                                  AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to)
                            )
                            ORDER BY d.updated_at DESC, d.id, c.ordinal
                            LIMIT :candidate_limit"""
                        ),
                        {
                            "tenant_id": tenant_id,
                            "candidate_limit": candidate_limit,
                            "user_id": user_id or "",
                        },
                    )
                )
                .mappings()
                .all()
            )
        candidates = [KnowledgeCandidate(**dict(row)) for row in rows]
        return rank_candidates(query, candidates, limit=limit)
