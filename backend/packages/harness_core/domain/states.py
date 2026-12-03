"""Run 和 Step 的状态词汇；M3 审批状态也使用显式终态。"""

from enum import StrEnum


class RunStatus(StrEnum):
    """Run 的生命周期状态；实际允许的迁移由存储层条件更新控制。"""

    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(StrEnum):
    """单个执行步骤的状态，与整个 Run 的状态分开记录。"""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
