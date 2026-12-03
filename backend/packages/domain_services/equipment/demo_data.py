"""仅供本地教学的设备分钟样本，不包含真实工厂记录。"""

from datetime import date

from domain_services.equipment.models import EquipmentRecord


def demo_records(
    tenant_id: str = "demo-tenant", factory_id: str = "DEMO"
) -> tuple[EquipmentRecord, ...]:
    """每次返回独立的固定样本，便于核对汇总和异常阈值。"""
    return (
        EquipmentRecord(date(2026, 12, 1), "A", "E-A", "day", 480, 20, 1, tenant_id, factory_id),
        EquipmentRecord(date(2026, 12, 1), "A", "E-A", "night", 480, 10, 1, tenant_id, factory_id),
        EquipmentRecord(date(2026, 12, 1), "B", "E-B", "day", 480, 30, 1, tenant_id, factory_id),
        EquipmentRecord(date(2026, 11, 30), "A", "E-A", "day", 480, 5, 1, tenant_id, factory_id),
    )
