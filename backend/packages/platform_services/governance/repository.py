"""Tenant governance persistence with server-side scope and append-only evidence."""

import json
from hashlib import sha256
from typing import Any, Protocol
from uuid import uuid4

from harness_core.application.ports import ModelUsage
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


class BudgetExceeded(RuntimeError):
    """The configured monthly hard stop has already been reached."""


class UsageSink(Protocol):
    async def record(
        self,
        run_id: str,
        sequence: int,
        provider: str,
        model_name: str,
        usage: ModelUsage,
        cost_microusd: int | None,
    ) -> None: ...


class PostgresGovernanceStore:
    def __init__(
        self,
        engine: AsyncEngine,
        *,
        input_cost_per_million_microusd: int = 0,
        output_cost_per_million_microusd: int = 0,
        usage_sink: UsageSink | None = None,
    ) -> None:
        self.engine = engine
        self.input_rate = input_cost_per_million_microusd
        self.output_rate = output_cost_per_million_microusd
        self.usage_sink = usage_sink

    async def check_budget(self, run_id: str) -> None:
        """Stop new external calls after a configured monthly limit is reached.

        Provider usage is known only after a call, so one in-flight call may cross the limit.
        """
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """SELECT b.monthly_token_limit, b.monthly_cost_microusd_limit,
                               coalesce(sum(u.total_tokens), 0) AS used_tokens,
                               coalesce(sum(u.cost_microusd), 0) AS used_cost
                            FROM runs r LEFT JOIN tenant_ai_budgets b ON b.tenant_id=r.tenant_id
                            LEFT JOIN model_usage_events u ON u.tenant_id=r.tenant_id
                              AND u.created_at >= date_trunc('month', now())
                              AND u.created_at < date_trunc('month', now()) + interval '1 month'
                            WHERE r.id=:run_id AND r.tenant_id IS NOT NULL
                            GROUP BY b.monthly_token_limit, b.monthly_cost_microusd_limit"""
                        ),
                        {"run_id": run_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise LookupError("Run tenant is unavailable")
        if (
            row["monthly_token_limit"] is not None
            and row["used_tokens"] >= row["monthly_token_limit"]
        ):
            raise BudgetExceeded("Monthly model token budget reached")
        if (
            row["monthly_cost_microusd_limit"] is not None
            and row["used_cost"] >= row["monthly_cost_microusd_limit"]
        ):
            raise BudgetExceeded("Monthly model cost budget reached")

    async def record_usage(
        self,
        run_id: str,
        sequence: int,
        provider: str,
        model_name: str,
        usage: ModelUsage,
    ) -> None:
        cost = None
        if self.input_rate > 0 or self.output_rate > 0:
            cost = (
                usage.input_tokens * self.input_rate
                + usage.output_tokens * self.output_rate
                + 999_999
            ) // 1_000_000
        async with self.engine.begin() as connection:
            inserted = await connection.execute(
                text(
                    """INSERT INTO model_usage_events
                    (tenant_id, run_id, sequence, provider, model_name, input_tokens,
                     output_tokens, total_tokens, cost_microusd)
                    SELECT tenant_id, id, :sequence, :provider, :model_name, :input_tokens,
                           :output_tokens, :total_tokens, :cost
                    FROM runs WHERE id=:run_id AND tenant_id IS NOT NULL
                    ON CONFLICT (run_id, sequence) DO NOTHING RETURNING tenant_id"""
                ),
                {
                    "run_id": run_id,
                    "sequence": sequence,
                    "provider": provider,
                    "model_name": model_name,
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "total_tokens": usage.total_tokens,
                    "cost": cost,
                },
            )
            tenant_id = inserted.scalar_one_or_none()
            if tenant_id is None:
                existing = await connection.execute(
                    text(
                        """SELECT 1 FROM model_usage_events
                        WHERE run_id=:run_id AND sequence=:sequence"""
                    ),
                    {"run_id": run_id, "sequence": sequence},
                )
                if existing.first() is not None:
                    return
                raise LookupError("Run tenant is unavailable")
            details = json.dumps(
                {
                    "sequence": sequence,
                    "provider": provider,
                    "model": model_name,
                    "total_tokens": usage.total_tokens,
                    "cost_microusd": cost,
                },
                separators=(",", ":"),
            )
            inserted = await connection.execute(
                text(
                    """SELECT forgeagent_append_governance_audit(
                    :tenant,'model_usage_recorded',NULL,'run',:run_id,
                    CAST(:details AS jsonb))"""
                ),
                {"tenant": tenant_id, "run_id": run_id, "details": details},
            )
        if self.usage_sink is not None:
            await self.usage_sink.record(run_id, sequence, provider, model_name, usage, cost)

    async def get_budget(self, tenant_id: str) -> dict[str, object]:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """SELECT monthly_token_limit, monthly_cost_microusd_limit,
                               updated_by, updated_at FROM tenant_ai_budgets
                            WHERE tenant_id=:tenant"""
                        ),
                        {"tenant": tenant_id},
                    )
                )
                .mappings()
                .first()
            )
            totals = (
                (
                    await connection.execute(
                        text(
                            """SELECT coalesce(sum(total_tokens),0) AS used_tokens,
                               coalesce(sum(cost_microusd),0) AS used_cost,
                               count(*) AS calls FROM model_usage_events
                            WHERE tenant_id=:tenant AND created_at >= date_trunc('month', now())
                              AND created_at < date_trunc('month', now()) + interval '1 month'"""
                        ),
                        {"tenant": tenant_id},
                    )
                )
                .mappings()
                .one()
            )
        return {
            "monthly_token_limit": row["monthly_token_limit"] if row else None,
            "monthly_cost_microusd_limit": row["monthly_cost_microusd_limit"] if row else None,
            "used_tokens": int(totals["used_tokens"]),
            "used_cost_microusd": int(totals["used_cost"]),
            "calls": int(totals["calls"]),
            "updated_by": row["updated_by"] if row else None,
            "updated_at": row["updated_at"] if row else None,
        }

    async def set_budget(
        self, tenant_id: str, actor: str, token_limit: int | None, cost_limit: int | None
    ) -> dict[str, object]:
        if token_limit is not None and token_limit <= 0:
            raise ValueError("Token limit must be positive")
        if cost_limit is not None and cost_limit <= 0:
            raise ValueError("Cost limit must be positive")
        details = json.dumps(
            {"monthly_token_limit": token_limit, "monthly_cost_microusd_limit": cost_limit},
            separators=(",", ":"),
        )
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    """INSERT INTO tenant_ai_budgets
                    (tenant_id, monthly_token_limit, monthly_cost_microusd_limit, updated_by)
                    VALUES (:tenant,:tokens,:cost,:actor)
                    ON CONFLICT (tenant_id) DO UPDATE SET
                    monthly_token_limit=excluded.monthly_token_limit,
                    monthly_cost_microusd_limit=excluded.monthly_cost_microusd_limit,
                    updated_by=excluded.updated_by, updated_at=now()"""
                ),
                {"tenant": tenant_id, "tokens": token_limit, "cost": cost_limit, "actor": actor},
            )
            await connection.execute(
                text(
                    """SELECT forgeagent_append_governance_audit(
                    :tenant,'budget_updated',:actor,'tenant',:tenant,
                    CAST(:details AS jsonb))"""
                ),
                {"tenant": tenant_id, "actor": actor, "details": details},
            )
        return await self.get_budget(tenant_id)

    async def issue_report(
        self,
        tenant_id: str,
        run_id: str,
        actor: str,
        filename: str,
        object_key: str,
        content: bytes,
        approval_status: str | None,
        step_sequence: int,
    ) -> dict[str, object]:
        digest = sha256(content).hexdigest()
        report_id = str(uuid4())
        async with self.engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:run_id, 803))"),
                {"run_id": run_id},
            )
            version = int(
                (
                    await connection.execute(
                        text("SELECT coalesce(max(version),0)+1 FROM reports WHERE run_id=:run_id"),
                        {"run_id": run_id},
                    )
                ).scalar_one()
            )
            inserted = await connection.execute(
                text(
                    """INSERT INTO reports
                    (id,tenant_id,run_id,version,filename,object_key,size_bytes,sha256,issued_by,
                     approval_status,source_step_sequence)
                    SELECT :id,:tenant,id,:version,:filename,:object_key,:size,:sha,:actor,
                           :approval,:step FROM runs WHERE id=:run_id AND tenant_id=:tenant
                    RETURNING id"""
                ),
                {
                    "id": report_id,
                    "tenant": tenant_id,
                    "run_id": run_id,
                    "version": version,
                    "filename": filename,
                    "object_key": object_key,
                    "size": len(content),
                    "sha": digest,
                    "actor": actor,
                    "approval": approval_status,
                    "step": step_sequence,
                },
            )
            if inserted.scalar_one_or_none() is None:
                raise LookupError("Run not found")
            details = json.dumps(
                {"version": version, "sha256": digest, "size_bytes": len(content)},
                separators=(",", ":"),
            )
            await connection.execute(
                text(
                    """SELECT forgeagent_append_governance_audit(
                    :tenant,'report_issued',:actor,'report',:id,
                    CAST(:details AS jsonb))"""
                ),
                {"tenant": tenant_id, "actor": actor, "id": report_id, "details": details},
            )
        return {
            "id": report_id,
            "tenant_id": tenant_id,
            "run_id": run_id,
            "version": version,
            "filename": filename,
            "object_key": object_key,
            "size_bytes": len(content),
            "sha256": digest,
            "issued_by": actor,
            "approval_status": approval_status,
            "source_step_sequence": step_sequence,
        }

    async def latest_report(self, tenant_id: str, run_id: str) -> dict[str, object] | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """SELECT * FROM reports
                            WHERE tenant_id=:tenant AND run_id=:run_id
                            ORDER BY version DESC LIMIT 1"""
                        ),
                        {"tenant": tenant_id, "run_id": run_id},
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def get_report(self, tenant_id: str, report_id: str) -> dict[str, object] | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text("SELECT * FROM reports WHERE tenant_id=:tenant AND id=:id"),
                        {"tenant": tenant_id, "id": report_id},
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def record_delivery(self, tenant_id: str, report_id: str, actor: str) -> None:
        async with self.engine.begin() as connection:
            inserted = await connection.execute(
                text(
                    """INSERT INTO report_deliveries (report_id,tenant_id,actor)
                    SELECT id,tenant_id,:actor FROM reports
                    WHERE id=:id AND tenant_id=:tenant RETURNING id"""
                ),
                {"id": report_id, "tenant": tenant_id, "actor": actor},
            )
            if inserted.first() is None:
                raise LookupError("Report not found")
            await connection.execute(
                text(
                    """SELECT forgeagent_append_governance_audit(
                    :tenant,'report_delivered',:actor,'report',:id,'{}'::jsonb)"""
                ),
                {"tenant": tenant_id, "actor": actor, "id": report_id},
            )

    async def get_retention(self, tenant_id: str) -> dict[str, object]:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """SELECT audit_min_days, report_retention_days, legal_hold,
                               updated_by, updated_at
                            FROM governance_retention_policies WHERE tenant_id=:tenant"""
                        ),
                        {"tenant": tenant_id},
                    )
                )
                .mappings()
                .first()
            )
        return (
            dict(row)
            if row
            else {
                "audit_min_days": 365,
                "report_retention_days": 365,
                "legal_hold": False,
                "updated_by": None,
                "updated_at": None,
            }
        )

    async def set_retention(
        self, tenant_id: str, actor: str, audit_days: int, report_days: int, legal_hold: bool
    ) -> dict[str, object]:
        if not 30 <= audit_days <= 3650 or not 30 <= report_days <= 3650:
            raise ValueError("Retention days must be 30-3650")
        details = json.dumps(
            {
                "audit_min_days": audit_days,
                "report_retention_days": report_days,
                "legal_hold": legal_hold,
            },
            separators=(",", ":"),
        )
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    """INSERT INTO governance_retention_policies
                    (tenant_id,audit_min_days,report_retention_days,legal_hold,updated_by)
                    VALUES (:tenant,:audit,:report,:hold,:actor)
                    ON CONFLICT (tenant_id) DO UPDATE SET
                    audit_min_days=excluded.audit_min_days,
                    report_retention_days=excluded.report_retention_days,
                    legal_hold=excluded.legal_hold, updated_by=excluded.updated_by,
                    updated_at=now()"""
                ),
                {
                    "tenant": tenant_id,
                    "audit": audit_days,
                    "report": report_days,
                    "hold": legal_hold,
                    "actor": actor,
                },
            )
            await connection.execute(
                text(
                    """SELECT forgeagent_append_governance_audit(
                    :tenant,'retention_updated',:actor,'tenant',:tenant,
                    CAST(:details AS jsonb))"""
                ),
                {"tenant": tenant_id, "actor": actor, "details": details},
            )
        return await self.get_retention(tenant_id)

    async def list_audit(
        self, tenant_id: str, limit: int = 50, before_id: int | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise ValueError("Audit limit must be 1-100")
        query = "SELECT * FROM governance_audit_events WHERE tenant_id=:tenant"
        params: dict[str, object] = {"tenant": tenant_id, "limit": limit + 1}
        if before_id is not None:
            query += " AND id < :before"
            params["before"] = before_id
        query += " ORDER BY id DESC LIMIT :limit"
        async with self.engine.connect() as connection:
            rows = (await connection.execute(text(query), params)).mappings().all()
        items = [dict(row) for row in rows[:limit]]
        return {
            "items": items,
            "next_before_id": int(items[-1]["id"]) if len(rows) > limit else None,
        }

    async def verify_audit_chain(self, tenant_id: str) -> bool:
        async with self.engine.connect() as connection:
            valid = await connection.scalar(
                text(
                    """SELECT NOT EXISTS (
                        SELECT 1 FROM governance_audit_events e
                        WHERE e.tenant_id=:tenant AND e.event_hash <> encode(digest(
                            coalesce(e.previous_hash, '') || '|' || e.tenant_id || '|' ||
                            e.action || '|' || coalesce(e.actor, '') || '|' ||
                            e.resource_type || '|' || e.resource_id || '|' ||
                            e.details::text || '|' || e.created_at::text,
                            'sha256'), 'hex')
                    ) AND NOT EXISTS (
                        SELECT 1 FROM (
                            SELECT previous_hash,
                                   lag(event_hash) OVER (ORDER BY id) AS expected
                            FROM governance_audit_events WHERE tenant_id=:tenant
                        ) chain WHERE previous_hash IS DISTINCT FROM expected
                    )"""
                ),
                {"tenant": tenant_id},
            )
        return bool(valid)
