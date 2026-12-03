"""生产域的班次记录和只读查询接口。"""

from domain_services.production.models import ProductionRecord
from domain_services.production.repository import InMemoryProductionRepository, ProductionRepository

__all__ = ["InMemoryProductionRepository", "ProductionRecord", "ProductionRepository"]
