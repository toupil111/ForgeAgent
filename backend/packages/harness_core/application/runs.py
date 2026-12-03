"""Run 的应用命令：协调持久化和入队，不编排 Agent 推理。"""

from uuid import uuid4

from harness_core.application.model_binding import ModelBinding
from harness_core.application.ports import RunQueue, RunRepository
from harness_core.observability import get_tracer


class RunCommands:
    """通过端口组合数据库与队列，避免依赖具体适配器。"""

    def __init__(self, store: RunRepository, queue: RunQueue) -> None:
        self.store = store
        self.queue = queue

    async def create(
        self,
        prompt: str,
        *,
        tenant_id: str | None = None,
        created_by: str | None = None,
        origin_traceparent: str | None = None,
        model_binding: ModelBinding | None = None,
    ) -> str:
        run_id = str(uuid4())
        # 先写数据库，再入队：Worker 取出 ID 时必须能查到 Run。
        if model_binding is None:
            await self.store.create(
                run_id,
                prompt,
                tenant_id=tenant_id,
                created_by=created_by,
                origin_traceparent=origin_traceparent,
            )
        else:
            await self.store.create(
                run_id,
                prompt,
                tenant_id=tenant_id,
                created_by=created_by,
                origin_traceparent=origin_traceparent,
                model_binding=model_binding,
            )
        with get_tracer(__name__).start_as_current_span(
            "forgeagent.queue.enqueue",
            attributes={"run.id": run_id, "queue.reason": "run_create"},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                await self.queue.enqueue(run_id)
            except Exception as exc:
                span.set_attribute("queue.delivery", "failed")
                span.set_attribute("error.type", type(exc).__name__)
                # 入队失败时尝试取消 Run；迟到的队列消息也无法 claim 已取消的 Run。
                await self.store.cancel(run_id, tenant_id=tenant_id)
                raise
            span.set_attribute("queue.delivery", "sent")
        return run_id

    async def cancel(self, run_id: str) -> bool:
        return await self.store.cancel(run_id)
