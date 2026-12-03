"""工具注册和调用入口；模型提出的工具名、参数在此接受确定性检查。"""

import asyncio
from collections.abc import Mapping

from pydantic import ValidationError

from harness_core.application.ports import Tool
from harness_core.observability import get_tracer


class ToolError(Exception):
    """向 Agent Loop 报告可识别的工具调用失败。"""

    pass


class Registry:
    """只调用 Worker 为当前 Run 显式装配的工具；业务数据授权由服务端负责。"""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not tool.name or tool.timeout_seconds <= 0:
            raise ValueError("Tool name and timeout must be valid")
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def registered_tools(self) -> tuple[Tool, ...]:
        """只向模型公布已注册工具；调用时仍重新校验名称与参数。"""
        return tuple(self._tools.values())

    async def invoke(
        self,
        name: str,
        arguments: Mapping[str, object],
        *,
        run_id: str | None = None,
    ) -> Mapping[str, object]:
        tool = self.get(name)
        attributes: dict[str, str] = {
            "tool.name": tool.name if tool is not None else "unregistered"
        }
        if run_id is not None:
            attributes["run.id"] = run_id
        # Span 自动记录耗时；参数和结果可能包含生产数据，不能写入观测后端。
        with get_tracer(__name__).start_as_current_span(
            "forgeagent.tool.invoke",
            attributes=attributes,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            if tool is None:
                span.set_attribute("tool.outcome", "unregistered")
                raise ToolError("Tool is not registered")
            try:
                # 参数 Schema 在工具执行前验证，模型给出的参数不能直接交给业务服务。
                validated = tool.arguments_model.model_validate(arguments)
            except ValidationError as exc:
                span.set_attribute("tool.outcome", "invalid_arguments")
                raise ToolError("Tool arguments are invalid") from exc
            try:
                # 超时限制只约束本次等待；有外部副作用的工具还需自身设计幂等和取消。
                result = await asyncio.wait_for(
                    tool.execute(validated), timeout=tool.timeout_seconds
                )
            except TimeoutError as exc:
                span.set_attribute("tool.outcome", "timeout")
                raise ToolError("Tool timed out") from exc
            except asyncio.CancelledError:
                span.set_attribute("tool.outcome", "cancelled")
                raise
            except Exception as exc:
                span.set_attribute("tool.outcome", "failed")
                span.set_attribute("error.type", type(exc).__name__)
                raise
            span.set_attribute("tool.outcome", "completed")
            return result
