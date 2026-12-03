"""与生产班次样本一致的全检质量模拟数据。"""

from datetime import date

from domain_services.quality.models import DefectCount, QualityInspectionRecord


def demo_records(
    tenant_id: str = "demo-tenant", factory_id: str = "DEMO"
) -> tuple[QualityInspectionRecord, ...]:
    """每次返回新对象；缺陷原因只是教学用的固定类别。"""

    return (
        QualityInspectionRecord(
            date(2026, 12, 1),
            "A",
            "day",
            90,
            85,
            (DefectCount("外观划伤", 3), DefectCount("尺寸偏差", 2)),
            tenant_id,
            factory_id,
        ),
        QualityInspectionRecord(
            date(2026, 12, 1),
            "A",
            "night",
            80,
            76,
            (DefectCount("外观划伤", 2), DefectCount("尺寸偏差", 2)),
            tenant_id,
            factory_id,
        ),
        QualityInspectionRecord(
            date(2026, 12, 1),
            "B",
            "day",
            100,
            95,
            (DefectCount("外观划伤", 3), DefectCount("尺寸偏差", 2)),
            tenant_id,
            factory_id,
        ),
        QualityInspectionRecord(
            date(2026, 11, 30),
            "A",
            "day",
            96,
            93,
            (DefectCount("外观划伤", 2), DefectCount("尺寸偏差", 1)),
            tenant_id,
            factory_id,
        ),
    )
