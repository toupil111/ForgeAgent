"""租户 Tool 版本仓库；只引用已编译的只读适配器合同。"""

import json
import math
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from platform_services.configuration.tool_catalog import ToolAdapter, builtin_adapters, get_adapter

_FIELDS = (
    "id, tenant_id, adapter_key, revision, description, arguments_schema, "
    "timeout_seconds, status, published_at, created_at"
)


class PostgresToolConfigStore:
    """创建不可变 Tool 版本，并在 Agent 草稿上固定租户内的版本集合。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def list_versions(self, tenant_id: str) -> list[dict[str, Any]]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text(
                    f"SELECT {_FIELDS} FROM tool_versions WHERE tenant_id = :tenant_id "
                    "ORDER BY adapter_key, revision DESC"
                ),
                {"tenant_id": tenant_id},
            )
            return [dict(row) for row in rows.mappings().all()]

    async def get_version(self, version_id: str, tenant_id: str) -> dict[str, Any] | None:
        async with self.engine.connect() as connection:
            row = await connection.execute(
                text(
                    f"SELECT {_FIELDS} FROM tool_versions WHERE id = :id AND tenant_id = :tenant_id"
                ),
                {"id": version_id, "tenant_id": tenant_id},
            )
            found = row.mappings().first()
            return dict(found) if found is not None else None

    async def create_version(
        self, tenant_id: str, adapter_key: str, timeout_seconds: float
    ) -> dict[str, Any]:
        adapter = get_adapter(adapter_key)
        if adapter is None:
            raise ValueError("Unknown read-only Tool adapter")
        self._validate_timeout(timeout_seconds, adapter)
        if not tenant_id:
            raise ValueError("Tenant ID is required")
        try:
            async with self.engine.begin() as connection:
                # Separate Agent drafts may create versions at the same time.
                await connection.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": f"tool-version:{tenant_id}:{adapter_key}"},
                )
                row = await connection.execute(
                    text(
                        "INSERT INTO tool_versions "
                        "(id, tenant_id, adapter_key, revision, description, "
                        "arguments_schema, timeout_seconds) "
                        "SELECT :id, :tenant_id, :adapter_key, "
                        "COALESCE(MAX(revision), 0) + 1, :description, "
                        "CAST(:arguments_schema AS jsonb), :timeout_seconds "
                        "FROM tool_versions WHERE tenant_id = :tenant_id "
                        f"AND adapter_key = :adapter_key RETURNING {_FIELDS}"
                    ),
                    {
                        "id": str(uuid4()),
                        "tenant_id": tenant_id,
                        "adapter_key": adapter_key,
                        "description": adapter.description,
                        "arguments_schema": json.dumps(adapter.arguments_schema, sort_keys=True),
                        "timeout_seconds": timeout_seconds,
                    },
                )
                return dict(row.mappings().one())
        except IntegrityError as exc:
            raise ValueError("Tenant or Tool version is unavailable") from exc

    async def publish_version(self, version_id: str, tenant_id: str) -> dict[str, Any]:
        return await self._transition(version_id, tenant_id, "draft", "published")

    async def disable_version(self, version_id: str, tenant_id: str) -> dict[str, Any]:
        return await self._transition(version_id, tenant_id, "published", "disabled")

    async def _transition(
        self, version_id: str, tenant_id: str, current: str, next_status: str
    ) -> dict[str, Any]:
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text(
                    f"SELECT {_FIELDS} FROM tool_versions "
                    "WHERE id = :id AND tenant_id = :tenant_id FOR UPDATE"
                ),
                {"id": version_id, "tenant_id": tenant_id},
            )
            version = row.mappings().first()
            if version is None:
                raise LookupError("Tool version not found")
            if version["status"] != current:
                raise ValueError("Tool version cannot make this status transition")
            if next_status == "published":
                self._verify_contract(version)
            update = (
                "UPDATE tool_versions SET status = :status, published_at = now() "
                if next_status == "published"
                else "UPDATE tool_versions SET status = :status "
            )
            changed = await connection.execute(
                text(update + f"WHERE id = :id RETURNING {_FIELDS}"),
                {"status": next_status, "id": version_id},
            )
            return dict(changed.mappings().one())

    async def replace_agent_tools(
        self,
        agent_id: str,
        agent_version_id: str,
        tenant_id: str,
        tool_version_ids: list[str],
    ) -> list[dict[str, Any]]:
        """仅草稿可替换；锁定 Agent 和 Tool 状态直到全部绑定完成。"""
        if not tool_version_ids or len(tool_version_ids) > len(builtin_adapters()):
            raise ValueError("Agent version requires 1–3 Tool versions")
        if len(set(tool_version_ids)) != len(tool_version_ids):
            raise ValueError("Duplicate Tool version")
        async with self.engine.begin() as connection:
            agent = await connection.execute(
                text(
                    "SELECT v.status, v.tool_policy FROM agent_versions v "
                    "JOIN agents a ON a.id = v.agent_id "
                    "WHERE v.id = :version_id AND v.agent_id = :agent_id "
                    "AND a.tenant_id = :tenant_id FOR UPDATE OF v"
                ),
                {
                    "version_id": agent_version_id,
                    "agent_id": agent_id,
                    "tenant_id": tenant_id,
                },
            )
            current = agent.mappings().first()
            if current is None:
                raise LookupError("Agent version not found")
            if current["status"] != "draft" or current["tool_policy"] != "configured":
                raise ValueError("Published Agent Tool bindings cannot be changed")
            tools = await connection.execute(
                text(
                    f"SELECT {_FIELDS} FROM tool_versions "
                    "WHERE id = ANY(:ids) AND tenant_id = :tenant_id FOR SHARE"
                ),
                {"ids": tool_version_ids, "tenant_id": tenant_id},
            )
            versions = [dict(row) for row in tools.mappings().all()]
            if len(versions) != len(tool_version_ids):
                raise LookupError("Tool version not found for tenant")
            if len({item["adapter_key"] for item in versions}) != len(versions):
                raise ValueError("Only one version per Tool adapter may be bound")
            for version in versions:
                if version["status"] != "published":
                    raise ValueError("Tool version must be published")
                self._verify_contract(version)
            await connection.execute(
                text("DELETE FROM agent_version_tools WHERE agent_version_id = :version_id"),
                {"version_id": agent_version_id},
            )
            for version in versions:
                await connection.execute(
                    text(
                        "INSERT INTO agent_version_tools "
                        "(agent_version_id, tool_version_id, adapter_key) "
                        "VALUES (:agent_version_id, :tool_version_id, :adapter_key)"
                    ),
                    {
                        "agent_version_id": agent_version_id,
                        "tool_version_id": version["id"],
                        "adapter_key": version["adapter_key"],
                    },
                )
            return sorted(versions, key=lambda item: str(item["adapter_key"]))

    async def load_for_run(
        self, agent_version_id: str | None, tenant_id: str | None
    ) -> list[dict[str, Any]] | None:
        """旧 Run 返回 None；配置 Run 即使 Tool 停用也加载固定合同。"""
        if agent_version_id is None:
            return None
        if tenant_id is None:
            raise RuntimeError("Configured Run has no tenant")
        async with self.engine.connect() as connection:
            version = await connection.execute(
                text(
                    "SELECT v.tool_policy FROM agent_versions v "
                    "JOIN agents a ON a.id = v.agent_id "
                    "WHERE v.id = :id AND a.tenant_id = :tenant_id"
                ),
                {"id": agent_version_id, "tenant_id": tenant_id},
            )
            policy = version.scalar_one_or_none()
            if policy is None:
                raise RuntimeError("Run Agent version is unavailable for its tenant")
            if policy == "legacy":
                return None
            if policy != "configured":
                raise RuntimeError("Run Agent Tool policy is unsupported")
            rows = await connection.execute(
                text(
                    f"SELECT t.{_FIELDS.replace(', ', ', t.')} FROM agent_version_tools b "
                    "JOIN tool_versions t ON t.id = b.tool_version_id "
                    "WHERE b.agent_version_id = :id AND t.tenant_id = :tenant_id "
                    "ORDER BY t.adapter_key"
                ),
                {"id": agent_version_id, "tenant_id": tenant_id},
            )
            configured = [dict(row) for row in rows.mappings().all()]
        if not configured:
            raise RuntimeError("Run Agent version has no Tool bindings")
        for item in configured:
            self._verify_contract(item)
        return configured

    async def ensure_default_versions(
        self, connection: AsyncConnection, tenant_id: str
    ) -> list[dict[str, Any]]:
        """每租户插入一次 revision 0；草稿绑定每种适配器的最新可用版本。"""
        defaults: list[dict[str, Any]] = []
        for adapter in builtin_adapters():
            await connection.execute(
                text(
                    "INSERT INTO tool_versions "
                    "(id, tenant_id, adapter_key, revision, description, "
                    "arguments_schema, timeout_seconds) "
                    "VALUES (:id, :tenant_id, :adapter_key, 0, :description, "
                    "CAST(:arguments_schema AS jsonb), :timeout_seconds) "
                    "ON CONFLICT (tenant_id, adapter_key, revision) DO NOTHING"
                ),
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "adapter_key": adapter.key,
                    "description": adapter.description,
                    "arguments_schema": json.dumps(adapter.arguments_schema, sort_keys=True),
                    "timeout_seconds": adapter.default_timeout_seconds,
                },
            )
            row = await connection.execute(
                text(
                    f"SELECT {_FIELDS} FROM tool_versions "
                    "WHERE tenant_id = :tenant_id AND adapter_key = :adapter_key "
                    "AND revision = 0 FOR UPDATE"
                ),
                {"tenant_id": tenant_id, "adapter_key": adapter.key},
            )
            version = dict(row.mappings().one())
            if version["status"] == "draft":
                self._verify_contract(version)
                changed = await connection.execute(
                    text(
                        f"UPDATE tool_versions SET status = 'published', published_at = now() "
                        f"WHERE id = :id RETURNING {_FIELDS}"
                    ),
                    {"id": version["id"]},
                )
                version = dict(changed.mappings().one())
            # A new Agent draft uses the newest published revision. A disabled
            # revision 0 is never re-enabled or validated as an active contract.
            selected = await connection.execute(
                text(
                    f"SELECT {_FIELDS} FROM tool_versions "
                    "WHERE tenant_id = :tenant_id AND adapter_key = :adapter_key "
                    "AND status = 'published' ORDER BY revision DESC LIMIT 1 FOR SHARE"
                ),
                {"tenant_id": tenant_id, "adapter_key": adapter.key},
            )
            latest = selected.mappings().first()
            if latest is not None:
                self._verify_contract(latest)
                defaults.append(dict(latest))
        if not defaults:
            raise ValueError("Tenant has no available read-only Tool versions")
        return defaults

    @staticmethod
    def _validate_timeout(timeout_seconds: float, adapter: ToolAdapter) -> None:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (float, int))
            or not math.isfinite(timeout_seconds)
            or not 0.1 <= timeout_seconds <= adapter.max_timeout_seconds
        ):
            raise ValueError("Tool timeout is outside the adapter limit")

    @classmethod
    def _verify_contract(cls, version: Any) -> None:
        adapter = get_adapter(str(version["adapter_key"]))
        if adapter is None:
            raise ValueError("Stored Tool adapter is unsupported")
        if version["description"] != adapter.description:
            raise ValueError("Stored Tool description differs from adapter")
        if version["arguments_schema"] != adapter.arguments_schema:
            raise ValueError("Stored Tool arguments schema differs from adapter")
        cls._validate_timeout(float(version["timeout_seconds"]), adapter)
