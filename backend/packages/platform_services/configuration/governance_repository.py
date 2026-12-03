"""Workflow/Policy 版本、Agent 治理绑定与最小配置审计。"""

import json
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from platform_services.configuration.governance_catalog import (
    PolicyContract,
    WorkflowContract,
    decision_roles,
    get_policy,
    get_workflow,
    verify_policy_contract,
    verify_workflow_contract,
)

GovernanceKind = Literal["workflow", "policy"]
_WORKFLOW_FIELDS = (
    "id, tenant_id, adapter_key, revision, name, definition, status, published_at, created_at"
)
_POLICY_FIELDS = (
    "id, tenant_id, policy_key, revision, name, definition AS rules, "
    "status, published_at, created_at"
)


class PostgresGovernanceConfigStore:
    """只把服务端白名单合同保存成不可变租户版本。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def list_workflows(self, tenant_id: str) -> list[dict[str, Any]]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text(
                    f"SELECT {_WORKFLOW_FIELDS} FROM workflow_versions "
                    "WHERE tenant_id = :tenant_id ORDER BY adapter_key, revision DESC"
                ),
                {"tenant_id": tenant_id},
            )
            return [dict(item) for item in rows.mappings().all()]

    async def list_policies(self, tenant_id: str) -> list[dict[str, Any]]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text(
                    f"SELECT {_POLICY_FIELDS} FROM policy_versions "
                    "WHERE tenant_id = :tenant_id ORDER BY policy_key, revision DESC"
                ),
                {"tenant_id": tenant_id},
            )
            return [dict(item) for item in rows.mappings().all()]

    async def create_workflow(self, tenant_id: str, adapter_key: str) -> dict[str, Any]:
        contract = get_workflow(adapter_key)
        if contract is None:
            raise ValueError("Unknown compiled Workflow")
        return await self._create_version("workflow", tenant_id, contract)

    async def create_policy(self, tenant_id: str, policy_key: str) -> dict[str, Any]:
        contract = get_policy(policy_key)
        if contract is None:
            raise ValueError("Unknown compiled Policy")
        return await self._create_version("policy", tenant_id, contract)

    async def _create_version(
        self,
        kind: GovernanceKind,
        tenant_id: str,
        contract: WorkflowContract | PolicyContract,
    ) -> dict[str, Any]:
        if not tenant_id:
            raise ValueError("Tenant ID is required")
        table, key_column, fields = self._metadata(kind)
        async with self.engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"{kind}-version:{tenant_id}:{contract.key}"},
            )
            row = await connection.execute(
                text(
                    f"INSERT INTO {table} "
                    f"(id, tenant_id, {key_column}, revision, name, definition) "
                    f"SELECT :id, :tenant_id, :contract_key, COALESCE(MAX(revision), 0) + 1, "
                    f":name, CAST(:definition AS jsonb) FROM {table} "
                    f"WHERE tenant_id = :tenant_id AND {key_column} = :contract_key "
                    f"RETURNING {fields}"
                ),
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "contract_key": contract.key,
                    "name": contract.name,
                    "definition": json.dumps(
                        contract.definition
                        if isinstance(contract, WorkflowContract)
                        else contract.rules,
                        sort_keys=True,
                    ),
                },
            )
            return dict(row.mappings().one())

    async def publish_workflow(self, version_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
        return await self._transition("workflow", version_id, tenant_id, actor, "published")

    async def disable_workflow(self, version_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
        return await self._transition("workflow", version_id, tenant_id, actor, "disabled")

    async def publish_policy(self, version_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
        return await self._transition("policy", version_id, tenant_id, actor, "published")

    async def disable_policy(self, version_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
        return await self._transition("policy", version_id, tenant_id, actor, "disabled")

    async def _transition(
        self,
        kind: GovernanceKind,
        version_id: str,
        tenant_id: str,
        actor: str,
        next_status: Literal["published", "disabled"],
    ) -> dict[str, Any]:
        table, key_column, fields = self._metadata(kind)
        expected = "draft" if next_status == "published" else "published"
        async with self.engine.begin() as connection:
            row = await connection.execute(
                text(
                    f"SELECT {key_column}, definition, status FROM {table} "
                    "WHERE id = :id AND tenant_id = :tenant_id FOR UPDATE"
                ),
                {"id": version_id, "tenant_id": tenant_id},
            )
            current = row.mappings().first()
            if current is None:
                raise LookupError(f"{kind.title()} version not found")
            if current["status"] != expected:
                raise ValueError(f"{kind.title()} version cannot make this transition")
            if kind == "workflow":
                verify_workflow_contract(str(current[key_column]), current["definition"])
            else:
                verify_policy_contract(str(current[key_column]), current["definition"])
            assignment = (
                "status = 'published', published_at = now()"
                if next_status == "published"
                else "status = 'disabled'"
            )
            changed = await connection.execute(
                text(f"UPDATE {table} SET {assignment} WHERE id = :id RETURNING {fields}"),
                {"id": version_id},
            )
            result = dict(changed.mappings().one())
            await self._audit(
                connection,
                tenant_id,
                actor,
                next_status,
                f"{kind}_version",
                version_id,
                {"revision": result["revision"], "contract_key": current[key_column]},
            )
            return result

    async def ensure_default_versions(
        self, connection: AsyncConnection, tenant_id: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """首次创建 Agent 草稿时建立 revision 0，并选择最新已发布合同。"""
        workflow = await self._ensure_default(
            connection, "workflow", tenant_id, get_workflow("manufacturing_approval_v1")
        )
        policy = await self._ensure_default(
            connection, "policy", tenant_id, get_policy("manufacturing_standard_v1")
        )
        assert workflow is not None and policy is not None
        return workflow, policy

    async def _ensure_default(
        self,
        connection: AsyncConnection,
        kind: GovernanceKind,
        tenant_id: str,
        contract: WorkflowContract | PolicyContract | None,
    ) -> dict[str, Any]:
        if contract is None:  # 编程错误，避免产生无治理 Agent。
            raise RuntimeError("Compiled governance default is unavailable")
        table, key_column, fields = self._metadata(kind)
        definition = (
            contract.definition if isinstance(contract, WorkflowContract) else contract.rules
        )
        await connection.execute(
            text(
                f"INSERT INTO {table} "
                f"(id, tenant_id, {key_column}, revision, name, definition) "
                "VALUES (:id, :tenant_id, :key, 0, :name, CAST(:definition AS jsonb)) "
                f"ON CONFLICT (tenant_id, {key_column}, revision) DO NOTHING"
            ),
            {
                "id": str(uuid4()),
                "tenant_id": tenant_id,
                "key": contract.key,
                "name": contract.name,
                "definition": json.dumps(definition, sort_keys=True),
            },
        )
        default_row = await connection.execute(
            text(
                f"SELECT {fields} FROM {table} WHERE tenant_id = :tenant_id "
                f"AND {key_column} = :key AND revision = 0 FOR UPDATE"
            ),
            {"tenant_id": tenant_id, "key": contract.key},
        )
        saved = dict(default_row.mappings().one())
        self._verify(kind, saved)
        if saved["status"] == "draft":
            changed = await connection.execute(
                text(
                    f"UPDATE {table} SET status = 'published', published_at = now() "
                    f"WHERE id = :id RETURNING {fields}"
                ),
                {"id": saved["id"]},
            )
            saved = dict(changed.mappings().one())
        latest = await connection.execute(
            text(
                f"SELECT {fields} FROM {table} WHERE tenant_id = :tenant_id "
                f"AND {key_column} = :key AND status = 'published' "
                "ORDER BY revision DESC LIMIT 1 FOR SHARE"
            ),
            {"tenant_id": tenant_id, "key": contract.key},
        )
        selected = latest.mappings().first()
        if selected is None:
            raise ValueError(f"Tenant has no available {kind} version")
        result = dict(selected)
        self._verify(kind, result)
        return result

    async def replace_agent_governance(
        self,
        agent_id: str,
        agent_version_id: str,
        tenant_id: str,
        workflow_version_id: str,
        policy_version_id: str,
        actor: str,
    ) -> dict[str, Any]:
        """绑定行本身不可更新；草稿阶段通过删除后重建完成显式替换。"""
        async with self.engine.begin() as connection:
            parent = await connection.execute(
                text(
                    "SELECT v.status, v.governance_policy FROM agent_versions v "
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
            current = parent.mappings().first()
            if current is None:
                raise LookupError("Agent version not found")
            if current["status"] != "draft" or current["governance_policy"] != "configured":
                raise ValueError("Published Agent governance cannot be changed")
            workflow, policy = await self._load_available_pair(
                connection, tenant_id, workflow_version_id, policy_version_id
            )
            await connection.execute(
                text(
                    "DELETE FROM agent_version_governance "
                    "WHERE agent_version_id = :agent_version_id"
                ),
                {"agent_version_id": agent_version_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO agent_version_governance "
                    "(agent_version_id, workflow_version_id, policy_version_id) "
                    "VALUES (:agent_version_id, :workflow_version_id, :policy_version_id)"
                ),
                {
                    "agent_version_id": agent_version_id,
                    "workflow_version_id": workflow_version_id,
                    "policy_version_id": policy_version_id,
                },
            )
            await self._audit(
                connection,
                tenant_id,
                actor,
                "governance_bound",
                "agent_version",
                agent_version_id,
                {
                    "workflow_version_id": workflow_version_id,
                    "policy_version_id": policy_version_id,
                },
            )
            return {"workflow": workflow, "policy": policy}

    async def verify_for_new(
        self, connection: AsyncConnection, agent_version_id: str, tenant_id: str
    ) -> None:
        policy = await connection.execute(
            text("SELECT governance_policy FROM agent_versions WHERE id = :id"),
            {"id": agent_version_id},
        )
        mode = policy.scalar_one_or_none()
        if mode == "legacy":
            return
        if mode != "configured":
            raise ValueError("Agent governance policy is unavailable")
        row = await connection.execute(
            text(
                "SELECT w.adapter_key, w.definition AS workflow_definition, "
                "p.policy_key, p.definition AS policy_rules, w.status AS workflow_status, "
                "p.status AS policy_status FROM agent_version_governance g "
                "JOIN workflow_versions w ON w.id = g.workflow_version_id "
                "JOIN policy_versions p ON p.id = g.policy_version_id "
                "WHERE g.agent_version_id = :id AND w.tenant_id = :tenant_id "
                "AND p.tenant_id = :tenant_id FOR SHARE OF w, p"
            ),
            {"id": agent_version_id, "tenant_id": tenant_id},
        )
        saved = row.mappings().first()
        if (
            saved is None
            or saved["workflow_status"] != "published"
            or saved["policy_status"] != "published"
        ):
            raise ValueError("Agent governance versions are unavailable")
        verify_workflow_contract(str(saved["adapter_key"]), saved["workflow_definition"])
        verify_policy_contract(str(saved["policy_key"]), saved["policy_rules"])

    async def load_for_run(
        self, agent_version_id: str | None, tenant_id: str | None
    ) -> dict[str, Any] | None:
        """旧版本返回 None；固定版本停用后仍可恢复，但合同漂移会安全失败。"""
        if agent_version_id is None:
            return None
        if tenant_id is None:
            raise RuntimeError("Configured Run has no tenant")
        async with self.engine.connect() as connection:
            mode_row = await connection.execute(
                text(
                    "SELECT v.governance_policy FROM agent_versions v "
                    "JOIN agents a ON a.id = v.agent_id "
                    "WHERE v.id = :id AND a.tenant_id = :tenant_id"
                ),
                {"id": agent_version_id, "tenant_id": tenant_id},
            )
            mode = mode_row.scalar_one_or_none()
            if mode is None:
                raise RuntimeError("Run Agent governance is unavailable for its tenant")
            if mode == "legacy":
                return None
            if mode != "configured":
                raise RuntimeError("Run Agent governance mode is unsupported")
            row = await connection.execute(
                text(
                    "SELECT w.id AS workflow_version_id, w.adapter_key, "
                    "w.definition AS workflow_definition, p.id AS policy_version_id, "
                    "p.policy_key, p.definition AS policy_rules "
                    "FROM agent_version_governance g "
                    "JOIN workflow_versions w ON w.id = g.workflow_version_id "
                    "JOIN policy_versions p ON p.id = g.policy_version_id "
                    "WHERE g.agent_version_id = :id AND w.tenant_id = :tenant_id "
                    "AND p.tenant_id = :tenant_id"
                ),
                {"id": agent_version_id, "tenant_id": tenant_id},
            )
            saved = row.mappings().first()
        if saved is None:
            raise RuntimeError("Run Agent governance binding is unavailable")
        result = dict(saved)
        try:
            verify_workflow_contract(result["adapter_key"], result["workflow_definition"])
            verify_policy_contract(result["policy_key"], result["policy_rules"])
        except ValueError as exc:
            raise RuntimeError("Stored Run governance contract is unsupported") from exc
        result["decision_roles"] = list(
            decision_roles(result["policy_key"], result["policy_rules"])
        )
        return result

    async def list_audit(self, tenant_id: str, limit: int = 100) -> list[dict[str, Any]]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT id, actor, action, entity_type, entity_id, details, created_at "
                    "FROM configuration_audit_events WHERE tenant_id = :tenant_id "
                    "ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                {"tenant_id": tenant_id, "limit": min(max(limit, 1), 100)},
            )
            return [dict(item) for item in rows.mappings().all()]

    async def _load_available_pair(
        self,
        connection: AsyncConnection,
        tenant_id: str,
        workflow_version_id: str,
        policy_version_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        workflow_row = await connection.execute(
            text(
                f"SELECT {_WORKFLOW_FIELDS} FROM workflow_versions "
                "WHERE id = :id AND tenant_id = :tenant_id FOR SHARE"
            ),
            {"id": workflow_version_id, "tenant_id": tenant_id},
        )
        policy_row = await connection.execute(
            text(
                f"SELECT {_POLICY_FIELDS} FROM policy_versions "
                "WHERE id = :id AND tenant_id = :tenant_id FOR SHARE"
            ),
            {"id": policy_version_id, "tenant_id": tenant_id},
        )
        workflow = workflow_row.mappings().first()
        policy = policy_row.mappings().first()
        if workflow is None or policy is None:
            raise LookupError("Governance version not found for tenant")
        workflow_dict, policy_dict = dict(workflow), dict(policy)
        if workflow_dict["status"] != "published" or policy_dict["status"] != "published":
            raise ValueError("Governance versions must be published")
        self._verify("workflow", workflow_dict)
        self._verify("policy", policy_dict)
        return workflow_dict, policy_dict

    @staticmethod
    def _verify(kind: GovernanceKind, item: dict[str, Any]) -> None:
        if kind == "workflow":
            verify_workflow_contract(str(item["adapter_key"]), item["definition"])
        else:
            verify_policy_contract(str(item["policy_key"]), item["rules"])

    @staticmethod
    def _metadata(kind: GovernanceKind) -> tuple[str, str, str]:
        if kind == "workflow":
            return "workflow_versions", "adapter_key", _WORKFLOW_FIELDS
        return "policy_versions", "policy_key", _POLICY_FIELDS

    @staticmethod
    async def _audit(
        connection: AsyncConnection,
        tenant_id: str,
        actor: str,
        action: str,
        entity_type: str,
        entity_id: str,
        details: dict[str, Any],
    ) -> None:
        if not actor:
            raise ValueError("Audit actor is required")
        await connection.execute(
            text(
                "INSERT INTO configuration_audit_events "
                "(tenant_id, actor, action, entity_type, entity_id, details) "
                "VALUES (:tenant_id, :actor, :action, :entity_type, :entity_id, "
                "CAST(:details AS jsonb))"
            ),
            {
                "tenant_id": tenant_id,
                "actor": actor,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "details": json.dumps(details, sort_keys=True),
            },
        )
