"""制造只读 Tool 的参数合同，供配置发布与执行期使用同一份 Schema。"""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class ProductionDailyKpisArguments(BaseModel):
    """由 Registry 在业务查询前验证日期与产线标识。"""

    model_config = ConfigDict(extra="forbid")

    production_date: date
    line_id: str | None = Field(
        default=None, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$"
    )
