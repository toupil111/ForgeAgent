"""M0 健康检查测试：直接请求 ASGI 应用，无需启动 HTTP 服务器。"""

import asyncio

from forgeagent_api.main import app
from httpx import ASGITransport, AsyncClient


def test_health_endpoint() -> None:
    async def request_health() -> tuple[int, str, str]:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/health")
        return response.status_code, response.json()["status"], response.json()["environment"]

    assert asyncio.run(request_health()) == (200, "ok", "local")
