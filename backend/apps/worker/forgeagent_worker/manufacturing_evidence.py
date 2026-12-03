"""外部模型的固定制造命令必须由本轮工具快照生成最终文本。"""

from collections.abc import Sequence
from datetime import date

from domain_services.reporting.excel_report import (
    AnalysisReportSnapshot,
    ManufacturingSourceSnapshot,
    ProductionReportMetrics,
)
from domain_services.reporting.tool_contracts import ProductionDailyKpisArguments
from harness_core.application.ports import (
    ConversationContext,
    FinalAnswer,
    ToolObservation,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from forgeagent_worker.manufacturing_demo import format_analysis, format_daily
from forgeagent_worker.manufacturing_queries import ManufacturingQuery, parse_manufacturing_query


class ManufacturingEvidenceError(ValueError):
    """固定制造命令缺少可核对的本轮业务事实。"""


class DailyKpiSnapshot(BaseModel):
    """日报 Tool 的持久化结果结构；与分析 Excel 的指标校验共用规则。"""

    model_config = ConfigDict(extra="forbid")

    date: date
    line_id: str | None = Field(
        default=None, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$"
    )
    data_scope: "ManufacturingScopeSnapshot | None" = None
    data_sources: list[ManufacturingSourceSnapshot] = Field(default_factory=list, max_length=20)
    found: bool = Field(strict=True)
    metrics: ProductionReportMetrics | None

    @model_validator(mode="after")
    def check_found(self) -> "DailyKpiSnapshot":
        if self.found != (self.metrics is not None):
            raise ValueError("found must match the presence of metrics")
        return self


class ManufacturingScopeSnapshot(BaseModel):
    """Tool 实际使用的工厂与产线范围；旧快照允许缺失。"""

    model_config = ConfigDict(extra="forbid")

    factory_ids: list[str]
    line_ids: list[str]


class ManufacturingEvidencePolicy:
    """只对明确命令施加证据门槛，其他输入沿用模型原回答。"""

    def apply(
        self,
        prompt: str,
        answer: FinalAnswer,
        observations: Sequence[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> FinalAnswer:
        query = parse_manufacturing_query(prompt, context=context)
        if query is None:
            return answer
        snapshot = self._snapshot(query, observations)
        if isinstance(snapshot, AnalysisReportSnapshot):
            return format_analysis(snapshot.model_dump(mode="json"))
        return format_daily(snapshot.model_dump(mode="json"))

    def analysis_has_data(
        self,
        prompt: str,
        observations: Sequence[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> bool:
        """审批只依赖当前分析命令匹配的快照，避免无关工具触发审批。"""

        query = parse_manufacturing_query(prompt, context=context)
        if query is None or query.tool_name != "manufacturing_daily_analysis":
            return False
        snapshot = self._snapshot(query, observations)
        assert isinstance(snapshot, AnalysisReportSnapshot)
        return snapshot.found

    @classmethod
    def _snapshot(
        cls, query: ManufacturingQuery, observations: Sequence[ToolObservation]
    ) -> AnalysisReportSnapshot | DailyKpiSnapshot:
        analysis_count = sum(item.name == "manufacturing_daily_analysis" for item in observations)
        if query.tool_name == "manufacturing_daily_analysis" and analysis_count != 1:
            # Excel 目前选取第一份分析 Step；只接受唯一一份，避免回答与文件分叉。
            raise ManufacturingEvidenceError("Analysis requires exactly one tool result")
        if query.tool_name == "production_daily_kpis" and analysis_count:
            # 报表下载依据分析 Step；日报 Run 不能夹带它后绕过审批形成可下载文件。
            raise ManufacturingEvidenceError("Daily report contains an analysis tool result")
        try:
            expected_date = date.fromisoformat(query.production_date)
        except ValueError as exc:
            raise ManufacturingEvidenceError("Manufacturing command date is invalid") from exc

        for observation in reversed(observations):
            if not cls._matches_call(observation, query, expected_date):
                continue
            # 参数匹配后仍核对结果结构与范围，不能将其他查询的快照嫁接到本轮。
            if "line_id" not in observation.result:
                raise ManufacturingEvidenceError("Manufacturing result scope is missing")
            try:
                snapshot: AnalysisReportSnapshot | DailyKpiSnapshot
                if query.tool_name == "manufacturing_daily_analysis":
                    snapshot = AnalysisReportSnapshot.model_validate(observation.result)
                else:
                    snapshot = DailyKpiSnapshot.model_validate(observation.result)
            except ValidationError as exc:
                raise ManufacturingEvidenceError("Manufacturing result is invalid") from exc
            if snapshot.date != expected_date or snapshot.line_id != query.line_id:
                raise ManufacturingEvidenceError("Manufacturing result scope does not match")
            return snapshot
        raise ManufacturingEvidenceError("Matching manufacturing tool evidence is missing")

    @staticmethod
    def _matches_call(
        observation: ToolObservation, query: ManufacturingQuery, expected_date: date
    ) -> bool:
        if observation.name != query.tool_name or observation.arguments is None:
            return False
        try:
            arguments = ProductionDailyKpisArguments.model_validate(observation.arguments)
        except ValidationError:
            return False
        return arguments.production_date == expected_date and arguments.line_id == query.line_id
