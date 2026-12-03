"""与数据来源无关的制造查询授权值对象。"""

from dataclasses import dataclass
from datetime import date


class ManufacturingAccessDenied(PermissionError):
    """请求日期或产线不在服务端授予的制造数据范围内。"""


def _identifier(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100:
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


@dataclass(frozen=True, slots=True)
class ManufacturingLineGrant:
    """一个用户对一条产线的闭区间读取授权。"""

    factory_id: str
    line_id: str
    valid_from: date
    valid_to: date

    def __post_init__(self) -> None:
        object.__setattr__(self, "factory_id", _identifier(self.factory_id, "factory_id"))
        object.__setattr__(self, "line_id", _identifier(self.line_id, "line_id"))
        if type(self.valid_from) is not date or type(self.valid_to) is not date:
            raise ValueError("grant dates must be dates")
        if self.valid_to < self.valid_from:
            raise ValueError("valid_to cannot be earlier than valid_from")

    def is_active(self, production_date: date) -> bool:
        return self.valid_from <= production_date <= self.valid_to


@dataclass(frozen=True, slots=True)
class AuthorizedManufacturingQuery:
    """业务服务校验后交给仓库的最小查询合同。"""

    tenant_id: str
    user_id: str
    production_date: date
    requested_line_id: str | None
    allowed_pairs: frozenset[tuple[str, str]]

    @property
    def factory_ids(self) -> tuple[str, ...]:
        return tuple(sorted({factory_id for factory_id, _ in self.allowed_pairs}))

    @property
    def line_ids(self) -> tuple[str, ...]:
        return tuple(sorted({line_id for _, line_id in self.allowed_pairs}))

    def metadata(self) -> dict[str, object]:
        """只输出实际查询范围，不包含用户、电邮或授权表主键。"""

        return {"factory_ids": list(self.factory_ids), "line_ids": list(self.line_ids)}


@dataclass(frozen=True, slots=True)
class ManufacturingDataScope:
    """从 PostgreSQL 授权记录构造；模型和浏览器不能自行创建。"""

    tenant_id: str
    user_id: str
    grants: tuple[ManufacturingLineGrant, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", _identifier(self.tenant_id, "tenant_id"))
        object.__setattr__(self, "user_id", _identifier(self.user_id, "user_id"))
        if not isinstance(self.grants, tuple) or any(
            not isinstance(grant, ManufacturingLineGrant) for grant in self.grants
        ):
            raise ValueError("grants must be a tuple of ManufacturingLineGrant")
        line_ids = [grant.line_id for grant in self.grants]
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("line grants must be unique within a scope")

    def authorize(
        self, production_date: date, line_id: str | None = None
    ) -> AuthorizedManufacturingQuery:
        """未指定产线时只返回当日有效授权子集，而非租户全部产线。"""

        if type(production_date) is not date:
            raise ValueError("production_date must be a date")
        normalized_line_id: str | None = None
        if line_id is not None:
            normalized_line_id = _identifier(line_id, "line_id")

        active = tuple(
            grant
            for grant in self.grants
            if grant.is_active(production_date)
            and (normalized_line_id is None or grant.line_id == normalized_line_id)
        )
        if not active:
            raise ManufacturingAccessDenied("Manufacturing data scope is not authorized")
        return AuthorizedManufacturingQuery(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            production_date=production_date,
            requested_line_id=normalized_line_id,
            allowed_pairs=frozenset((grant.factory_id, grant.line_id) for grant in active),
        )


def demo_manufacturing_scope(
    *,
    tenant_id: str = "demo-tenant",
    user_id: str = "demo-user",
    line_ids: tuple[str, ...] = ("A", "B"),
    factory_id: str = "DEMO",
    valid_from: date = date(2026, 1, 1),
    valid_to: date = date(2026, 12, 31),
) -> ManufacturingDataScope:
    """测试和历史无归属 Run 使用的显式本地样本范围。"""

    return ManufacturingDataScope(
        tenant_id,
        user_id,
        tuple(ManufacturingLineGrant(factory_id, line, valid_from, valid_to) for line in line_ids),
    )
