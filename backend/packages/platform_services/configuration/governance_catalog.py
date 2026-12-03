"""服务端编译的 Workflow 与 Policy 合同目录。

配置只能引用这里的白名单；数据库 JSON 是审计快照，不是动态执行代码。
"""

from dataclasses import dataclass
from typing import Any, Literal

WorkflowKey = Literal["manufacturing_approval_v1"]
PolicyKey = Literal["manufacturing_standard_v1", "manufacturing_admin_only_v1"]


@dataclass(frozen=True)
class WorkflowContract:
    key: WorkflowKey
    name: str
    description: str
    definition: dict[str, Any]


@dataclass(frozen=True)
class PolicyContract:
    key: PolicyKey
    name: str
    description: str
    rules: dict[str, Any]


_WORKFLOWS: tuple[WorkflowContract, ...] = (
    WorkflowContract(
        key="manufacturing_approval_v1",
        name="制造分析人工审批",
        description="有数据的制造分析在交付前进入 LangGraph 人工审批。",
        definition={
            "implementation": "approval_graph_v1",
            "nodes": ["prepare", "approval", "approved", "rejected"],
            "checkpoint": "postgres",
            "interrupt": "approval",
        },
    ),
)

_POLICIES: tuple[PolicyContract, ...] = (
    PolicyContract(
        key="manufacturing_standard_v1",
        name="标准制造审批",
        description="有数据的制造分析必须审批，审批员或管理员可以作出决定。",
        rules={
            "approval_required": {
                "tool": "manufacturing_daily_analysis",
                "result_field": "found",
                "equals": True,
            },
            "decision_roles": ["approver", "admin"],
        },
    ),
    PolicyContract(
        key="manufacturing_admin_only_v1",
        name="严格制造审批",
        description="有数据的制造分析必须审批，只有管理员可以作出决定。",
        rules={
            "approval_required": {
                "tool": "manufacturing_daily_analysis",
                "result_field": "found",
                "equals": True,
            },
            "decision_roles": ["admin"],
        },
    ),
)


def builtin_workflows() -> tuple[WorkflowContract, ...]:
    return _WORKFLOWS


def builtin_policies() -> tuple[PolicyContract, ...]:
    return _POLICIES


def get_workflow(key: str) -> WorkflowContract | None:
    return next((item for item in _WORKFLOWS if item.key == key), None)


def get_policy(key: str) -> PolicyContract | None:
    return next((item for item in _POLICIES if item.key == key), None)


def verify_workflow_contract(adapter_key: str, definition: object) -> None:
    contract = get_workflow(adapter_key)
    if contract is None or definition != contract.definition:
        raise ValueError("Stored Workflow contract differs from compiled implementation")


def verify_policy_contract(policy_key: str, rules: object) -> None:
    contract = get_policy(policy_key)
    if contract is None or rules != contract.rules:
        raise ValueError("Stored Policy contract differs from compiled implementation")


def decision_roles(policy_key: str, rules: object) -> tuple[str, ...]:
    verify_policy_contract(policy_key, rules)
    assert isinstance(rules, dict)
    roles = rules.get("decision_roles")
    if not isinstance(roles, list) or not all(isinstance(item, str) for item in roles):
        raise ValueError("Stored Policy decision roles are invalid")
    return tuple(roles)
