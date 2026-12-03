"""会话命令：将持久化的轮次与 Redis 投递协调起来。"""

import logging
from typing import Any, Protocol
from uuid import uuid4

from harness_core.application.model_binding import ModelBinding
from harness_core.application.ports import RunQueue
from harness_core.observability import get_tracer

logger = logging.getLogger(__name__)


class ConversationRepository(Protocol):
    """只暴露创建一轮需要的存储操作，应用层不依赖 SQLAlchemy。"""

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
    ) -> tuple[dict[str, Any], bool]: ...


class ConversationCommands:
    """先提交 Run 和首事件，再通知 Worker；丢消息由 M3 扫描恢复。"""

    def __init__(self, store: ConversationRepository, queue: RunQueue) -> None:
        self.store = store
        self.queue = queue

    async def create_run(
        self,
        session_id: str,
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
    ) -> dict[str, Any]:
        # 同键重试需先读取原绑定，再判断当前部署是否允许创建新外部 Run。
        run, created = await self.store.create_run(
            session_id,
            str(uuid4()),
            prompt,
            client_turn_id,
            tenant_id=tenant_id,
            created_by=created_by,
            origin_traceparent=origin_traceparent,
            model_binding=model_binding,
            agent_version_id=agent_version_id,
            enforce_model_availability=enforce_model_availability,
            allowed_external_model_name=allowed_external_model_name,
        )
        # 网络重试可能拿到先前提交但尚未入队的 Run；重复投递安全，
        # Worker 按 PostgreSQL 状态和租约决定是否实际执行。
        if created or run["status"] == "queued":
            with get_tracer(__name__).start_as_current_span(
                "forgeagent.queue.enqueue",
                attributes={
                    "run.id": str(run["id"]),
                    "queue.reason": "session_run_create",
                    "queue.retry": not created,
                },
                record_exception=False,
                set_status_on_exception=False,
            ) as span:
                try:
                    await self.queue.enqueue(str(run["id"]))
                except Exception as exc:
                    span.set_attribute("queue.delivery", "failed")
                    span.set_attribute("error.type", type(exc).__name__)
                    # DB 已提交；不能取消该轮并破坏 client_turn_id 幂等结果。
                    logger.warning(
                        "session_run_queue_delivery_failed",
                        extra={
                            "event_name": "session_run_queue_delivery_failed",
                            "run_id": str(run["id"]),
                            "error_type": type(exc).__name__,
                        },
                    )
                else:
                    span.set_attribute("queue.delivery", "sent")
        return run
