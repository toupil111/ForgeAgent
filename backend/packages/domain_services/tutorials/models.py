"""Deterministic tutorial contracts; no model may invent or reorder steps."""

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TutorialAction = Literal["start", "next", "repeat", "why", "back", "confirm"]
RiskLevel = Literal["low", "medium", "high", "critical"]
_START = re.compile(r"设备教程\s+([A-Za-z0-9][A-Za-z0-9_.-]{0,63})\s+(.{2,200})", re.DOTALL)
_CONFIRM = re.compile(r"确认安全条件\s+([A-Z0-9]{8})")
_ACTIONS: dict[str, TutorialAction] = {
    "下一步": "next",
    "重复": "repeat",
    "为什么": "why",
    "返回上一步": "back",
}


class TutorialCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: TutorialAction
    asset_code: str | None = None
    question: str | None = None
    confirmation_token: str | None = None


class TutorialStepInput(BaseModel):
    """Admin selects source chunks and declares code-enforced risk metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1, max_length=200)
    chunk_ordinal: int = Field(ge=0)
    risk_level: RiskLevel = "low"
    required_ppe: list[str] = Field(default_factory=list, max_length=20)
    requires_shutdown: bool = False
    requires_loto: bool = False
    confirmation_prompt: str | None = Field(default=None, min_length=2, max_length=300)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Step title must not be blank")
        return normalized

    @field_validator("required_ppe")
    @classmethod
    def normalize_ppe(cls, value: list[str]) -> list[str]:
        normalized = [" ".join(item.split()) for item in value]
        if any(not item or len(item) > 100 for item in normalized):
            raise ValueError("PPE names must contain 1-100 visible characters")
        if len(set(normalized)) != len(normalized):
            raise ValueError("PPE names must be unique")
        return normalized

    @model_validator(mode="after")
    def validate_safety_gate(self) -> "TutorialStepInput":
        if self.risk_level in {"high", "critical"} and (
            not self.required_ppe
            or not self.requires_shutdown
            or not self.requires_loto
            or self.confirmation_prompt is None
        ):
            raise ValueError(
                "High-risk steps require PPE, shutdown, lockout/tagout and confirmation"
            )
        return self


class TutorialStepView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tutorial_title: str
    asset_code: str
    manufacturer: str
    equipment_model: str
    ordinal: int = Field(ge=1)
    total_steps: int = Field(ge=1)
    title: str
    instruction: str
    risk_level: RiskLevel
    required_ppe: list[str]
    requires_shutdown: bool
    requires_loto: bool
    confirmation_prompt: str | None
    document_title: str
    version_number: int = Field(ge=1)
    original_filename: str
    chunk_ordinal: int = Field(ge=0)
    source_content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def validate_source_hash(self) -> "TutorialStepView":
        if hashlib.sha256(self.instruction.encode()).hexdigest() != self.source_content_sha256:
            raise ValueError("Tutorial step source hash is invalid")
        return self

    @property
    def requires_confirmation(self) -> bool:
        return self.risk_level in {"high", "critical"}


def parse_tutorial_command(value: str) -> TutorialCommand | None:
    """Accept only the fixed command grammar; surrounding instructions are rejected."""

    normalized = " ".join(value.strip().split())
    if normalized in _ACTIONS:
        return TutorialCommand(action=_ACTIONS[normalized])
    start = _START.fullmatch(normalized)
    if start is not None:
        return TutorialCommand(
            action="start",
            asset_code=start.group(1),
            question=" ".join(start.group(2).split()),
        )
    confirmation = _CONFIRM.fullmatch(normalized)
    if confirmation is not None:
        return TutorialCommand(action="confirm", confirmation_token=confirmation.group(1))
    return None


def format_tutorial_step(
    step: TutorialStepView,
    *,
    action: TutorialAction,
    blocked: bool,
    confirmation_token: str | None = None,
) -> str:
    """Render only saved source text and deterministic safety metadata."""

    heading = "为什么要这样做" if action == "why" else f"步骤 {step.ordinal}/{step.total_steps}"
    lines = [
        f"教程：{step.tutorial_title}",
        f"设备：{step.asset_code} · {step.manufacturer} {step.equipment_model}",
        f"{heading} · {step.title}",
        step.instruction,
        (
            f"来源：[T{step.ordinal}] {step.document_title} · V{step.version_number} · "
            f"{step.original_filename} · 片段 {step.chunk_ordinal + 1} · "
            f"SHA-256 {step.source_content_sha256[:12]}"
        ),
        f"风险等级：{step.risk_level}",
    ]
    if step.requires_confirmation:
        lines.extend(
            [
                "安全前置：PPE " + "、".join(step.required_ppe),
                "必须停机：是；必须执行上锁挂牌（LOTO）：是。",
                f"现场确认：{step.confirmation_prompt}",
                "确认只记录你的自我声明，不代表 ForgeAgent 已检测现场状态；"
                "请服从企业规程、持证要求和现场负责人决定。",
            ]
        )
        if blocked and confirmation_token is not None:
            lines.append(f"继续前请输入：确认安全条件 {confirmation_token}")
        elif not blocked:
            lines.append("本步骤安全确认已记录；现场条件变化时必须停止并重新确认。")
    else:
        lines.append("可使用“下一步、重复、为什么、返回上一步”继续学习。")
    return "\n".join(lines)
