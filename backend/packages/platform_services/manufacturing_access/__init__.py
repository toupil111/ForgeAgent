"""制造目录与用户数据授权持久化。"""

from platform_services.manufacturing_access.repository import (
    ManufacturingGrantInput,
    PostgresManufacturingAccessStore,
)

__all__ = ["ManufacturingGrantInput", "PostgresManufacturingAccessStore"]
