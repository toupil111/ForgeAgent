"""Run 的 PostgreSQL 适配器：保存权威状态、执行步骤和供 SSE 读取的事件。"""

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from harness_core.application.model_binding import ModelBinding

# The capability predicate runs before either a lease is taken or a missed
# queue entry is re-enqueued. An unsupported external Run stays in PostgreSQL
# for a Worker configured for that exact model to recover.
_SUPPORTED_BINDING_SQL = """(
    (agent_version_id IS NULL AND (
        (model_provider IS NULL AND model_name IS NULL AND prompt_version IS NULL)
        OR (model_provider = 'demo' AND model_name = 'manufacturing-demo'
            AND prompt_version = 'demo-rules-v1')
        OR (model_provider = 'deepseek'
            AND model_name = CAST(:external_model_name AS text)
            AND prompt_version = 'm5.4-v1')))
    OR (agent_version_id IS NOT NULL AND (
        (model_provider = 'demo' AND model_name = 'manufacturing-demo'
            AND prompt_version = 'demo-rules-v1')
        OR (model_provider = 'deepseek'
            AND model_name = CAST(:external_model_name AS text)
            AND prompt_version LIKE 'prompt-%')))
)"""


class PostgresRunStore:
    """实现 Harness 的存储端口，避免 Agent Loop 直接依赖 SQL。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        # A Worker uses one store instance per active Run. Its token fences writes
        # from an older Worker after a stale lease has been taken over.
        self.lease_token: str | None = None

    async def create(
        self,
        run_id: str,
        prompt: str,
        *,
        tenant_id: str | None = None,
        created_by: str | None = None,
        origin_traceparent: str | None = None,
        model_binding: ModelBinding | None = None,
    ) -> None:
        # 任务与首个事件一起提交，避免客户端看到没有起始事件的 Run。
        if (tenant_id is None) != (created_by is None):
            raise ValueError("Run ownership requires both tenant and user")
        async with self.engine.begin() as connection:
            await connection.execute(
                text("""INSERT INTO runs
                        (id, prompt, status, tenant_id, created_by, origin_traceparent,
                         model_provider, model_name, prompt_version, agent_version_id)
                        VALUES
                        (:id, :prompt, 'queued', :tenant_id, :created_by, :origin_traceparent,
                         :model_provider, :model_name, :prompt_version,
                         :agent_version_id)"""),
                {
                    "id": run_id,
                    "prompt": prompt,
                    "tenant_id": tenant_id,
                    "created_by": created_by,
                    "origin_traceparent": origin_traceparent,
                    "model_provider": model_binding.provider if model_binding else None,
                    "model_name": model_binding.name if model_binding else None,
                    "prompt_version": model_binding.prompt_version if model_binding else None,
                    "agent_version_id": model_binding.agent_version_id if model_binding else None,
                },
            )
            await self._event(connection, run_id, "run_queued", {})

    async def claim(
        self,
        run_id: str,
        stale_after_seconds: int = 30,
        *,
        external_model_name: str | None = None,
    ) -> bool:
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be positive")
        # Lock the Run to serialize duplicate queue messages and stale takeover.
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text(f"""SELECT status,
                        updated_at < now() - (:seconds * interval '1 second') AS stale
                        FROM runs WHERE id = :id AND {_SUPPORTED_BINDING_SQL}
                        FOR UPDATE"""),
                {
                    "id": run_id,
                    "seconds": stale_after_seconds,
                    "external_model_name": external_model_name,
                },
            )
            candidate = row.mappings().first()
            if candidate is None or not (
                candidate["status"] == "queued"
                or (candidate["status"] == "running" and candidate["stale"])
            ):
                return False
            token = str(uuid4())
            await connection.execute(
                text("""UPDATE runs SET status = 'running', lease_token = :token,
                        updated_at = now() WHERE id = :id"""),
                {"id": run_id, "token": token},
            )
            await self._event(
                connection,
                run_id,
                "run_started" if candidate["status"] == "queued" else "run_reclaimed",
                {},
            )
            self.lease_token = token
            return True

    async def heartbeat(self, run_id: str) -> bool:
        """Keep an active lease fresh without emitting an SSE event every few seconds."""
        if self.lease_token is None:
            return False
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text("""UPDATE runs SET updated_at = now() WHERE id = :id
                        AND status = 'running' AND lease_token = :token RETURNING id"""),
                {"id": run_id, "token": self.lease_token},
            )
            return row.first() is not None

    async def is_cancelled(self, run_id: str) -> bool:
        async with self.engine.connect() as connection:
            row = await connection.execute(
                text("SELECT status, lease_token FROM runs WHERE id = :id"), {"id": run_id}
            )
            current = row.mappings().first()
            if current is None:
                return True
            # The old Worker must also stop when a newer Worker has taken over.
            if self.lease_token is not None:
                return bool(
                    current["status"] != "running" or current["lease_token"] != self.lease_token
                )
            return bool(current["status"] == "cancelled")

    async def cancel(self, run_id: str, *, tenant_id: str | None = None) -> bool:
        # A waiting approval can be cancelled before a decision. Locking the Run
        # also serializes this with decide_approval's update of the approval row.
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text("""UPDATE runs SET status = 'cancelled', lease_token = NULL,
                        updated_at = now() WHERE id = :id
                        AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)
                        AND status IN ('queued', 'running', 'waiting_approval') RETURNING id"""),
                {"id": run_id, "tenant_id": tenant_id},
            )
            if row.first() is None:
                return False
            await connection.execute(
                text("""UPDATE approvals SET status = 'cancelled', decided_at = now()
                        WHERE run_id = :id AND status = 'pending'
                        AND EXISTS (SELECT 1 FROM runs WHERE id = :id
                            AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id))"""),
                {"id": run_id, "tenant_id": tenant_id},
            )
            await self._event(connection, run_id, "run_cancelled", {})
            return True

    async def finish(self, run_id: str, status: str, result: str | None = None) -> bool:
        # A cancelled or replaced Worker cannot overwrite a terminal state.
        if status not in {"completed", "failed"}:
            raise ValueError("Invalid terminal status")
        if self.lease_token is None:
            return False
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text("""UPDATE runs SET status = :status, result = :result,
                        lease_token = NULL, updated_at = now() WHERE id = :id
                        AND status = 'running' AND lease_token = :token
                        AND (:status <> 'completed' OR NOT EXISTS (
                            SELECT 1 FROM approvals WHERE run_id = :id AND status = 'rejected'
                        )) RETURNING id"""),
                {"id": run_id, "status": status, "result": result, "token": self.lease_token},
            )
            if row.first() is None:
                return False
            await self._event(connection, run_id, f"run_{status}", {"result": result})
            return True

    async def finish_rejected(self, run_id: str) -> bool:
        """Finish the rejected graph branch only after a Worker owns the Run."""
        if self.lease_token is None:
            return False
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text("""UPDATE runs SET status = 'rejected', lease_token = NULL,
                        updated_at = now() WHERE id = :id AND status = 'running'
                        AND lease_token = :token
                        AND EXISTS (SELECT 1 FROM approvals WHERE run_id = :id
                                    AND status = 'rejected') RETURNING id"""),
                {"id": run_id, "token": self.lease_token},
            )
            if row.first() is None:
                return False
            await self._event(connection, run_id, "run_rejected", {})
            return True

    async def request_approval(self, run_id: str, draft: str) -> bool:
        """Pause a draft after the graph checkpoint has recorded its interrupt."""
        if self.lease_token is None:
            return False
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text("""UPDATE runs SET status = 'waiting_approval', result = :draft,
                        lease_token = NULL, updated_at = now() WHERE id = :id
                        AND status = 'running' AND lease_token = :token RETURNING id"""),
                {"id": run_id, "draft": draft, "token": self.lease_token},
            )
            if row.first() is None:
                return False
            await connection.execute(
                text("INSERT INTO approvals (run_id, status) VALUES (:id, 'pending')"),
                {"id": run_id},
            )
            await self._event(connection, run_id, "approval_requested", {})
            return True

    async def decide_approval(
        self,
        run_id: str,
        decision: str,
        actor: str = "local_demo_reviewer",
        *,
        tenant_id: str | None = None,
    ) -> tuple[bool, str, str]:
        """Persist one decision and the matching Run transition in one transaction.

        A repeat of the same decision is accepted as an idempotent read; an
        opposite decision or a decision after cancellation raises ValueError.
        """
        if decision not in {"approved", "rejected"}:
            raise ValueError("Invalid approval decision")
        async with self.engine.begin() as connection:
            # All approval writers lock the parent Run first, including cancel().
            run = (
                (
                    await connection.execute(
                        text("""SELECT status FROM runs WHERE id = :id
                                AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)
                                FOR UPDATE"""),
                        {"id": run_id, "tenant_id": tenant_id},
                    )
                )
                .mappings()
                .first()
            )
            if run is None:
                raise ValueError("Approval is not available")
            approval = (
                (
                    await connection.execute(
                        text("SELECT status FROM approvals WHERE run_id = :id"), {"id": run_id}
                    )
                )
                .mappings()
                .first()
            )
            if approval is None:
                raise ValueError("Approval is not available")
            if approval["status"] == decision:
                return False, str(run["status"]), decision
            if run["status"] != "waiting_approval" or approval["status"] != "pending":
                raise ValueError("Approval has already been resolved")

            await connection.execute(
                text("""UPDATE approvals SET status = :decision, actor = :actor,
                        decided_at = now() WHERE run_id = :id
                        AND EXISTS (SELECT 1 FROM runs WHERE id = :id
                            AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id))"""),
                {"id": run_id, "decision": decision, "actor": actor, "tenant_id": tenant_id},
            )
            # Both decisions resume LangGraph; its selected branch then records
            # the terminal Run state under a Worker lease.
            next_status = "queued"
            await connection.execute(
                text("""UPDATE runs SET status = :status, updated_at = now()
                        WHERE id = :id
                        AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"""),
                {"id": run_id, "status": next_status, "tenant_id": tenant_id},
            )
            await self._event(
                connection, run_id, "approval_decided", {"decision": decision, "actor": actor}
            )
            # 审批状态、Run 状态、SSE 事件和审计记录同事务提交；
            # 上面的幂等返回与冲突检查都在此之前，因此不会补写重复或相反决定。
            await connection.execute(
                text("""INSERT INTO audit_events (run_id, action, actor, details)
                        SELECT id, 'approval_decided', :actor, :details FROM runs
                        WHERE id = :run_id
                        AND (CAST(:tenant_id AS text) IS NULL
                             OR tenant_id = :tenant_id)""").bindparams(
                    bindparam("details", type_=JSONB)
                ),
                {
                    "run_id": run_id,
                    "actor": actor,
                    "details": {"decision": decision},
                    "tenant_id": tenant_id,
                },
            )
            if tenant_id is not None:
                await connection.execute(
                    text(
                        """SELECT forgeagent_append_governance_audit(
                        :tenant,'approval_decided',:actor,'run',:run_id,
                        jsonb_build_object('decision',CAST(:decision AS text)))"""
                    ),
                    {
                        "tenant": tenant_id,
                        "actor": actor,
                        "run_id": run_id,
                        "decision": decision,
                    },
                )
            return True, next_status, decision

    async def scan_recoverable(
        self, older_than_seconds: int, *, external_model_name: str | None = None
    ) -> list[str]:
        """Find missed queue entries and expired Worker leases for re-enqueue.

        Both candidates use a quiet period to avoid repeatedly queueing work
        that was just created or is still receiving heartbeats.
        """
        if older_than_seconds <= 0:
            raise ValueError("older_than_seconds must be positive")
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text(f"""SELECT id FROM runs WHERE status IN ('queued', 'running')
                        AND updated_at < now() - (:seconds * interval '1 second')
                        AND {_SUPPORTED_BINDING_SQL}
                        ORDER BY updated_at LIMIT 100"""),
                {"seconds": older_than_seconds, "external_model_name": external_model_name},
            )
            return list(rows.scalars().all())

    async def append_event(self, run_id: str, kind: str, payload: Mapping[str, object]) -> None:
        # 与取消/完成争用同一行锁，避免终态之后再提交普通事件。
        async with self.engine.begin() as connection:
            if await self._lock_running_owned(connection, run_id):
                await self._event(connection, run_id, kind, payload)

    async def record_step(
        self,
        run_id: str,
        sequence: int,
        kind: str,
        status: str,
        payload: Mapping[str, object],
    ) -> None:
        # 行锁让同一 Run 的步骤写入与取消按事务顺序提交。
        # 步骤与 step_recorded 事件共用事务，避免只留下其中一项。
        # Retry after a crash may replay an already saved sequence. An identical
        # step is safe to ignore; a different payload must surface a conflict.
        statement = text("""INSERT INTO run_steps (run_id, sequence, kind, status, payload)
                            SELECT :run_id, :sequence, :kind, :status, :payload
                            FROM runs WHERE id = :run_id AND status = 'running'
                            AND lease_token = :token
                            ON CONFLICT (run_id, sequence) DO NOTHING
                            RETURNING id""").bindparams(bindparam("payload", type_=JSONB))
        async with self.engine.begin() as connection:
            if not await self._lock_running_owned(connection, run_id):
                return
            inserted = await connection.execute(
                statement,
                {
                    "run_id": run_id,
                    "sequence": sequence,
                    "kind": kind,
                    "status": status,
                    "payload": dict(payload),
                    "token": self.lease_token,
                },
            )
            if inserted.first() is not None:
                await self._event(
                    connection,
                    run_id,
                    "step_recorded",
                    {"sequence": sequence, "kind": kind, "status": status},
                )
            else:
                existing = (
                    (
                        await connection.execute(
                            text("""SELECT kind, status, payload FROM run_steps
                            WHERE run_id = :run_id AND sequence = :sequence"""),
                            {"run_id": run_id, "sequence": sequence},
                        )
                    )
                    .mappings()
                    .first()
                )
                if existing is None or (
                    existing["kind"],
                    existing["status"],
                    existing["payload"],
                ) != (kind, status, dict(payload)):
                    raise ValueError("Run step sequence has conflicting content")

    async def get(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT id, prompt, status, result, session_id, turn_index, "
                            "created_at, updated_at, tenant_id, created_by, origin_traceparent, "
                            "model_provider, model_name, prompt_version, agent_version_id "
                            "FROM runs WHERE id = :id "
                            "AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"
                        ),
                        {"id": run_id, "tenant_id": tenant_id},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            run = dict(row)
            binding = ModelBinding.from_record(
                run["model_provider"],
                run["model_name"],
                run["prompt_version"],
                run["agent_version_id"],
            )
            run.update(
                model_provider=binding.provider,
                model_name=binding.name,
                prompt_version=binding.prompt_version,
                agent_version_id=binding.agent_version_id,
            )
            steps = (
                (
                    await connection.execute(
                        text("""SELECT sequence, kind, status, payload, created_at FROM run_steps
                        WHERE run_id = :id ORDER BY sequence"""),
                        {"id": run_id},
                    )
                )
                .mappings()
                .all()
            )
            approval = (
                (
                    await connection.execute(
                        text("""SELECT status, actor, decided_at, created_at FROM approvals
                        WHERE run_id = :id"""),
                        {"id": run_id},
                    )
                )
                .mappings()
                .first()
            )
            return {
                **run,
                "steps": [dict(step) for step in steps],
                "approval": dict(approval) if approval is not None else None,
            }

    async def events_after(
        self, run_id: str, after_id: int, *, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        # SSE 用事件 ID 作游标；分批读取，避免一次加载全部历史事件。
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        text("""SELECT e.id, e.kind, e.payload, e.created_at
                        FROM run_events e JOIN runs r ON r.id = e.run_id
                        WHERE e.run_id = :id AND e.id > :after_id
                          AND (CAST(:tenant_id AS text) IS NULL OR r.tenant_id = :tenant_id)
                        ORDER BY e.id LIMIT 100"""),
                        {"id": run_id, "after_id": after_id, "tenant_id": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
            return [dict(row) for row in rows]

    async def _event(
        self,
        connection: AsyncConnection,
        run_id: str,
        kind: str,
        payload: Mapping[str, object],
        active_only: bool = False,
    ) -> None:
        sql = """INSERT INTO run_events (run_id, kind, payload)
                 SELECT :run_id, :kind, :payload FROM runs WHERE id = :run_id"""
        if active_only:
            # 对普通运行事件应用状态过滤；生命周期事件由调用者在事务内写入。
            sql += " AND status = 'running'"
        statement = text(sql).bindparams(bindparam("payload", type_=JSONB))
        await connection.execute(
            statement, {"run_id": run_id, "kind": kind, "payload": dict(payload)}
        )

    async def _lock_running_owned(self, connection: AsyncConnection, run_id: str) -> bool:
        """Lock an active Run only when this Worker still owns its lease."""
        if self.lease_token is None:
            return False
        row = await connection.execute(
            text("""SELECT 1 FROM runs WHERE id = :id AND status = 'running'
                    AND lease_token = :token FOR UPDATE"""),
            {"id": run_id, "token": self.lease_token},
        )
        return row.scalar_one_or_none() is not None
