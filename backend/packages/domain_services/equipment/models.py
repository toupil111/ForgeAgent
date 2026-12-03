"""设备班次记录；设备分钟属于设备，不等同于产线停机分钟。"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class EquipmentRecord:
    """一台设备在一个生产日和班次内的计划运行与停机汇总。"""

    production_date: date
    line_id: str
    equipment_id: str
    shift_id: str
    scheduled_minutes: int
    downtime_minutes: int
    incident_count: int
    tenant_id: str = "demo-tenant"
    factory_id: str = "DEMO"

    def __post_init__(self) -> None:
        if type(self.production_date) is not date:
            raise ValueError("production_date must be a date")

        for field_name in ("tenant_id", "factory_id", "line_id", "equipment_id", "shift_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())

        for field_name in ("scheduled_minutes", "downtime_minutes", "incident_count"):
            value = getattr(self, field_name)
            # bool 是 int 的子类，但不能表达分钟和事件次数。
            if type(value) is not int or value < 0:
                raise ValueError(f"{field_name} must be a non-negative integer")

        if self.downtime_minutes > self.scheduled_minutes:
            raise ValueError("downtime_minutes cannot exceed scheduled_minutes")
