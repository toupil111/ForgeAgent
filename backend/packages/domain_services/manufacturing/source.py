"""制造数据来源批次与可持久化证据。"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Generic, TypeVar

_RecordT = TypeVar("_RecordT")


def _text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


@dataclass(frozen=True, slots=True)
class ManufacturingSourceEvidence:
    """一次只读响应的最小来源事实，不包含请求参数、正文或凭据。"""

    system: str
    dataset: str
    snapshot_id: str
    generated_at: datetime
    record_count: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "system", _text(self.system, "system"))
        object.__setattr__(self, "dataset", _text(self.dataset, "dataset"))
        object.__setattr__(self, "snapshot_id", _text(self.snapshot_id, "snapshot_id"))
        if not isinstance(self.generated_at, datetime) or self.generated_at.tzinfo is None:
            raise ValueError("generated_at must be timezone-aware")
        object.__setattr__(self, "generated_at", self.generated_at.astimezone(UTC))
        if type(self.record_count) is not int or self.record_count < 0:
            raise ValueError("record_count must be a non-negative integer")

    def metadata(self) -> dict[str, object]:
        """Tool Step 只保存可核对元数据，不复制外部响应正文。"""

        return {
            "system": self.system,
            "dataset": self.dataset,
            "snapshot_id": self.snapshot_id,
            "generated_at": self.generated_at.isoformat().replace("+00:00", "Z"),
            "record_count": self.record_count,
        }


@dataclass(frozen=True, slots=True)
class ManufacturingRecordBatch(Generic[_RecordT]):
    """领域记录与产生它们的只读来源证据保持在同一返回值中。"""

    records: tuple[_RecordT, ...]
    sources: tuple[ManufacturingSourceEvidence, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.records, tuple):
            raise ValueError("records must be a tuple")
        if not isinstance(self.sources, tuple) or any(
            not isinstance(item, ManufacturingSourceEvidence) for item in self.sources
        ):
            raise ValueError("sources must be a tuple of ManufacturingSourceEvidence")
        keys = [(item.system, item.dataset, item.snapshot_id) for item in self.sources]
        if len(keys) != len(set(keys)):
            raise ValueError("source evidence must be unique")


def merge_source_evidence(
    *groups: tuple[ManufacturingSourceEvidence, ...],
) -> tuple[ManufacturingSourceEvidence, ...]:
    """按稳定键去重，保证 Tool JSON 与 Excel 的来源顺序可复现。"""

    merged: dict[tuple[str, str, str], ManufacturingSourceEvidence] = {}
    for group in groups:
        for item in group:
            merged[(item.system, item.dataset, item.snapshot_id)] = item
    return tuple(
        merged[key] for key in sorted(merged, key=lambda value: (value[0], value[1], value[2]))
    )


def demo_source_evidence(dataset: str, record_count: int) -> ManufacturingSourceEvidence:
    """内存样本也显式标记来源，避免与 M7.2 测试系统结果混淆。"""

    return ManufacturingSourceEvidence(
        system="demo",
        dataset=dataset,
        snapshot_id="demo-2026-v1",
        generated_at=datetime(2026, 12, 1, tzinfo=UTC),
        record_count=record_count,
    )
