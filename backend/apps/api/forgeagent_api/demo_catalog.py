"""读取本地演示 Tool 的声明，组成只读目录；不执行 Tool 或更改运行时。"""

from typing import Any

from forgeagent_worker.manufacturing_demo import (
    ManufacturingDailyAnalysisTool,
    ProductionDailyKpisTool,
)
from harness_core.adapters.demo import EchoTool


def demo_catalog() -> dict[str, Any]:
    """参数 Schema 直接取真实 Tool 类，避免页面清单与 Registry 的声明漂移。"""
    tools = (
        (EchoTool, "回传本轮输入，用于检查 Agent Loop 与 Tool Registry。"),
        (ProductionDailyKpisTool, "查询模拟生产班次并计算确定性日报 KPI。"),
        (
            ManufacturingDailyAnalysisTool,
            "汇总模拟生产、质量和设备数据并给出固定规则异常提示。",
        ),
    )
    return {
        "agents": [
            {
                "id": "manufacturing_demo",
                "name": "生产运营演示 Agent",
                "description": (
                    "按明确命令调用模拟数据工具；仅能在同会话上一轮已完成且为明确日报"
                    "或分析命令时，解析“那昨天呢？”为前一天同产线命令。"
                    "其他输入仍按本轮规则处理；不是通用自然语言模型。"
                ),
                "model_mode": "规则演示模型（受限跨轮引用）",
                "status": "configured",
            }
        ],
        "tools": [
            {
                "name": tool_class.name,
                "description": description,
                "read_only": True,
                "input_schema": tool_class.arguments_model.model_json_schema(),
            }
            for tool_class, description in tools
        ],
    }
