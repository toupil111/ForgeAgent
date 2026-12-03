"""PostgreSQL 会话仓库：会话列表、轮次分配与提交幂等。"""

import base64
import binascii
import json
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from harness_core.application.model_binding import ModelBinding, ModelUnavailableError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_services.configuration.repository import PostgresAgentConfigStore


def _model_fields(
    provider: str | None,
    name: str | None,
    prompt_version: str | None,
    agent_version_id: str | None = None,
) -> dict[str, str | None]:
    """Expose the effective demo identity for historical NULL tuples."""
    binding = ModelBinding.from_record(provider, name, prompt_version, agent_version_id)
    return {
        "model_provider": binding.provider,
        "model_name": binding.name,
        "prompt_version": binding.prompt_version,
        "agent_version_id": binding.agent_version_id,
    }


def _encode_cursor(updated_at: datetime, session_id: str) -> str:
    """列表游标只承载排序键，客户端不需要理解其内容。"""
    data = json.dumps([updated_at.isoformat(), session_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded))
        if (
            not isinstance(values, list)
            or len(values) != 2
            or not all(isinstance(value, str) for value in values)
        ):
            raise ValueError
        timestamp = datetime.fromisoformat(values[0])
        session_id = str(UUID(values[1]))
        if timestamp.tzinfo is None:
            raise ValueError
        return timestamp, session_id
    except (binascii.Error, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError("Invalid session cursor") from exc


class PostgresConversationStore:
    """会话只保存历史和顺序；模拟模型仍按每条 Run 的当前输入决策。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create_session(
        self, title: str = "新会话", *, tenant_id: str | None = None, created_by: str | None = None
    ) -> dict[str, Any]:
        clean_title = title.strip()
        if not 1 <= len(clean_title) <= 100:
            raise ValueError("Session title must have 1–100 characters")
        if (tenant_id is None) != (created_by is None):
            raise ValueError("Session ownership requires both tenant and user")
        session_id = str(uuid4())
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text("""INSERT INTO sessions (id, title, tenant_id, created_by)
                        VALUES (:id, :title, :tenant_id, :created_by)
                        RETURNING id, title, created_at, updated_at"""),
                {
                    "id": session_id,
                    "title": clean_title,
                    "tenant_id": tenant_id,
                    "created_by": created_by,
                },
            )
            return dict(row.mappings().one())

    async def get_session(
        self, session_id: str, *, tenant_id: str | None = None
    ) -> dict[str, Any] | None:
        async with self.engine.connect() as connection:
            row = await connection.execute(
                text("""SELECT id, title, created_at, updated_at FROM sessions
                        WHERE id = :id
                        AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"""),
                {"id": session_id, "tenant_id": tenant_id},
            )
            found = row.mappings().first()
            return dict(found) if found is not None else None

    async def list_sessions(
        self, limit: int = 30, cursor: str | None = None, *, tenant_id: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 50:
            raise ValueError("Session page size must be 1–50")
        statement = """SELECT id, title, created_at, updated_at FROM sessions
                       WHERE (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"""
        parameters: dict[str, object] = {"limit": limit + 1, "tenant_id": tenant_id}
        if cursor is not None:
            updated_at, session_id = _decode_cursor(cursor)
            statement += " AND (updated_at, id) < (:updated_at, :id)"
            parameters.update(updated_at=updated_at, id=session_id)
        statement += " ORDER BY updated_at DESC, id DESC LIMIT :limit"
        async with self.engine.connect() as connection:
            rows = (await connection.execute(text(statement), parameters)).mappings().all()
        items = [dict(row) for row in rows[:limit]]
        next_cursor = (
            _encode_cursor(items[-1]["updated_at"], str(items[-1]["id"]))
            if len(rows) > limit
            else None
        )
        return {"items": items, "next_cursor": next_cursor}

    async def create_run(
        self,
        session_id: str,
        run_id: str,
        prompt: str,
        client_turn_id: str,
        *,
        tenant_id: str | None = None,
        created_by: str | None = None,
        origin_traceparent: str | None = None,
        model_binding: ModelBinding | None = None,
        agent_version_id: str | None = None,
        enforce_model_availability: bool = False,
        allowed_external_model_name: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """在会话行锁内检查幂等键与活动 Run，原子写入 Run 和首事件。"""
        if not prompt.strip() or len(prompt) > 500:
            raise ValueError("Prompt must have 1–500 characters")
        try:
            run_id = str(UUID(run_id))
            client_turn_id = str(UUID(client_turn_id))
        except ValueError as exc:
            raise ValueError("Run and client turn IDs must be UUIDs") from exc
        if (tenant_id is None) != (created_by is None):
            raise ValueError("Run ownership requires both tenant and user")
        effective_binding = model_binding or ModelBinding.demo()

        try:
            async with self.engine.begin() as connection:
                session_row = await connection.execute(
                    text("""SELECT title, next_turn FROM sessions WHERE id = :id
                            AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)
                            FOR UPDATE"""),
                    {"id": session_id, "tenant_id": tenant_id},
                )
                session = session_row.mappings().first()
                if session is None:
                    raise LookupError("Session not found")

                # 网络重试先按客户端幂等键查找，不能被自己尚未完成的 Run 拦住。
                existing_row = await connection.execute(
                    text("""SELECT id, status, session_id, turn_index, prompt,
                            model_provider, model_name, prompt_version, agent_version_id FROM runs
                            WHERE session_id = :session_id
                            AND client_turn_id = :client_turn_id
                            AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"""),
                    {
                        "session_id": session_id,
                        "client_turn_id": client_turn_id,
                        "tenant_id": tenant_id,
                    },
                )
                existing = existing_row.mappings().first()
                if existing is not None:
                    if existing["prompt"] != prompt:
                        raise ValueError("Client turn ID was used with another prompt")
                    # Historical NULL tuples mean demo. A retry using the
                    # explicit demo choice still returns that original Run.
                    saved_binding = ModelBinding.from_record(
                        existing["model_provider"],
                        existing["model_name"],
                        existing["prompt_version"],
                        existing["agent_version_id"],
                    )
                    if (
                        saved_binding.choice != effective_binding.choice
                        or saved_binding.agent_version_id != agent_version_id
                    ):
                        raise ValueError("Client turn ID was used with another model binding")
                    return (
                        {
                            "id": existing["id"],
                            "status": existing["status"],
                            "session_id": existing["session_id"],
                            "turn_index": existing["turn_index"],
                            **_model_fields(
                                existing["model_provider"],
                                existing["model_name"],
                                existing["prompt_version"],
                                existing["agent_version_id"],
                            ),
                        },
                        False,
                    )

                # Availability applies to a new Run only. A retry must be
                # able to read its committed binding after deployment changes.
                if agent_version_id is not None:
                    effective_binding = await PostgresAgentConfigStore(
                        self.engine
                    ).resolve_published(
                        connection, agent_version_id, tenant_id or "", effective_binding
                    )
                if (
                    enforce_model_availability
                    and effective_binding.provider == "deepseek"
                    and effective_binding.name != allowed_external_model_name
                ):
                    raise ModelUnavailableError("Selected model is unavailable")

                active = await connection.execute(
                    text("""SELECT 1 FROM runs WHERE session_id = :session_id
                            AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)
                            AND status IN ('queued', 'running', 'waiting_approval')
                            LIMIT 1"""),
                    {"session_id": session_id, "tenant_id": tenant_id},
                )
                if active.first() is not None:
                    raise ValueError("Session already has an active Run")

                turn_index = int(session["next_turn"])
                await connection.execute(
                    text("""INSERT INTO runs
                            (id, prompt, status, session_id, turn_index, client_turn_id,
                             tenant_id, created_by, origin_traceparent,
                             model_provider, model_name, prompt_version, agent_version_id)
                            VALUES (:id, :prompt, 'queued', :session_id,
                                    :turn_index, :client_turn_id, :tenant_id, :created_by,
                                    :origin_traceparent, :model_provider, :model_name,
                                    :prompt_version, :agent_version_id)"""),
                    {
                        "id": run_id,
                        "prompt": prompt,
                        "session_id": session_id,
                        "turn_index": turn_index,
                        "client_turn_id": client_turn_id,
                        "tenant_id": tenant_id,
                        "created_by": created_by,
                        "origin_traceparent": origin_traceparent,
                        "model_provider": (
                            effective_binding.provider
                            if model_binding is not None or agent_version_id is not None
                            else None
                        ),
                        "model_name": (
                            effective_binding.name
                            if model_binding is not None or agent_version_id is not None
                            else None
                        ),
                        "prompt_version": (
                            effective_binding.prompt_version
                            if model_binding is not None or agent_version_id is not None
                            else None
                        ),
                        "agent_version_id": effective_binding.agent_version_id,
                    },
                )
                await connection.execute(
                    text("""INSERT INTO run_events (run_id, kind, payload)
                            VALUES (:id, 'run_queued', '{}'::jsonb)"""),
                    {"id": run_id},
                )
                # 新会话在首轮提交后用用户原始输入生成可识别标题。
                title = str(session["title"])
                if turn_index == 1 and title == "新会话":
                    title = " ".join(prompt.split())[:40]
                await connection.execute(
                    text("""UPDATE sessions SET next_turn = :next_turn,
                            title = :title, updated_at = now() WHERE id = :id
                            AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"""),
                    {
                        "next_turn": turn_index + 1,
                        "title": title,
                        "id": session_id,
                        "tenant_id": tenant_id,
                    },
                )
                return {
                    "id": run_id,
                    "status": "queued",
                    "session_id": session_id,
                    "turn_index": turn_index,
                    "model_provider": effective_binding.provider,
                    "model_name": effective_binding.name,
                    "prompt_version": effective_binding.prompt_version,
                    "agent_version_id": effective_binding.agent_version_id,
                }, True
        except IntegrityError as exc:
            # 部分唯一索引是第二道防线，处理与其他写入者的竞态。
            raise ValueError("Session turn conflicts with an active or duplicate Run") from exc

    async def list_runs(
        self,
        session_id: str,
        limit: int = 30,
        before_turn: int | None = None,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        if not 1 <= limit <= 50:
            raise ValueError("Run page size must be 1–50")
        if before_turn is not None and before_turn <= 0:
            raise ValueError("before_turn must be positive")
        async with self.engine.connect() as connection:
            session = await connection.execute(
                text("""SELECT 1 FROM sessions WHERE id = :id
                        AND (CAST(:tenant_id AS text) IS NULL OR tenant_id = :tenant_id)"""),
                {"id": session_id, "tenant_id": tenant_id},
            )
            if session.first() is None:
                return None
            statement = """SELECT runs.id, runs.prompt, runs.status, runs.result,
                           runs.created_at, runs.updated_at, runs.turn_index,
                           runs.model_provider, runs.model_name, runs.prompt_version,
                           runs.agent_version_id,
                           approvals.status AS approval_status
                           FROM runs LEFT JOIN approvals ON approvals.run_id = runs.id
                           WHERE runs.session_id = :session_id
                             AND (CAST(:tenant_id AS text) IS NULL
                                  OR runs.tenant_id = :tenant_id)"""
            parameters: dict[str, object] = {
                "session_id": session_id,
                "limit": limit + 1,
                "tenant_id": tenant_id,
            }
            if before_turn is not None:
                statement += " AND runs.turn_index < :before_turn"
                parameters["before_turn"] = before_turn
            statement += " ORDER BY runs.turn_index DESC LIMIT :limit"
            rows = (await connection.execute(text(statement), parameters)).mappings().all()
        items = []
        for row in rows[:limit]:
            item = dict(row)
            item.update(
                _model_fields(
                    item["model_provider"],
                    item["model_name"],
                    item["prompt_version"],
                    item["agent_version_id"],
                )
            )
            items.append(item)
        next_before_turn = int(items[-1]["turn_index"]) if len(rows) > limit else None
        return {"items": items, "next_before_turn": next_before_turn}
