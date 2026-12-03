"""质量检验记录及缺陷原因的确定性数据校验。"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class DefectCount:
    """一个互斥的首检缺陷原因及其数量。"""

    reason: str
    quantity: int

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        object.__setattr__(self, "reason", self.reason.strip())
        if type(self.quantity) is not int or self.quantity <= 0:
            raise ValueError("quantity must be a positive integer")


@dataclass(frozen=True, slots=True)
class QualityInspectionRecord:
    """一个班次的全检演示记录；原因数量和首检不合格数量必须一致。"""

    production_date: date
    line_id: str
    shift_id: str
    inspected_quantity: int
    first_pass_good_quantity: int
    defect_counts: tuple[DefectCount, ...]
    tenant_id: str = "demo-tenant"
    factory_id: str = "DEMO"

    def __post_init__(self) -> None:
        if type(self.production_date) is not date:
            raise ValueError("production_date must be a date")
        for field_name in ("tenant_id", "factory_id", "line_id", "shift_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())

        for field_name in ("inspected_quantity", "first_pass_good_quantity"):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field_name} must be a non-negative integer")
        if self.first_pass_good_quantity > self.inspected_quantity:
            raise ValueError("first_pass_good_quantity cannot exceed inspected_quantity")

        # 只接受不可变元组，避免已校验记录在后续汇总前被外部修改。
        if not isinstance(self.defect_counts, tuple) or any(
            not isinstance(count, DefectCount) for count in self.defect_counts
        ):
            raise ValueError("defect_counts must be a tuple of DefectCount")
        reasons = [count.reason for count in self.defect_counts]
        if len(reasons) != len(set(reasons)):
            raise ValueError("defect reasons must be unique within a record")
        if sum(count.quantity for count in self.defect_counts) != (
            self.inspected_quantity - self.first_pass_good_quantity
        ):
            raise ValueError("defect counts must equal inspected minus first-pass good")
