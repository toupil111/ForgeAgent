"""只读工作台查询；审批与报告列表均以已保存的服务端记录为准。"""

import base64
import binascii
import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from domain_services.reporting.excel_report import AnalysisReportSnapshot
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

ApprovalFilter = Literal["all", "pending", "approved", "rejected", "cancelled"]
_REPORT_SCAN_SIZE = 100


def _encode_cursor(timestamp: datetime, run_id: str, scope: str) -> str:
    payload = json.dumps([timestamp.isoformat(), run_id, scope], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(cursor: str, scope: str) -> tuple[datetime, str]:
    try:
        if len(cursor) > 512:
            raise ValueError
        data = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        values = json.loads(data)
        if (
            not isinstance(values, list)
            or len(values) != 3
            or not all(isinstance(value, str) for value in values)
            or values[2] != scope
        ):
            raise ValueError
        timestamp = datetime.fromisoformat(values[0])
        run_id = str(UUID(values[1]))
        if timestamp.tzinfo is None:
            raise ValueError
        return timestamp, run_id
    except (binascii.Error, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError("Invalid operations cursor") from exc


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= 50:
        raise ValueError("Operations page size must be 1–50")


class PostgresOperationsStore:
    """从 Run、Approval 与已保存 Tool Step 投影只读列表，不维护第二份业务状态。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def list_approvals(
        self,
        limit: int = 30,
        cursor: str | None = None,
        status: ApprovalFilter = "all",
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        _check_limit(limit)
        if status not in {"all", "pending", "approved", "rejected", "cancelled"}:
            raise ValueError("Invalid approval status")
        statement = """SELECT a.run_id, r.session_id, r.turn_index, r.prompt,
                       r.status AS status, a.status AS approval_status,
                       a.actor, a.decided_at, a.created_at, r.updated_at
                       FROM approvals a JOIN runs r ON r.id = a.run_id
                       WHERE (:status = 'all' OR a.status = :status)
                         AND (CAST(:tenant_id AS text) IS NULL OR r.tenant_id = :tenant_id)"""
        parameters: dict[str, object] = {
            "limit": limit + 1,
            "status": status,
            "tenant_id": tenant_id,
        }
        scope = f"approvals:{tenant_id}:{status}"
        if cursor is not None:
            created_at, run_id = _decode_cursor(cursor, scope)
            statement += " AND (a.created_at, a.run_id) < (:created_at, :run_id)"
            parameters.update(created_at=created_at, run_id=run_id)
        statement += " ORDER BY a.created_at DESC, a.run_id DESC LIMIT :limit"
        async with self.engine.connect() as connection:
            rows = (await connection.execute(text(statement), parameters)).mappings().all()
        items = [dict(row) for row in rows[:limit]]
        next_cursor = (
            _encode_cursor(items[-1]["created_at"], str(items[-1]["run_id"]), scope)
            if len(rows) > limit
            else None
        )
        return {"items": items, "next_cursor": next_cursor}

    async def list_reports(
        self, limit: int = 30, cursor: str | None = None, *, tenant_id: str | None = None
    ) -> dict[str, Any]:
        """从可交付分析 Step 读取列表；坏快照不能伪装成可下载报告。"""
        _check_limit(limit)
        scope = f"reports:{tenant_id}"
        position = _decode_cursor(cursor, scope) if cursor is not None else None
        valid: list[dict[str, Any]] = []
        statement = """SELECT r.id AS run_id, r.session_id, r.turn_index, r.prompt,
                       r.status, a.status AS approval_status, r.created_at, r.updated_at,
                       step.snapshot
                       FROM runs r
                       LEFT JOIN approvals a ON a.run_id = r.id
                       JOIN LATERAL (
                           SELECT payload->'result' AS snapshot FROM run_steps
                           WHERE run_id = r.id AND kind = 'tool' AND status = 'completed'
                             AND payload->>'name' = 'manufacturing_daily_analysis'
                           ORDER BY sequence LIMIT 1
                       ) step ON true
                       WHERE r.status = 'completed'
                         AND (a.run_id IS NULL OR a.status = 'approved')
                         AND (CAST(:tenant_id AS text) IS NULL OR r.tenant_id = :tenant_id)"""
        async with self.engine.connect() as connection:
            while len(valid) <= limit:
                query = statement
                params: dict[str, object] = {
                    "scan_limit": _REPORT_SCAN_SIZE,
                    "tenant_id": tenant_id,
                }
                if position is not None:
                    query += " AND (r.created_at, r.id) < (:created_at, :run_id)"
                    params.update(created_at=position[0], run_id=position[1])
                query += " ORDER BY r.created_at DESC, r.id DESC LIMIT :scan_limit"
                rows = (await connection.execute(text(query), params)).mappings().all()
                if not rows:
                    break
                for row in rows:
                    try:
                        snapshot = AnalysisReportSnapshot.model_validate(row["snapshot"])
                    except (ValidationError, ValueError, TypeError):
                        continue
                    if not snapshot.found:
                        continue
                    item = {key: value for key, value in row.items() if key != "snapshot"}
                    item["production_date"] = snapshot.date.isoformat()
                    item["line_id"] = snapshot.line_id
                    item["download_url"] = f"/api/runs/{row['run_id']}/report.xlsx"
                    valid.append(item)
                    if len(valid) > limit:
                        break
                if len(valid) > limit or len(rows) < _REPORT_SCAN_SIZE:
                    break
                position = (rows[-1]["created_at"], str(rows[-1]["run_id"]))
        items = valid[:limit]
        next_cursor = (
            _encode_cursor(items[-1]["created_at"], str(items[-1]["run_id"]), scope)
            if len(valid) > limit
            else None
        )
        return {"items": items, "next_cursor": next_cursor}
