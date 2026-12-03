"""Redis 只传递 Run ID；Run 的状态与结果仍以 PostgreSQL 为准。"""

from collections.abc import Awaitable
from typing import cast

from redis.asyncio import Redis


class RedisRunQueue:
    """Redis 列表本身没有消费确认；M3 Worker 从 PostgreSQL 扫描补投遗漏 ID。"""

    key = "forgeagent:m1:runs"

    def __init__(self, client: Redis) -> None:
        self.client = client

    async def enqueue(self, run_id: str) -> None:
        # RPUSH 加到列表右侧，Worker 从左侧领取，保持先进先出。
        await cast(Awaitable[int], self.client.rpush(self.key, run_id))

    async def next_run(self) -> str | None:
        # BLPOP 最多等 5 秒并直接移除 ID；Worker 退出前不会自动把已取出的 ID 放回。
        item = await cast(Awaitable[list[bytes] | None], self.client.blpop([self.key], timeout=5))
        return item[1].decode() if item is not None else None
