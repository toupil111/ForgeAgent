"""制造演示适配层：将确定性日报服务暴露为只读 Tool。"""

from collections.abc import Mapping

from domain_services.knowledge import KnowledgeSearchHit, format_cited_answer
from domain_services.reporting.analysis import OperationalAnalysisService
from domain_services.reporting.kpi import DailyKpis
from domain_services.reporting.service import DailyReportService
from domain_services.reporting.tool_contracts import ProductionDailyKpisArguments
from harness_core.adapters.demo import DemoModel
from harness_core.application.ports import (
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)
from pydantic import BaseModel

from forgeagent_worker.knowledge_evidence import KnowledgeResultSnapshot
from forgeagent_worker.knowledge_queries import parse_knowledge_query
from forgeagent_worker.manufacturing_queries import parse_manufacturing_query


class ProductionDailyKpisTool:
    """只执行查询和汇总；KPI 公式留在 domain_services.reporting。"""

    name = "production_daily_kpis"
    description = "按日期和产线查询模拟生产日报 KPI；只读，计算由业务服务完成。"
    arguments_model: type[BaseModel] = ProductionDailyKpisArguments
    timeout_seconds: float = 3.0

    def __init__(self, service: DailyReportService) -> None:
        self.service = service

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
        assert isinstance(arguments, ProductionDailyKpisArguments)
        report = await self.service.query(arguments.production_date, arguments.line_id)
        query_scope = report.authorized
        kpis = report.kpis
        if kpis is None:
            return {
                "date": arguments.production_date.isoformat(),
                "line_id": arguments.line_id,
                "data_scope": query_scope.metadata(),
                "data_sources": [item.metadata() for item in report.sources],
                "found": False,
                "metrics": None,
            }
        return {
            "date": arguments.production_date.isoformat(),
            "line_id": arguments.line_id,
            "data_scope": query_scope.metadata(),
            "data_sources": [item.metadata() for item in report.sources],
            "found": True,
            "metrics": _production_payload(kpis),
        }


def _production_payload(kpis: DailyKpis) -> dict[str, object]:
    """将业务结果转换为 PostgreSQL JSONB 可存储的基本类型。"""

    return {
        "planned_quantity": kpis.planned_quantity,
        "produced_quantity": kpis.produced_quantity,
        "good_quantity": kpis.good_quantity,
        "downtime_minutes": kpis.downtime_minutes,
        "attainment_percent": (
            str(kpis.attainment_percent) if kpis.attainment_percent is not None else None
        ),
        "first_pass_yield_percent": (
            str(kpis.first_pass_yield_percent)
            if kpis.first_pass_yield_percent is not None
            else None
        ),
    }


class ManufacturingDailyAnalysisTool:
    """只读适配器：规则和计算全部留在 OperationalAnalysisService。"""

    name = "manufacturing_daily_analysis"
    description = "按日期和产线查询模拟生产、质量、设备及异常分析；只读。"
    arguments_model: type[BaseModel] = ProductionDailyKpisArguments
    timeout_seconds: float = 3.0

    def __init__(self, service: OperationalAnalysisService) -> None:
        self.service = service

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
        assert isinstance(arguments, ProductionDailyKpisArguments)
        query_scope = self.service.production.authorize(
            arguments.production_date, arguments.line_id
        )
        analysis = await self.service.analyze(arguments.production_date, arguments.line_id)
        quality = analysis.quality
        equipment = analysis.equipment
        return {
            "date": arguments.production_date.isoformat(),
            "line_id": arguments.line_id,
            "data_scope": query_scope.metadata(),
            "data_sources": [item.metadata() for item in analysis.data_sources],
            "found": analysis.has_data,
            "production": _production_payload(analysis.production)
            if analysis.production is not None
            else None,
            "quality": (
                {
                    "inspected_quantity": quality.inspected_quantity,
                    "first_pass_good_quantity": quality.first_pass_good_quantity,
                    "defect_quantity": quality.defect_quantity,
                    "first_pass_yield_percent": (
                        str(quality.first_pass_yield_percent)
                        if quality.first_pass_yield_percent is not None
                        else None
                    ),
                    "defect_counts": [
                        {"reason": item.reason, "quantity": item.quantity}
                        for item in quality.defect_counts
                    ],
                }
                if quality is not None
                else None
            ),
            "equipment": (
                {
                    "scheduled_minutes": equipment.scheduled_minutes,
                    "downtime_minutes": equipment.downtime_minutes,
                    "incident_count": equipment.incident_count,
                    "availability_percent": (
                        str(equipment.availability_percent)
                        if equipment.availability_percent is not None
                        else None
                    ),
                    "by_equipment": [
                        {
                            "line_id": item.line_id,
                            "equipment_id": item.equipment_id,
                            "scheduled_minutes": item.scheduled_minutes,
                            "downtime_minutes": item.downtime_minutes,
                            "incident_count": item.incident_count,
                        }
                        for item in equipment.by_equipment
                    ],
                }
                if equipment is not None
                else None
            ),
            "issues": [
                {"code": item.code, "category": item.category, "message": item.message}
                for item in analysis.issues
            ],
        }


def _format_rate(value: object) -> str:
    return "无法计算" if value is None else f"{value}%"


def format_analysis(result: Mapping[str, object]) -> FinalAnswer:
    production_date = str(result["date"])
    line_id = result["line_id"]
    scope = f"{line_id} 产线" if line_id is not None else "全部产线"
    if not result["found"]:
        return FinalAnswer(
            text=f"{production_date} {scope}没有生产、质量或设备记录，无法完成分析。"
        )

    lines = [f"{production_date} {scope}生产分析（模拟数据）："]
    production = result["production"]
    if isinstance(production, Mapping):
        lines.append(
            f"生产：计划 {production['planned_quantity']}，实际 {production['produced_quantity']}，"
            f"达成率 {_format_rate(production['attainment_percent'])}。"
        )
    else:
        lines.append("生产：无记录。")

    quality = result["quality"]
    if isinstance(quality, Mapping):
        lines.append(
            f"质量：检验 {quality['inspected_quantity']}，一次合格 "
            f"{quality['first_pass_good_quantity']}，缺陷 {quality['defect_quantity']}，"
            f"一次合格率 {_format_rate(quality['first_pass_yield_percent'])}。"
        )
        defect_counts = quality.get("defect_counts")
        if isinstance(defect_counts, list):
            details = [
                f"{item['reason']} {item['quantity']}"
                for item in defect_counts
                if isinstance(item, Mapping)
            ]
            if details:
                lines.append("缺陷原因：" + "、".join(details) + "。")
    else:
        lines.append("质量：无记录。")

    equipment = result["equipment"]
    if isinstance(equipment, Mapping):
        lines.append(
            f"设备：计划运行 {equipment['scheduled_minutes']} 分钟，"
            f"停机 {equipment['downtime_minutes']} 分钟、{equipment['incident_count']} 次，"
            f"设备可用率 {_format_rate(equipment['availability_percent'])}。"
        )
        by_equipment = equipment.get("by_equipment")
        if isinstance(by_equipment, list) and by_equipment:
            # 业务服务已按停机分钟排序，第一项是本次范围中停机最多的设备。
            top = by_equipment[0]
            if isinstance(top, Mapping):
                lines.append(
                    f"停机最多：{top['line_id']} / {top['equipment_id']}，"
                    f"{top['downtime_minutes']} 分钟。"
                )
    else:
        lines.append("设备：无记录。")

    issues = result["issues"]
    if not isinstance(issues, list):
        raise TypeError("Analysis Tool returned invalid issues")
    messages = [str(item["message"]) for item in issues if isinstance(item, Mapping)]
    lines.append("异常与提示：" + ("；".join(messages) if messages else "未触发演示阈值") + "。")
    return FinalAnswer(text="\n".join(lines))


def format_daily(result: Mapping[str, object]) -> FinalAnswer:
    """规则模型和外部模型共用同一份确定性日报文本。"""

    production_date = str(result["date"])
    line_id = result["line_id"]
    scope = f"{line_id} 产线" if line_id is not None else "全部产线"
    if not result["found"]:
        return FinalAnswer(text=f"{production_date} {scope}没有生产记录，无法计算日报指标。")

    metrics = result["metrics"]
    if not isinstance(metrics, Mapping):
        raise TypeError("Daily KPI Tool returned invalid metrics")
    answer = (
        f"{production_date} {scope}生产日报（模拟数据）：\n"
        f"计划产量 {metrics['planned_quantity']}，实际产量 {metrics['produced_quantity']}，"
        f"一次合格产量 {metrics['good_quantity']}，停机 {metrics['downtime_minutes']} 分钟。\n"
        f"产量达成率 {_format_rate(metrics['attainment_percent'])}；"
        f"一次合格率 {_format_rate(metrics['first_pass_yield_percent'])}。"
    )
    return FinalAnswer(text=answer)


class ManufacturingDemoModel(DemoModel):
    """按明确命令路由工具，仅支持一个有来源的跨轮追问演示。"""

    async def decide(
        self,
        prompt: str,
        observations: list[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> ToolCall | FinalAnswer:
        if not observations:
            knowledge_query = parse_knowledge_query(prompt)
            if knowledge_query is not None:
                return ToolCall(
                    name="knowledge_search",
                    arguments={"query": knowledge_query, "limit": 3},
                )
            query = parse_manufacturing_query(prompt, context=context)
            if query is not None:
                return ToolCall(
                    name=query.tool_name,
                    arguments={
                        "production_date": query.production_date,
                        "line_id": query.line_id,
                    },
                )
            return await super().decide(prompt, observations, context=context)

        observation = observations[-1]
        if observation.name == "knowledge_search":
            snapshot = KnowledgeResultSnapshot.model_validate(observation.result)
            hits = [
                KnowledgeSearchHit(
                    document_id=item.document_id,
                    document_title=item.document_title,
                    version_id=item.version_id,
                    version_number=item.version_number,
                    original_filename=item.original_filename,
                    chunk_ordinal=item.chunk_ordinal,
                    content=item.content,
                    char_start=item.char_start,
                    char_end=item.char_end,
                    content_sha256=item.content_sha256,
                    score=item.score,
                )
                for item in snapshot.citations
            ]
            return FinalAnswer(format_cited_answer(snapshot.query, hits))
        if observation.name == "manufacturing_daily_analysis":
            return format_analysis(observation.result)
        if observation.name != "production_daily_kpis":
            return await super().decide(prompt, observations, context=context)
        return format_daily(observation.result)
