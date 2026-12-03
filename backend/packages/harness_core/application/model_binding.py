"""Run 的非敏感模型身份；创建时固定，Worker 按记录恢复。"""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

ModelChoice = Literal["demo", "deepseek-flash", "deepseek-v4-pro"]
ModelProvider = Literal["demo", "deepseek"]

DEMO_MODEL_NAME = "manufacturing-demo"
DEMO_PROMPT_VERSION = "demo-rules-v1"
DEEPSEEK_PROMPT_VERSION = "m5.4-v1"


class ModelUnavailableError(ValueError):
    """已知模型不在当前部署的新 Run 可选列表中。"""


@dataclass(frozen=True, slots=True)
class ModelBinding:
    """模型身份和可选的已发布 Agent 版本引用均固定在 Run。"""

    provider: ModelProvider
    name: str
    prompt_version: str
    agent_version_id: str | None = None

    @classmethod
    def demo(cls) -> "ModelBinding":
        return cls("demo", DEMO_MODEL_NAME, DEMO_PROMPT_VERSION)

    @classmethod
    def requested(cls, choice: ModelChoice) -> "ModelBinding":
        """把协议中的已知选择转为身份；新建权限在调用方边界检查。"""
        if choice == "demo":
            return cls.demo()
        if choice not in {"deepseek-flash", "deepseek-v4-pro"}:
            raise ValueError("Unknown model choice")
        return cls("deepseek", choice, DEEPSEEK_PROMPT_VERSION)

    @classmethod
    def for_choice(
        cls,
        choice: ModelChoice,
        *,
        enabled_provider: ModelProvider,
        enabled_model_name: str,
    ) -> "ModelBinding":
        """外部模型需部署允许且请求显式选中，默认始终是 demo。"""
        binding = cls.requested(choice)
        if binding.provider == "demo":
            return binding
        if enabled_provider != "deepseek" or choice != enabled_model_name:
            raise ModelUnavailableError("Selected model is unavailable")
        return binding

    @classmethod
    def from_record(
        cls,
        provider: str | None,
        name: str | None,
        prompt_version: str | None,
        agent_version_id: str | None = None,
    ) -> "ModelBinding":
        """M5.5 以前的空三元组安全回退到本地规则模型。"""
        if agent_version_id is not None:
            try:
                normalized_id = str(UUID(agent_version_id))
            except ValueError as exc:
                raise ValueError("Run agent version binding is unsupported") from exc
            if (provider, name, prompt_version) == (
                "demo",
                DEMO_MODEL_NAME,
                DEMO_PROMPT_VERSION,
            ):
                return cls("demo", DEMO_MODEL_NAME, DEMO_PROMPT_VERSION, normalized_id)
            if (
                provider == "deepseek"
                and name in {"deepseek-flash", "deepseek-v4-pro"}
                and isinstance(prompt_version, str)
                and prompt_version.startswith("prompt-")
            ):
                try:
                    UUID(prompt_version.removeprefix("prompt-"))
                except ValueError as exc:
                    raise ValueError("Run model binding is unsupported") from exc
                return cls("deepseek", name, prompt_version, normalized_id)
            raise ValueError("Run model binding is unsupported")
        if provider is None and name is None and prompt_version is None:
            return cls.demo()
        if (provider, name, prompt_version) == (
            "demo",
            DEMO_MODEL_NAME,
            DEMO_PROMPT_VERSION,
        ):
            return cls.demo()
        if (
            provider == "deepseek"
            and name in {"deepseek-flash", "deepseek-v4-pro"}
            and prompt_version == DEEPSEEK_PROMPT_VERSION
        ):
            return cls("deepseek", name, prompt_version)
        raise ValueError("Run model binding is unsupported")

    @property
    def choice(self) -> ModelChoice:
        if self.provider == "demo":
            return "demo"
        if self.name == "deepseek-flash":
            return "deepseek-flash"
        if self.name == "deepseek-v4-pro":
            return "deepseek-v4-pro"
        raise ValueError("Run model binding is unsupported")

    def can_run_on(self, external_model_name: str | None) -> bool:
        """每个 Worker 都能运行 demo；外部 Run 需匹配配置的模型。"""
        return self.provider == "demo" or self.name == external_model_name
