"""M1 本地演示适配器：固定决策与回声工具，不请求真实 LLM 或生产数据。"""

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from harness_core.application.ports import (
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)


class EchoArguments(BaseModel):
    """严格限制演示工具输入，拒绝多余字段与空文本。"""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=500)


class EchoTool:
    """只回传输入文本，用来验证 Tool Registry 到 Agent Loop 的链路。"""

    name = "echo"
    description = "回传输入文本，仅用于本地演示；不查询生产数据。"
    arguments_model: type[BaseModel] = EchoArguments
    timeout_seconds: float = 3.0

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
        assert isinstance(arguments, EchoArguments)
        return {"text": arguments.text}


class DemoModel:
    """用固定规则模拟模型：首轮选工具，收到工具结果后给最终答案。"""

    async def decide(
        self,
        prompt: str,
        observations: list[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> ToolCall | FinalAnswer:
        if not observations:
            return ToolCall(name="echo", arguments={"text": prompt})
        return FinalAnswer(text=f"演示工具返回：{observations[-1].result['text']}")
