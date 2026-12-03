"""服务端编译的只读 Tool 合同；配置只能引用这里列出的适配器。"""

from dataclasses import dataclass

from domain_services.knowledge import KnowledgeSearchArguments
from domain_services.reporting.tool_contracts import ProductionDailyKpisArguments
from harness_core.adapters.demo import EchoArguments
from pydantic import BaseModel


@dataclass(frozen=True)
class ToolAdapter:
    key: str
    description: str
    arguments_model: type[BaseModel]
    default_timeout_seconds: float = 3.0
    max_timeout_seconds: float = 10.0

    @property
    def arguments_schema(self) -> dict[str, object]:
        """发布和运行时都从 Pydantic 类导出，避免配置宣称宽于真实校验。"""
        return self.arguments_model.model_json_schema()


_BUILTIN_ADAPTERS = (
    ToolAdapter("echo", "回传输入文本，仅用于本地演示；不查询生产数据。", EchoArguments),
    ToolAdapter(
        "production_daily_kpis",
        "按日期和产线查询模拟生产日报 KPI；只读，计算由业务服务完成。",
        ProductionDailyKpisArguments,
    ),
    ToolAdapter(
        "manufacturing_daily_analysis",
        "按日期和产线查询模拟生产、质量、设备及异常分析；只读。",
        ProductionDailyKpisArguments,
    ),
    ToolAdapter(
        "knowledge_search",
        "检索当前租户最近完成的知识文档版本；只读并返回可追溯片段。",
        KnowledgeSearchArguments,
        default_timeout_seconds=5.0,
    ),
)


def builtin_adapters() -> tuple[ToolAdapter, ...]:
    return _BUILTIN_ADAPTERS


def get_adapter(key: str) -> ToolAdapter | None:
    return next((adapter for adapter in _BUILTIN_ADAPTERS if adapter.key == key), None)
