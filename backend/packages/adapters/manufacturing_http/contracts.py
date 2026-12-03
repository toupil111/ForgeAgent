"""测试 MES / ERP 的严格响应合同；未知字段也视为来源漂移。"""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProductionPlanItem(_StrictModel):
    tenant_id: str = Field(alias="tenantId", min_length=1, max_length=200)
    factory_id: str = Field(alias="factoryCode", min_length=1, max_length=100)
    line_id: str = Field(alias="lineCode", min_length=1, max_length=100)
    production_date: date = Field(alias="productionDate")
    shift_id: str = Field(alias="shiftCode", min_length=1, max_length=100)
    planned_quantity: int = Field(alias="plannedQuantity", ge=0)


class ProductionActualItem(_StrictModel):
    tenant_id: str = Field(alias="tenantId", min_length=1, max_length=200)
    factory_id: str = Field(alias="factoryCode", min_length=1, max_length=100)
    line_id: str = Field(alias="lineCode", min_length=1, max_length=100)
    production_date: date = Field(alias="productionDate")
    shift_id: str = Field(alias="shiftCode", min_length=1, max_length=100)
    produced_quantity: int = Field(alias="producedQuantity", ge=0)
    good_quantity: int = Field(alias="goodQuantity", ge=0)
    downtime_minutes: int = Field(alias="downtimeMinutes", ge=0)


class DefectItem(_StrictModel):
    reason: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0)


class QualityInspectionItem(_StrictModel):
    tenant_id: str = Field(alias="tenantId", min_length=1, max_length=200)
    factory_id: str = Field(alias="factoryCode", min_length=1, max_length=100)
    line_id: str = Field(alias="lineCode", min_length=1, max_length=100)
    production_date: date = Field(alias="productionDate")
    shift_id: str = Field(alias="shiftCode", min_length=1, max_length=100)
    inspected_quantity: int = Field(alias="inspectedQuantity", ge=0)
    first_pass_good_quantity: int = Field(alias="firstPassGoodQuantity", ge=0)
    defects: tuple[DefectItem, ...]


class EquipmentStatusItem(_StrictModel):
    tenant_id: str = Field(alias="tenantId", min_length=1, max_length=200)
    factory_id: str = Field(alias="factoryCode", min_length=1, max_length=100)
    line_id: str = Field(alias="lineCode", min_length=1, max_length=100)
    production_date: date = Field(alias="productionDate")
    shift_id: str = Field(alias="shiftCode", min_length=1, max_length=100)
    equipment_id: str = Field(alias="equipmentCode", min_length=1, max_length=100)
    scheduled_minutes: int = Field(alias="scheduledMinutes", ge=0)
    downtime_minutes: int = Field(alias="downtimeMinutes", ge=0)
    incident_count: int = Field(alias="incidentCount", ge=0)


class _Envelope(_StrictModel):
    snapshot_id: str = Field(alias="snapshotId", min_length=1, max_length=200)
    generated_at: datetime = Field(alias="generatedAt")

    @field_validator("generated_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("generatedAt must be timezone-aware")
        return value


class ProductionPlansEnvelope(_Envelope):
    items: tuple[ProductionPlanItem, ...]


class ProductionActualsEnvelope(_Envelope):
    items: tuple[ProductionActualItem, ...]


class QualityInspectionsEnvelope(_Envelope):
    items: tuple[QualityInspectionItem, ...]


class EquipmentStatusesEnvelope(_Envelope):
    items: tuple[EquipmentStatusItem, ...]
