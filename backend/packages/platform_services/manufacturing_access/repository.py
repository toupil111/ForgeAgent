"""PostgreSQL 制造目录和用户产线授权存储。"""

from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import uuid4

from domain_services.manufacturing.access import (
    ManufacturingDataScope,
    ManufacturingLineGrant,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


@dataclass(frozen=True, slots=True)
class ManufacturingGrantInput:
    """管理员替换授权时使用数据库产线 ID，避免用显示代码猜测归属。"""

    line_id: str
    valid_from: date
    valid_to: date

    def __post_init__(self) -> None:
        if not isinstance(self.line_id, str) or not self.line_id.strip():
            raise ValueError("line_id must be a non-empty string")
        if type(self.valid_from) is not date or type(self.valid_to) is not date:
            raise ValueError("grant dates must be dates")
        if self.valid_to < self.valid_from:
            raise ValueError("valid_to cannot be earlier than valid_from")


def _scope(tenant_id: str, user_id: str, rows: list[Any]) -> ManufacturingDataScope:
    return ManufacturingDataScope(
        tenant_id,
        user_id,
        tuple(
            ManufacturingLineGrant(
                factory_id=str(row["factory_code"]),
                line_id=str(row["line_code"]),
                valid_from=row["valid_from"],
                valid_to=row["valid_to"],
            )
            for row in rows
        ),
    )


class PostgresManufacturingAccessStore:
    """应用与 Worker 共用同一授权事实；所有读取都带租户条件。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def list_catalog(self, tenant_id: str) -> dict[str, object]:
        async with self.engine.connect() as connection:
            factories = (
                (
                    await connection.execute(
                        text(
                            """SELECT id, code, name FROM manufacturing_factories
                        WHERE tenant_id = :tenant_id ORDER BY code"""
                        ),
                        {"tenant_id": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
            lines = (
                (
                    await connection.execute(
                        text(
                            """SELECT l.id, l.code, l.name, l.factory_id,
                                  f.code AS factory_code
                        FROM manufacturing_lines l
                        JOIN manufacturing_factories f
                          ON f.id = l.factory_id AND f.tenant_id = l.tenant_id
                        WHERE l.tenant_id = :tenant_id
                        ORDER BY f.code, l.code"""
                        ),
                        {"tenant_id": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
            users = (
                (
                    await connection.execute(
                        text(
                            """SELECT id, email, role, active FROM users
                        WHERE tenant_id = :tenant_id ORDER BY email"""
                        ),
                        {"tenant_id": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
        return {
            "factories": [dict(row) for row in factories],
            "lines": [dict(row) for row in lines],
            "users": [dict(row) for row in users],
        }

    async def load_scope(self, tenant_id: str, user_id: str) -> ManufacturingDataScope:
        async with self.engine.connect() as connection:
            rows = await self._grant_rows(connection, tenant_id, user_id, lock_user=False)
        return _scope(tenant_id, user_id, rows)

    async def replace_user_grants(
        self,
        tenant_id: str,
        user_id: str,
        grants: tuple[ManufacturingGrantInput, ...],
    ) -> ManufacturingDataScope:
        if len(grants) > 100:
            raise ValueError("Too many manufacturing grants")
        line_ids = [grant.line_id.strip() for grant in grants]
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("Manufacturing line grants must be unique")
        async with self.engine.begin() as connection:
            await self._lock_user(connection, tenant_id, user_id)
            if line_ids:
                known_rows = await connection.execute(
                    text(
                        """SELECT id FROM manufacturing_lines
                        WHERE tenant_id = :tenant_id
                          AND id = ANY(CAST(:line_ids AS text[]))"""
                    ),
                    {"tenant_id": tenant_id, "line_ids": line_ids},
                )
                known: list[str] = list(known_rows.scalars().all())
                if set(known) != set(line_ids):
                    raise LookupError("Manufacturing line not found in tenant")
            await connection.execute(
                text(
                    """DELETE FROM manufacturing_access_grants
                    WHERE tenant_id = :tenant_id AND user_id = :user_id"""
                ),
                {"tenant_id": tenant_id, "user_id": user_id},
            )
            for grant in grants:
                await connection.execute(
                    text(
                        """INSERT INTO manufacturing_access_grants
                        (id, tenant_id, user_id, line_id, valid_from, valid_to, source)
                        VALUES (:id, :tenant_id, :user_id, :line_id,
                                :valid_from, :valid_to, 'api')"""
                    ),
                    {
                        "id": str(uuid4()),
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "line_id": grant.line_id.strip(),
                        "valid_from": grant.valid_from,
                        "valid_to": grant.valid_to,
                    },
                )
            rows = await self._grant_rows(connection, tenant_id, user_id, lock_user=False)
        return _scope(tenant_id, user_id, rows)

    @staticmethod
    async def _lock_user(connection: AsyncConnection, tenant_id: str, user_id: str) -> None:
        row = (
            await connection.execute(
                text(
                    """SELECT id FROM users
                    WHERE id = :user_id AND tenant_id = :tenant_id FOR UPDATE"""
                ),
                {"tenant_id": tenant_id, "user_id": user_id},
            )
        ).first()
        if row is None:
            raise LookupError("User not found in tenant")

    @classmethod
    async def _grant_rows(
        cls,
        connection: AsyncConnection,
        tenant_id: str,
        user_id: str,
        *,
        lock_user: bool,
    ) -> list[Any]:
        if lock_user:
            await cls._lock_user(connection, tenant_id, user_id)
        else:
            user = (
                await connection.execute(
                    text(
                        """SELECT id FROM users
                        WHERE id = :user_id AND tenant_id = :tenant_id"""
                    ),
                    {"tenant_id": tenant_id, "user_id": user_id},
                )
            ).first()
            if user is None:
                raise LookupError("User not found in tenant")
        result = await connection.execute(
            text(
                """SELECT g.valid_from, g.valid_to,
                          l.code AS line_code, f.code AS factory_code
                FROM manufacturing_access_grants g
                JOIN manufacturing_lines l
                  ON l.id = g.line_id AND l.tenant_id = g.tenant_id
                JOIN manufacturing_factories f
                  ON f.id = l.factory_id AND f.tenant_id = l.tenant_id
                WHERE g.tenant_id = :tenant_id AND g.user_id = :user_id
                ORDER BY f.code, l.code"""
            ),
            {"tenant_id": tenant_id, "user_id": user_id},
        )
        return list(result.mappings().all())
