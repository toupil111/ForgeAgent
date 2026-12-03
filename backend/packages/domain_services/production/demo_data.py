"""仅供本地学习使用的确定性模拟班次数据。"""

from datetime import date

from domain_services.production.models import ProductionRecord


def demo_records(
    tenant_id: str = "demo-tenant", factory_id: str = "DEMO"
) -> tuple[ProductionRecord, ...]:
    """返回可重复计算的样本；每次调用都创建独立的不可变记录。"""
    return (
        ProductionRecord(date(2026, 12, 1), "A", "day", 100, 90, 85, 20, tenant_id, factory_id),
        ProductionRecord(date(2026, 12, 1), "A", "night", 80, 80, 76, 10, tenant_id, factory_id),
        ProductionRecord(date(2026, 12, 1), "B", "day", 120, 100, 95, 30, tenant_id, factory_id),
        ProductionRecord(date(2026, 11, 30), "A", "day", 100, 96, 93, 5, tenant_id, factory_id),
    )
