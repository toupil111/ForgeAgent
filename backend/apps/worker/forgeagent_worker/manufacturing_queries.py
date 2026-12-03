"""演示业务可明确识别的制造命令；规则模型与证据策略共用解析。"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from harness_core.application.ports import ConversationContext

_DAILY_COMMAND = re.compile(r"生产日报\s+(\d{4}-\d{2}-\d{2})(?:\s+([A-Za-z0-9_-]{1,32}))?")
_ANALYSIS_COMMAND = re.compile(r"生产分析\s+(\d{4}-\d{2}-\d{2})(?:\s+([A-Za-z0-9_-]{1,32}))?")
_YESTERDAY_FOLLOWUP = frozenset({"那昨天呢？", "那昨天呢?"})


@dataclass(frozen=True, slots=True)
class ManufacturingQuery:
    tool_name: str
    production_date: str
    line_id: str | None


def _explicit_query(prompt: str) -> ManufacturingQuery | None:
    text = prompt.strip()
    for pattern, tool_name in (
        (_ANALYSIS_COMMAND, "manufacturing_daily_analysis"),
        (_DAILY_COMMAND, "production_daily_kpis"),
    ):
        match = pattern.fullmatch(text)
        if match is not None:
            return ManufacturingQuery(tool_name, match.group(1), match.group(2))
    return None


def parse_manufacturing_query(
    prompt: str, *, context: ConversationContext | None = None
) -> ManufacturingQuery | None:
    """只解析固定命令及最近一轮明确命令的精确“昨天”追问。"""

    if prompt.strip() in _YESTERDAY_FOLLOWUP and context is not None and context.turns:
        previous = _explicit_query(context.turns[-1].prompt)
        if previous is not None:
            try:
                previous_day = date.fromisoformat(previous.production_date) - timedelta(days=1)
            except (ValueError, OverflowError):
                return None
            return ManufacturingQuery(
                previous.tool_name, previous_day.isoformat(), previous.line_id
            )
    return _explicit_query(prompt)
