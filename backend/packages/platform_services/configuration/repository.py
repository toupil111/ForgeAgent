"""PostgreSQL Agent 配置仓库；已发布版本只供新 Run 绑定。"""

import re
from typing import Any, cast
from uuid import uuid4

from harness_core.application.model_binding import ModelBinding, ModelProvider
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from platform_services.configuration.governance_repository import (
    PostgresGovernanceConfigStore,
)
from platform_services.configuration.tool_repository import PostgresToolConfigStore

_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\Z")
_MODEL_PAIRS = {
    ("demo", "manufacturing-demo"),
    ("deepseek", "deepseek-flash"),
    ("deepseek", "deepseek-v4-pro"),
}
_AGENT_FIELDS = "id, tenant_id, slug, name, created_at"
_PROMPT_FIELDS = "id, agent_id, revision, kind, content, created_at"
_VERSION_FIELDS = (
    "id, agent_id, revision, model_provider, model_name, "
    "prompt_version_id, tool_policy, governance_policy, status, published_at, created_at"
)


class ConfigurationUnavailableError(ValueError):
    """配置不存在、未发布、租户不匹配，或所选模型与版本不符。"""


def _prompt_label(kind: str, prompt_id: str) -> str:
    if kind == "demo_rules":
        return "demo-rules-v1"
    if kind == "system":
        return f"prompt-{prompt_id}"
    raise RuntimeError("Stored Prompt kind is unsupported")


class PostgresAgentConfigStore:
    """配置访问层；版本正文存库后不可更改，状态只单向流转。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create_agent(self, tenant_id: str, slug: str, name: str) -> dict[str, Any]:
        slug = slug.strip().lower()
        name = name.strip()
        if _SLUG.fullmatch(slug) is None or not 1 <= len(name) <= 100:
            raise ValueError("Invalid Agent slug or name")
        if not tenant_id:
            raise ValueError("Tenant ID is required")
        try:
            async with self.engine.begin() as connection:
                row = await connection.execute(
                    text(
                        f"INSERT INTO agents (id, tenant_id, slug, name) "
                        f"VALUES (:id, :tenant_id, :slug, :name) RETURNING {_AGENT_FIELDS}"
                    ),
                    {"id": str(uuid4()), "tenant_id": tenant_id, "slug": slug, "name": name},
                )
                return dict(row.mappings().one())
        except IntegrityError as exc:
            raise ValueError("Agent slug already exists or tenant is unavailable") from exc

    async def list_agents(self, tenant_id: str) -> list[dict[str, Any]]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text(
                    f"SELECT {_AGENT_FIELDS} FROM agents WHERE tenant_id = :tenant_id "
                    "ORDER BY created_at DESC, id DESC"
                ),
                {"tenant_id": tenant_id},
            )
            return [dict(row) for row in rows.mappings().all()]

    async def get_agent(self, agent_id: str, tenant_id: str) -> dict[str, Any] | None:
        async with self.engine.connect() as connection:
            row = await connection.execute(
                text(
                    f"SELECT {_AGENT_FIELDS} FROM agents WHERE id = :id AND tenant_id = :tenant_id"
                ),
                {"id": agent_id, "tenant_id": tenant_id},
            )
            agent = row.mappings().first()
            if agent is None:
                return None
            prompts = await connection.execute(
                text(
                    f"SELECT {_PROMPT_FIELDS} FROM prompt_versions "
                    "WHERE agent_id = :id ORDER BY revision DESC"
                ),
                {"id": agent_id},
            )
            versions = await connection.execute(
                text(
                    f"SELECT {_VERSION_FIELDS} FROM agent_versions "
                    "WHERE agent_id = :id ORDER BY revision DESC"
                ),
                {"id": agent_id},
            )
            version_rows = [dict(item) for item in versions.mappings().all()]
            bindings = await connection.execute(
                text(
                    "SELECT b.agent_version_id, t.id, t.adapter_key, t.revision, "
                    "t.timeout_seconds, t.status "
                    "FROM agent_version_tools b "
                    "JOIN tool_versions t ON t.id = b.tool_version_id "
                    "JOIN agent_versions v ON v.id = b.agent_version_id "
                    "WHERE v.agent_id = :id ORDER BY t.adapter_key"
                ),
                {"id": agent_id},
            )
            by_version: dict[str, list[dict[str, Any]]] = {}
            for binding in bindings.mappings().all():
                item = dict(binding)
                by_version.setdefault(str(item.pop("agent_version_id")), []).append(item)
            for version in version_rows:
                version["tools"] = by_version.get(str(version["id"]), [])
            governance_rows = await connection.execute(
                text(
                    "SELECT g.agent_version_id, w.id AS workflow_version_id, "
                    "w.adapter_key, w.revision AS workflow_revision, "
                    "p.id AS policy_version_id, p.policy_key, p.revision AS policy_revision "
                    "FROM agent_version_governance g "
                    "JOIN workflow_versions w ON w.id = g.workflow_version_id "
                    "JOIN policy_versions p ON p.id = g.policy_version_id "
                    "JOIN agent_versions v ON v.id = g.agent_version_id "
                    "WHERE v.agent_id = :id"
                ),
                {"id": agent_id},
            )
            governance_by_version = {
                str(item["agent_version_id"]): {
                    key: value for key, value in dict(item).items() if key != "agent_version_id"
                }
                for item in governance_rows.mappings().all()
            }
            for version in version_rows:
                version["governance"] = governance_by_version.get(str(version["id"]))
            return {
                **dict(agent),
                "prompts": [dict(item) for item in prompts.mappings().all()],
                "versions": version_rows,
            }

    async def create_prompt(
        self, agent_id: str, tenant_id: str, kind: str, content: str
    ) -> dict[str, Any]:
        if kind == "demo_rules":
            if content != "":
                raise ValueError("Demo rules Prompt must have empty content")
        elif kind == "system":
            if not isinstance(content, str) or not 1 <= len(content) <= 6000 or not content.strip():
                raise ValueError("System Prompt must have 1–6000 nonblank characters")
        else:
            raise ValueError("Unknown Prompt kind")
        async with self.engine.begin() as connection:
            await self._lock_agent(connection, agent_id, tenant_id)
            row = await connection.execute(
                text(
                    f"INSERT INTO prompt_versions (id, agent_id, revision, kind, content) "
                    "SELECT :id, :agent_id, COALESCE(MAX(revision), 0) + 1, :kind, :content "
                    "FROM prompt_versions WHERE agent_id = :agent_id "
                    f"RETURNING {_PROMPT_FIELDS}"
                ),
                {
                    "id": str(uuid4()),
                    "agent_id": agent_id,
                    "kind": kind,
                    "content": content,
                },
            )
            return dict(row.mappings().one())

    async def create_version(
        self,
        agent_id: str,
        tenant_id: str,
        model_provider: str,
        model_name: str,
        prompt_version_id: str,
    ) -> dict[str, Any]:
        if (model_provider, model_name) not in _MODEL_PAIRS:
            raise ValueError("Unknown model for Agent version")
        async with self.engine.begin() as connection:
            await self._lock_agent(connection, agent_id, tenant_id)
            tool_store = PostgresToolConfigStore(self.engine)
            default_tools = await tool_store.ensure_default_versions(connection, tenant_id)
            governance_store = PostgresGovernanceConfigStore(self.engine)
            default_workflow, default_policy = await governance_store.ensure_default_versions(
                connection, tenant_id
            )
            prompt = await connection.execute(
                text("SELECT kind FROM prompt_versions WHERE id = :id AND agent_id = :agent_id"),
                {"id": prompt_version_id, "agent_id": agent_id},
            )
            kind = prompt.scalar_one_or_none()
            if kind is None:
                raise LookupError("Prompt version not found for Agent")
            if (model_provider == "demo") != (kind == "demo_rules"):
                raise ValueError("Prompt kind does not match selected model")
            row = await connection.execute(
                text(
                    "INSERT INTO agent_versions "
                    "(id, agent_id, revision, model_provider, model_name, "
                    "prompt_version_id, tool_policy, governance_policy) "
                    "SELECT :id, :agent_id, COALESCE(MAX(revision), 0) + 1, "
                    ":model_provider, :model_name, :prompt_version_id, 'configured', 'configured' "
                    "FROM agent_versions WHERE agent_id = :agent_id "
                    f"RETURNING {_VERSION_FIELDS}"
                ),
                {
                    "id": str(uuid4()),
                    "agent_id": agent_id,
                    "model_provider": model_provider,
                    "model_name": model_name,
                    "prompt_version_id": prompt_version_id,
                },
            )
            version = dict(row.mappings().one())
            for tool in default_tools:
                await connection.execute(
                    text(
                        "INSERT INTO agent_version_tools "
                        "(agent_version_id, tool_version_id, adapter_key) "
                        "VALUES (:agent_version_id, :tool_version_id, :adapter_key)"
                    ),
                    {
                        "agent_version_id": version["id"],
                        "tool_version_id": tool["id"],
                        "adapter_key": tool["adapter_key"],
                    },
                )
            await connection.execute(
                text(
                    "INSERT INTO agent_version_governance "
                    "(agent_version_id, workflow_version_id, policy_version_id) "
                    "VALUES (:agent_version_id, :workflow_version_id, :policy_version_id)"
                ),
                {
                    "agent_version_id": version["id"],
                    "workflow_version_id": default_workflow["id"],
                    "policy_version_id": default_policy["id"],
                },
            )
            return version

    async def publish_version(
        self, agent_id: str, version_id: str, tenant_id: str, actor: str | None = None
    ) -> dict[str, Any]:
        return await self._transition_version(
            agent_id, version_id, tenant_id, "draft", "published", actor
        )

    async def disable_version(
        self, agent_id: str, version_id: str, tenant_id: str, actor: str | None = None
    ) -> dict[str, Any]:
        return await self._transition_version(
            agent_id, version_id, tenant_id, "published", "disabled", actor
        )

    async def _transition_version(
        self,
        agent_id: str,
        version_id: str,
        tenant_id: str,
        current: str,
        next_status: str,
        actor: str | None,
    ) -> dict[str, Any]:
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text(
                    "SELECT v.status, v.tool_policy FROM agent_versions v "
                    "JOIN agents a ON a.id = v.agent_id "
                    "WHERE v.id = :version_id AND v.agent_id = :agent_id "
                    "AND a.tenant_id = :tenant_id FOR UPDATE OF v"
                ),
                {"version_id": version_id, "agent_id": agent_id, "tenant_id": tenant_id},
            )
            version = row.mappings().first()
            if version is None:
                raise LookupError("Agent version not found")
            if version["status"] != current:
                raise ValueError("Agent version cannot make this status transition")
            if next_status == "published" and version["tool_policy"] == "configured":
                await self._verify_bound_tools(connection, version_id, tenant_id)
            if next_status == "published":
                await PostgresGovernanceConfigStore(self.engine).verify_for_new(
                    connection, version_id, tenant_id
                )
            update = (
                "UPDATE agent_versions SET status = :status, published_at = now() "
                if next_status == "published"
                else "UPDATE agent_versions SET status = :status "
            )
            changed = await connection.execute(
                text(update + f"WHERE id = :id RETURNING {_VERSION_FIELDS}"),
                {"status": next_status, "id": version_id},
            )
            result = dict(changed.mappings().one())
            if actor is not None:
                await PostgresGovernanceConfigStore._audit(
                    connection,
                    tenant_id,
                    actor,
                    next_status,
                    "agent_version",
                    version_id,
                    {"revision": result["revision"]},
                )
            return result

    async def resolve_for_new(
        self, version_id: str, tenant_id: str, requested: ModelBinding
    ) -> ModelBinding:
        """独立 Run 的预检；Run INSERT 触发器会在其事务中再次校验。"""
        async with self.engine.begin() as connection:
            return await self.resolve_published(connection, version_id, tenant_id, requested)

    async def resolve_published(
        self,
        connection: AsyncConnection,
        version_id: str,
        tenant_id: str,
        requested: ModelBinding,
    ) -> ModelBinding:
        """会话创建事务在幂等查询之后调用，锁住发布状态直到插入 Run。"""
        row = await connection.execute(
            text(
                "SELECT v.model_provider, v.model_name, v.status, v.tool_policy, "
                "p.kind, p.id AS prompt_id "
                "FROM agent_versions v "
                "JOIN agents a ON a.id = v.agent_id "
                "JOIN prompt_versions p ON p.id = v.prompt_version_id "
                "WHERE v.id = :version_id AND a.tenant_id = :tenant_id FOR SHARE OF v"
            ),
            {"version_id": version_id, "tenant_id": tenant_id},
        )
        version = row.mappings().first()
        if version is None or version["status"] != "published":
            raise ConfigurationUnavailableError("Agent version is unavailable")
        if (version["model_provider"], version["model_name"]) != (
            requested.provider,
            requested.name,
        ):
            raise ConfigurationUnavailableError("Agent version does not match selected model")
        if version["tool_policy"] == "configured":
            await self._verify_bound_tools(connection, version_id, tenant_id)
        await PostgresGovernanceConfigStore(self.engine).verify_for_new(
            connection, version_id, tenant_id
        )
        return ModelBinding(
            cast(ModelProvider, version["model_provider"]),
            str(version["model_name"]),
            _prompt_label(str(version["kind"]), str(version["prompt_id"])),
            agent_version_id=version_id,
        )

    async def load_for_run(
        self, version_id: str | None, tenant_id: str | None, binding: ModelBinding
    ) -> str | None:
        """读取固定正文，即使版本已禁用；缺失或漂移时安全失败。"""
        if version_id is None:
            return None
        if tenant_id is None or binding.agent_version_id != version_id:
            raise RuntimeError("Configured Run has an invalid Agent version reference")
        async with self.engine.connect() as connection:
            row = await connection.execute(
                text(
                    "SELECT v.model_provider, v.model_name, p.id AS prompt_id, "
                    "p.kind, p.content "
                    "FROM agent_versions v "
                    "JOIN agents a ON a.id = v.agent_id "
                    "JOIN prompt_versions p ON p.id = v.prompt_version_id "
                    "WHERE v.id = :version_id AND a.tenant_id = :tenant_id"
                ),
                {"version_id": version_id, "tenant_id": tenant_id},
            )
            version = row.mappings().first()
        if version is None or (
            version["model_provider"],
            version["model_name"],
            _prompt_label(str(version["kind"]), str(version["prompt_id"])),
        ) != (binding.provider, binding.name, binding.prompt_version):
            raise RuntimeError("Stored Run Agent version does not match its model binding")
        return str(version["content"]) if version["kind"] == "system" else None

    async def _lock_agent(self, connection: AsyncConnection, agent_id: str, tenant_id: str) -> None:
        row = await connection.execute(
            text("SELECT 1 FROM agents WHERE id = :id AND tenant_id = :tenant_id FOR UPDATE"),
            {"id": agent_id, "tenant_id": tenant_id},
        )
        if row.scalar_one_or_none() is None:
            raise LookupError("Agent not found")

    @staticmethod
    async def _verify_bound_tools(
        connection: AsyncConnection, version_id: str, tenant_id: str
    ) -> None:
        rows = await connection.execute(
            text(
                "SELECT t.id, t.tenant_id, t.adapter_key, t.description, "
                "t.arguments_schema, t.timeout_seconds, t.status "
                "FROM agent_version_tools b "
                "JOIN tool_versions t ON t.id = b.tool_version_id "
                "WHERE b.agent_version_id = :id FOR SHARE OF t"
            ),
            {"id": version_id},
        )
        bindings = rows.mappings().all()
        if not bindings:
            raise ConfigurationUnavailableError("Agent version has no Tool bindings")
        for item in bindings:
            if item["status"] != "published" or item["tenant_id"] != tenant_id:
                raise ConfigurationUnavailableError("Agent Tool versions are unavailable")
            try:
                PostgresToolConfigStore._verify_contract(item)
            except ValueError as exc:
                raise ConfigurationUnavailableError("Agent Tool contract is unavailable") from exc
