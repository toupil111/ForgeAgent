"""HTTP 层的模型选择：只暴露部署允许的非密钥模型身份。"""

from harness_core.application.model_binding import ModelBinding, ModelChoice

from forgeagent_api.config import get_settings

_EXTERNAL_DISCLOSURE = "会向外部模型发送本轮输入、所选历史和工具结果。"


def available_model_options() -> list[dict[str, str | bool | None]]:
    """规则演示始终可选；外部模型一次只公开部署配置的那个。"""
    settings = get_settings()
    options: list[dict[str, str | bool | None]] = [
        {"id": "demo", "label": "本地规则演示", "external": False, "disclosure": None}
    ]
    if settings.model_provider == "deepseek":
        options.append(
            {
                "id": settings.model_name,
                "label": settings.model_name,
                "external": True,
                "disclosure": _EXTERNAL_DISCLOSURE,
            }
        )
    return options


def resolve_model_binding(choice: ModelChoice) -> ModelBinding:
    """请求只能选已部署模型；任意供应商、端点和密钥都不属于请求协议。"""
    settings = get_settings()
    return ModelBinding.for_choice(
        choice,
        enabled_provider=settings.model_provider,
        enabled_model_name=settings.model_name,
    )


def allowed_external_model_name() -> str | None:
    """给会话事务判断新建资格；旧 Run 的同键重试可先复用原绑定。"""
    settings = get_settings()
    return settings.model_name if settings.model_provider == "deepseek" else None
