"""按 Run 追加和读取最小审计证据；业务门槛由调用方先校验。"""

import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_SHA256_HEX = re.compile(r"[0-9a-f]{64}\Z")


class PostgresAuditStore:
    """审计记录只追加，按自增 ID 倒序读取以支持稳定翻页。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def record_report_generated(
        self,
        run_id: str,
        *,
        size_bytes: int,
        sha256: str,
        actor: str | None = None,
        tenant_id: str | None = None,
    ) -> None:
        """文件生成成功后写入证据；数据库失败时向上传递异常阻止交付。"""
        if not run_id or type(size_bytes) is not int or size_bytes <= 0:
            raise ValueError("Report audit requires a Run ID and positive byte size")
        if not isinstance(sha256, str) or _SHA256_HEX.fullmatch(sha256) is None:
            raise ValueError("Report audit requires a lowercase SHA-256 digest")
        details = json.dumps({"size_bytes": size_bytes, "sha256": sha256}, separators=(",", ":"))
        async with self.engine.begin() as connection:
            inserted = await connection.execute(
                text("""INSERT INTO audit_events (run_id, action, actor, details)
                        SELECT id, 'report_generated', :actor, CAST(:details AS jsonb)
                        FROM runs WHERE id = :run_id
                          AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)
                        RETURNING id"""),
                {"run_id": run_id, "details": details, "actor": actor, "tenant_id": tenant_id},
            )
            if inserted.scalar_one_or_none() is None:
                raise LookupError("Run not found in tenant")

    async def list_for_run(
        self,
        run_id: str,
        limit: int = 30,
        before_id: int | None = None,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """读取指定 Run 的一页事件；调用方另行检查 Run 是否存在及读取权限。"""
        if not run_id:
            raise ValueError("Audit query requires a Run ID")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Audit page size must be 1–50")
        if before_id is not None and (type(before_id) is not int or before_id <= 0):
            raise ValueError("Audit cursor must be a positive event ID")

        statement = """SELECT a.id, a.run_id, a.action, a.actor, a.details, a.created_at
                       FROM audit_events a JOIN runs r ON r.id = a.run_id
                       WHERE a.run_id = :run_id
                         AND (CAST(:tenant_id AS text) IS NULL OR r.tenant_id = :tenant_id)"""
        params: dict[str, object] = {
            "run_id": run_id,
            "fetch_limit": limit + 1,
            "tenant_id": tenant_id,
        }
        if before_id is not None:
            statement += " AND a.id < :before_id"
            params["before_id"] = before_id
        statement += " ORDER BY a.id DESC LIMIT :fetch_limit"
        async with self.engine.connect() as connection:
            rows = (await connection.execute(text(statement), params)).mappings().all()

        items = [dict(row) for row in rows[:limit]]
        return {
            "items": items,
            "next_before_id": int(items[-1]["id"]) if len(rows) > limit else None,
        }
