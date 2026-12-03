"""生产班次记录；数值在进入 KPI 计算前接受确定性校验。"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class ProductionRecord:
    """一个日期、产线、班次的模拟汇总记录，不包含真实工厂数据。"""

    production_date: date
    line_id: str
    shift_id: str
    planned_quantity: int
    produced_quantity: int
    # 演示口径：首次检验合格量，不包括返工后合格。
    good_quantity: int
    downtime_minutes: int
    tenant_id: str = "demo-tenant"
    factory_id: str = "DEMO"

    def __post_init__(self) -> None:
        if type(self.production_date) is not date:
            raise ValueError("production_date must be a date")

        # 规范化标识，避免查询时把 "A" 与 " A " 误认为两条产线。
        for field_name in ("tenant_id", "factory_id", "line_id", "shift_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())

        for field_name in (
            "planned_quantity",
            "produced_quantity",
            "good_quantity",
            "downtime_minutes",
        ):
            value = getattr(self, field_name)
            # bool 是 int 的子类，但不能表示产量或停机分钟。
            if type(value) is not int or value < 0:
                raise ValueError(f"{field_name} must be a non-negative integer")

        if self.good_quantity > self.produced_quantity:
            raise ValueError("good_quantity cannot exceed produced_quantity")
