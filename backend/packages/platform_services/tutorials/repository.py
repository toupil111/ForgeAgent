"""PostgreSQL enforcement for evidence-bound equipment tutorial progression."""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Any, cast
from uuid import uuid4

from domain_services.tutorials import (
    TutorialCommand,
    TutorialStepInput,
    TutorialStepView,
    format_tutorial_step,
)
from domain_services.tutorials.models import TutorialAction
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


@dataclass(frozen=True, slots=True)
class EquipmentTutorialInput:
    document_id: str
    document_version_id: str
    title: str
    trigger_question: str
    steps: tuple[TutorialStepInput, ...]


class PostgresEquipmentTutorialStore:
    """All reads re-check document validity and the user's current manufacturing grant."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create_tutorial(
        self, tenant_id: str, user_id: str, item: EquipmentTutorialInput
    ) -> dict[str, object]:
        if not item.steps:
            raise ValueError("Tutorial requires at least one step")
        if len(item.steps) > 50:
            raise ValueError("Tutorial supports at most 50 steps")
        ordinals = [step.chunk_ordinal for step in item.steps]
        if len(set(ordinals)) != len(ordinals):
            raise ValueError("Tutorial source chunks must be unique")
        tutorial_id = str(uuid4())
        async with self.engine.begin() as connection:
            tutorial = (
                (
                    await connection.execute(
                        text(
                            """INSERT INTO equipment_tutorials
                            (id, tenant_id, equipment_asset_id, line_id, document_id,
                             document_version_id, title, trigger_question, created_by)
                            SELECT :id, d.tenant_id, d.equipment_asset_id, d.line_id, d.id,
                                   v.id, :title, :question, u.id
                            FROM knowledge_documents d
                            JOIN knowledge_document_versions v
                              ON v.id=:version_id AND v.tenant_id=d.tenant_id
                             AND v.document_id=d.id AND v.status='completed'
                            JOIN users u ON u.id=:user_id AND u.tenant_id=d.tenant_id AND u.active
                            WHERE d.id=:document_id AND d.tenant_id=:tenant_id
                              AND d.document_kind='equipment'
                              AND d.publication_status='approved'
                            RETURNING id, tenant_id, equipment_asset_id, line_id,
                                      document_id, document_version_id, title,
                                      trigger_question, status, created_by,
                                      created_at, updated_at"""
                        ),
                        {
                            "id": tutorial_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                            "document_id": item.document_id,
                            "version_id": item.document_version_id,
                            "title": item.title,
                            "question": " ".join(item.trigger_question.split()),
                        },
                    )
                )
                .mappings()
                .first()
            )
            if tutorial is None:
                raise LookupError("Approved equipment document version not found")
            for ordinal, step in enumerate(item.steps, start=1):
                inserted = await connection.execute(
                    text(
                        """INSERT INTO equipment_tutorial_steps
                        (id, tenant_id, tutorial_id, ordinal, title, source_chunk_id,
                         instruction, source_content_sha256, risk_level, required_ppe,
                         requires_shutdown, requires_loto, confirmation_prompt)
                        SELECT :id, t.tenant_id, t.id, :ordinal, :title, c.id,
                               c.content, c.content_sha256, :risk_level,
                               CAST(:required_ppe AS jsonb), :requires_shutdown,
                               :requires_loto, :confirmation_prompt
                        FROM equipment_tutorials t
                        JOIN knowledge_chunks c
                          ON c.document_version_id=t.document_version_id
                         AND c.tenant_id=t.tenant_id AND c.ordinal=:chunk_ordinal
                        WHERE t.id=:tutorial_id AND t.tenant_id=:tenant_id
                        RETURNING id"""
                    ),
                    {
                        "id": str(uuid4()),
                        "tenant_id": tenant_id,
                        "tutorial_id": tutorial_id,
                        "ordinal": ordinal,
                        "title": step.title,
                        "chunk_ordinal": step.chunk_ordinal,
                        "risk_level": step.risk_level,
                        "required_ppe": json.dumps(step.required_ppe, ensure_ascii=False),
                        "requires_shutdown": step.requires_shutdown,
                        "requires_loto": step.requires_loto,
                        "confirmation_prompt": step.confirmation_prompt,
                    },
                )
                if inserted.first() is None:
                    raise LookupError("Tutorial source chunk not found in selected version")
            published = (
                (
                    await connection.execute(
                        text(
                            """UPDATE equipment_tutorials
                            SET status='published', published_by=:user_id,
                                published_at=now(), updated_at=now()
                            WHERE id=:id AND tenant_id=:tenant_id AND status='draft'
                            RETURNING id, tenant_id, equipment_asset_id, line_id,
                                      document_id, document_version_id, title,
                                      trigger_question, status, created_by, published_by,
                                      published_at, created_at, updated_at"""
                        ),
                        {"id": tutorial_id, "tenant_id": tenant_id, "user_id": user_id},
                    )
                )
                .mappings()
                .one()
            )
        result = dict(published)
        result["step_count"] = len(item.steps)
        return result

    async def list_tutorials(
        self,
        tenant_id: str,
        user_id: str,
        *,
        include_all: bool = False,
    ) -> list[dict[str, object]]:
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        text(
                            """SELECT t.id, t.title, t.trigger_question, t.status,
                                      t.document_id, t.document_version_id,
                                      a.asset_code, a.name AS asset_name, a.manufacturer,
                                      a.model AS equipment_model, a.equipment_type,
                                      l.code AS line_code, d.title AS document_title,
                                      d.business_version, d.effective_from, d.effective_to,
                                      v.version_number, v.original_filename,
                                      count(s.id)::int AS step_count,
                                      bool_or(s.risk_level IN ('high','critical')) AS has_high_risk,
                                      t.created_at, t.published_at
                            FROM equipment_tutorials t
                            JOIN equipment_assets a ON a.id=t.equipment_asset_id
                              AND a.tenant_id=t.tenant_id AND a.line_id=t.line_id
                            JOIN manufacturing_lines l ON l.id=t.line_id
                              AND l.tenant_id=t.tenant_id
                            JOIN knowledge_documents d ON d.id=t.document_id
                              AND d.tenant_id=t.tenant_id
                            JOIN knowledge_document_versions v ON v.id=t.document_version_id
                              AND v.tenant_id=t.tenant_id AND v.document_id=t.document_id
                            JOIN equipment_tutorial_steps s ON s.tutorial_id=t.id
                              AND s.tenant_id=t.tenant_id
                            WHERE t.tenant_id=:tenant_id AND (
                              :include_all OR (
                                t.status='published' AND a.active
                                AND d.publication_status='approved'
                                AND d.effective_from <= CURRENT_DATE
                                AND (d.effective_to IS NULL OR d.effective_to >= CURRENT_DATE)
                                AND EXISTS (SELECT 1 FROM manufacturing_access_grants g
                                  WHERE g.tenant_id=t.tenant_id AND g.user_id=:user_id
                                    AND g.line_id=t.line_id
                                    AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to)))
                            GROUP BY t.id, a.id, l.code, d.id, v.id
                            ORDER BY a.asset_code, t.title"""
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

    async def retire_tutorial(self, tenant_id: str, tutorial_id: str) -> bool:
        async with self.engine.begin() as connection:
            result = await connection.execute(
                text(
                    """UPDATE equipment_tutorials SET status='retired', updated_at=now()
                    WHERE id=:id AND tenant_id=:tenant_id AND status='published'"""
                ),
                {"id": tutorial_id, "tenant_id": tenant_id},
            )
            if result.rowcount == 1:
                await connection.execute(
                    text(
                        """UPDATE equipment_tutorial_sessions
                        SET status='invalidated', confirmation_token_hash=NULL, updated_at=now()
                        WHERE tutorial_id=:id AND tenant_id=:tenant_id AND status='active'"""
                    ),
                    {"id": tutorial_id, "tenant_id": tenant_id},
                )
        return result.rowcount == 1

    async def command(
        self,
        tenant_id: str,
        user_id: str,
        interaction_id: str,
        command: TutorialCommand,
    ) -> dict[str, Any]:
        async with self.engine.begin() as connection:
            if command.action == "start":
                return await self._start(connection, tenant_id, user_id, interaction_id, command)
            return await self._advance(connection, tenant_id, user_id, interaction_id, command)

    async def _start(
        self,
        connection: AsyncConnection,
        tenant_id: str,
        user_id: str,
        interaction_id: str,
        command: TutorialCommand,
    ) -> dict[str, Any]:
        assert command.asset_code is not None and command.question is not None
        tutorial = (
            (
                await connection.execute(
                    text(
                        """SELECT t.id FROM equipment_tutorials t
                        JOIN equipment_assets a ON a.id=t.equipment_asset_id
                          AND a.tenant_id=t.tenant_id AND a.active
                        JOIN knowledge_documents d ON d.id=t.document_id
                          AND d.tenant_id=t.tenant_id
                        WHERE t.tenant_id=:tenant_id AND t.status='published'
                          AND lower(a.asset_code)=lower(:asset_code)
                          AND lower(t.trigger_question)=lower(:question)
                          AND d.publication_status='approved'
                          AND d.effective_from <= CURRENT_DATE
                          AND (d.effective_to IS NULL OR d.effective_to >= CURRENT_DATE)
                          AND EXISTS (SELECT 1 FROM manufacturing_access_grants g
                            WHERE g.tenant_id=t.tenant_id AND g.user_id=:user_id
                              AND g.line_id=t.line_id
                              AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to)"""
                    ),
                    {
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "asset_code": command.asset_code,
                        "question": command.question,
                    },
                )
            )
            .mappings()
            .first()
        )
        if tutorial is None:
            raise LookupError("No authorized current tutorial matches this equipment and question")
        session_id = str(uuid4())
        session: dict[str, Any] = dict(
            (
                await connection.execute(
                    text(
                        """INSERT INTO equipment_tutorial_sessions
                        (id, tenant_id, user_id, interaction_id, tutorial_id)
                        VALUES (:id, :tenant_id, :user_id, :interaction_id, :tutorial_id)
                        ON CONFLICT (tenant_id, user_id, interaction_id) DO UPDATE
                        SET tutorial_id=EXCLUDED.tutorial_id, current_ordinal=1,
                            confirmed_ordinal=NULL, confirmation_token_hash=NULL,
                            status='active', updated_at=now()
                        RETURNING id, tutorial_id, current_ordinal, confirmed_ordinal, status"""
                    ),
                    {
                        "id": session_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "interaction_id": interaction_id,
                        "tutorial_id": tutorial["id"],
                    },
                )
            )
            .mappings()
            .one()
        )
        session["interaction_id"] = interaction_id
        await self._event(
            connection, tenant_id, str(session["id"]), user_id, "start", None, 1, "shown"
        )
        return await self._render(connection, tenant_id, user_id, session, command.action)

    async def _advance(
        self,
        connection: AsyncConnection,
        tenant_id: str,
        user_id: str,
        interaction_id: str,
        command: TutorialCommand,
    ) -> dict[str, Any]:
        session_row = (
            (
                await connection.execute(
                    text(
                        """SELECT id, tutorial_id, current_ordinal, confirmed_ordinal,
                                  confirmation_token_hash, status
                        FROM equipment_tutorial_sessions
                        WHERE tenant_id=:tenant_id AND user_id=:user_id
                          AND interaction_id=:interaction_id
                        FOR UPDATE"""
                    ),
                    {
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "interaction_id": interaction_id,
                    },
                )
            )
            .mappings()
            .first()
        )
        if session_row is None or session_row["status"] != "active":
            raise LookupError("No active tutorial session")
        session: dict[str, Any] = dict(session_row)
        current = int(session["current_ordinal"])
        if not await self._is_authorized(
            connection, tenant_id, user_id, str(session["tutorial_id"])
        ):
            await connection.execute(
                text(
                    """UPDATE equipment_tutorial_sessions
                    SET status='invalidated', confirmation_token_hash=NULL, updated_at=now()
                    WHERE id=:id AND tenant_id=:tenant_id"""
                ),
                {"id": session["id"], "tenant_id": tenant_id},
            )
            await self._event(
                connection,
                tenant_id,
                str(session["id"]),
                user_id,
                "invalidate",
                current,
                current,
                "refused",
            )
            return {
                "interaction_id": interaction_id,
                "tutorial_id": session["tutorial_id"],
                "status": "invalidated",
                "action": command.action,
                "blocked": True,
                "confirmation_token": None,
                "step": None,
                "answer": (
                    "教程已停止：设备授权、教程状态或来源文档有效性已经变化。"
                    "请联系管理员核对，不能继续使用历史步骤。"
                ),
            }
        total = await self._step_count(connection, tenant_id, str(session["tutorial_id"]))
        risk = await self._risk_level(connection, tenant_id, str(session["tutorial_id"]), current)
        requires_confirmation = risk in {"high", "critical"}
        if command.action == "confirm":
            supplied = command.confirmation_token or ""
            expected = session["confirmation_token_hash"]
            digest = hashlib.sha256(supplied.encode()).hexdigest()
            if (
                not requires_confirmation
                or not isinstance(expected, str)
                or not hmac.compare_digest(expected, digest)
            ):
                await self._event(
                    connection,
                    tenant_id,
                    str(session["id"]),
                    user_id,
                    "confirm",
                    current,
                    current,
                    "refused",
                )
                raise ValueError("Safety confirmation is invalid or expired")
            await connection.execute(
                text(
                    """UPDATE equipment_tutorial_sessions
                    SET confirmed_ordinal=current_ordinal, confirmation_token_hash=NULL,
                        updated_at=now() WHERE id=:id AND tenant_id=:tenant_id"""
                ),
                {"id": session["id"], "tenant_id": tenant_id},
            )
            session["confirmed_ordinal"] = current
            session["confirmation_token_hash"] = None
            await self._event(
                connection,
                tenant_id,
                str(session["id"]),
                user_id,
                "confirm",
                current,
                current,
                "confirmed",
            )
            return await self._render(connection, tenant_id, user_id, session, command.action)
        if command.action == "next":
            if requires_confirmation and session["confirmed_ordinal"] != current:
                await self._event(
                    connection,
                    tenant_id,
                    str(session["id"]),
                    user_id,
                    "next",
                    current,
                    current,
                    "blocked",
                )
                return await self._render(
                    connection, tenant_id, user_id, dict(session), command.action
                )
            if current >= total:
                await connection.execute(
                    text(
                        """UPDATE equipment_tutorial_sessions
                        SET status='completed', confirmation_token_hash=NULL, updated_at=now()
                        WHERE id=:id AND tenant_id=:tenant_id"""
                    ),
                    {"id": session["id"], "tenant_id": tenant_id},
                )
                await self._event(
                    connection,
                    tenant_id,
                    str(session["id"]),
                    user_id,
                    "complete",
                    current,
                    current,
                    "completed",
                )
                return {
                    "interaction_id": interaction_id,
                    "tutorial_id": session["tutorial_id"],
                    "status": "completed",
                    "action": "next",
                    "blocked": False,
                    "confirmation_token": None,
                    "step": None,
                    "answer": (
                        "教程已完成。完成记录只代表学习流程结束，不代表获得操作资质，"
                        "也不证明现场设备状态；请继续遵循企业培训和现场授权。"
                    ),
                }
            next_ordinal = current + 1
            await connection.execute(
                text(
                    """UPDATE equipment_tutorial_sessions
                    SET current_ordinal=:next, confirmed_ordinal=NULL,
                        confirmation_token_hash=NULL, updated_at=now()
                    WHERE id=:id AND tenant_id=:tenant_id"""
                ),
                {"next": next_ordinal, "id": session["id"], "tenant_id": tenant_id},
            )
            session["current_ordinal"] = next_ordinal
            session["confirmed_ordinal"] = None
            await self._event(
                connection,
                tenant_id,
                str(session["id"]),
                user_id,
                "next",
                current,
                next_ordinal,
                "shown",
            )
            return await self._render(connection, tenant_id, user_id, session, command.action)
        if command.action == "back":
            previous = max(1, current - 1)
            await connection.execute(
                text(
                    """UPDATE equipment_tutorial_sessions
                    SET current_ordinal=:previous, confirmed_ordinal=NULL,
                        confirmation_token_hash=NULL, updated_at=now()
                    WHERE id=:id AND tenant_id=:tenant_id"""
                ),
                {"previous": previous, "id": session["id"], "tenant_id": tenant_id},
            )
            session["current_ordinal"] = previous
            session["confirmed_ordinal"] = None
            await self._event(
                connection,
                tenant_id,
                str(session["id"]),
                user_id,
                "back",
                current,
                previous,
                "shown",
            )
            return await self._render(connection, tenant_id, user_id, session, command.action)
        await self._event(
            connection,
            tenant_id,
            str(session["id"]),
            user_id,
            command.action,
            current,
            current,
            "shown",
        )
        return await self._render(connection, tenant_id, user_id, dict(session), command.action)

    async def _render(
        self,
        connection: AsyncConnection,
        tenant_id: str,
        user_id: str,
        session: dict[str, Any],
        action: str,
    ) -> dict[str, Any]:
        del user_id
        row = (
            (
                await connection.execute(
                    text(
                        """SELECT t.title AS tutorial_title, a.asset_code, a.manufacturer,
                                  a.model AS equipment_model, s.ordinal,
                                  (SELECT count(*)::int FROM equipment_tutorial_steps total
                                   WHERE total.tutorial_id=s.tutorial_id
                                     AND total.tenant_id=s.tenant_id) AS total_steps,
                                  s.title, s.instruction, s.risk_level, s.required_ppe,
                                  s.requires_shutdown, s.requires_loto, s.confirmation_prompt,
                                  d.title AS document_title, v.version_number,
                                  v.original_filename, c.ordinal AS chunk_ordinal,
                                  s.source_content_sha256
                        FROM equipment_tutorial_steps s
                        JOIN equipment_tutorials t ON t.id=s.tutorial_id
                          AND t.tenant_id=s.tenant_id
                        JOIN equipment_assets a ON a.id=t.equipment_asset_id
                          AND a.tenant_id=t.tenant_id
                        JOIN knowledge_documents d ON d.id=t.document_id
                          AND d.tenant_id=t.tenant_id
                        JOIN knowledge_document_versions v ON v.id=t.document_version_id
                          AND v.tenant_id=t.tenant_id
                        JOIN knowledge_chunks c ON c.id=s.source_chunk_id
                        WHERE s.tenant_id=:tenant_id AND s.tutorial_id=:tutorial_id
                          AND s.ordinal=:ordinal"""
                    ),
                    {
                        "tenant_id": tenant_id,
                        "tutorial_id": session["tutorial_id"],
                        "ordinal": session["current_ordinal"],
                    },
                )
            )
            .mappings()
            .one()
        )
        step = TutorialStepView.model_validate(dict(row))
        blocked = step.requires_confirmation and session.get("confirmed_ordinal") != step.ordinal
        token = None
        if blocked:
            token = secrets.token_hex(4).upper()
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            await connection.execute(
                text(
                    """UPDATE equipment_tutorial_sessions SET confirmation_token_hash=:token,
                       updated_at=now() WHERE id=:id AND tenant_id=:tenant_id"""
                ),
                {"token": token_hash, "id": session["id"], "tenant_id": tenant_id},
            )
        answer = format_tutorial_step(
            step,
            action=cast(TutorialAction, action),
            blocked=blocked,
            confirmation_token=token,
        )
        return {
            "interaction_id": session.get("interaction_id"),
            "tutorial_id": session["tutorial_id"],
            "status": "active",
            "action": action,
            "blocked": blocked,
            "confirmation_token": token,
            "step": step.model_dump(),
            "answer": answer,
        }

    @staticmethod
    async def _is_authorized(
        connection: AsyncConnection, tenant_id: str, user_id: str, tutorial_id: str
    ) -> bool:
        return (
            await connection.execute(
                text(
                    """SELECT 1 FROM equipment_tutorials t
                    JOIN equipment_assets a ON a.id=t.equipment_asset_id
                      AND a.tenant_id=t.tenant_id AND a.active
                    JOIN knowledge_documents d ON d.id=t.document_id
                      AND d.tenant_id=t.tenant_id
                    WHERE t.id=:tutorial_id AND t.tenant_id=:tenant_id
                      AND t.status='published' AND d.publication_status='approved'
                      AND d.effective_from <= CURRENT_DATE
                      AND (d.effective_to IS NULL OR d.effective_to >= CURRENT_DATE)
                      AND EXISTS (SELECT 1 FROM manufacturing_access_grants g
                        WHERE g.tenant_id=t.tenant_id AND g.user_id=:user_id
                          AND g.line_id=t.line_id
                          AND CURRENT_DATE BETWEEN g.valid_from AND g.valid_to)"""
                ),
                {"tutorial_id": tutorial_id, "tenant_id": tenant_id, "user_id": user_id},
            )
        ).first() is not None

    @staticmethod
    async def _step_count(connection: AsyncConnection, tenant_id: str, tutorial_id: str) -> int:
        return int(
            (
                await connection.execute(
                    text(
                        """SELECT count(*) FROM equipment_tutorial_steps
                        WHERE tenant_id=:tenant_id AND tutorial_id=:tutorial_id"""
                    ),
                    {"tenant_id": tenant_id, "tutorial_id": tutorial_id},
                )
            ).scalar_one()
        )

    @staticmethod
    async def _risk_level(
        connection: AsyncConnection, tenant_id: str, tutorial_id: str, ordinal: int
    ) -> str:
        return str(
            (
                await connection.execute(
                    text(
                        """SELECT risk_level FROM equipment_tutorial_steps
                        WHERE tenant_id=:tenant_id AND tutorial_id=:tutorial_id
                          AND ordinal=:ordinal"""
                    ),
                    {
                        "tenant_id": tenant_id,
                        "tutorial_id": tutorial_id,
                        "ordinal": ordinal,
                    },
                )
            ).scalar_one()
        )

    @staticmethod
    async def _event(
        connection: AsyncConnection,
        tenant_id: str,
        session_id: str,
        user_id: str,
        action: str,
        from_ordinal: int | None,
        to_ordinal: int | None,
        outcome: str,
    ) -> None:
        await connection.execute(
            text(
                """INSERT INTO equipment_tutorial_events
                (tenant_id, session_id, user_id, action, from_ordinal, to_ordinal, outcome)
                VALUES (:tenant_id, :session_id, :user_id, :action,
                        :from_ordinal, :to_ordinal, :outcome)"""
            ),
            {
                "tenant_id": tenant_id,
                "session_id": session_id,
                "user_id": user_id,
                "action": action,
                "from_ordinal": from_ordinal,
                "to_ordinal": to_ordinal,
                "outcome": outcome,
            },
        )
