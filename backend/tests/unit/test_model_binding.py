"""M5.5 的持久模型身份规则；旧 Run 不会因部署开关改为外部模型。"""

from uuid import UUID

import pytest
from harness_core.application.model_binding import ModelBinding


def test_legacy_run_and_default_choice_resolve_to_local_demo() -> None:
    legacy = ModelBinding.from_record(None, None, None)
    default = ModelBinding.for_choice(
        "demo", enabled_provider="deepseek", enabled_model_name="deepseek-flash"
    )

    assert legacy == default == ModelBinding.demo()
    assert legacy.can_run_on(None)
    assert legacy.can_run_on("deepseek-flash")


def test_external_binding_requires_matching_worker_and_complete_record() -> None:
    external = ModelBinding.for_choice(
        "deepseek-flash", enabled_provider="deepseek", enabled_model_name="deepseek-flash"
    )

    assert external.provider == "deepseek"
    assert external.can_run_on("deepseek-flash")
    assert not external.can_run_on(None)
    assert not external.can_run_on("deepseek-v4-pro")
    assert (
        ModelBinding.from_record(external.provider, external.name, external.prompt_version)
        == external
    )
    with pytest.raises(ValueError, match="unsupported"):
        ModelBinding.from_record("deepseek", "deepseek-flash", None)
    with pytest.raises(ValueError, match="unavailable"):
        ModelBinding.for_choice(
            "deepseek-flash", enabled_provider="demo", enabled_model_name="deepseek-flash"
        )


def test_configured_prompt_requires_a_saved_agent_version_reference() -> None:
    prompt_id = str(UUID(int=2))
    agent_version_id = str(UUID(int=1))
    configured = ModelBinding.from_record(
        "deepseek", "deepseek-flash", f"prompt-{prompt_id}", agent_version_id
    )

    assert configured.agent_version_id == agent_version_id
    assert configured.prompt_version == f"prompt-{prompt_id}"
    with pytest.raises(ValueError, match="unsupported"):
        ModelBinding.from_record("deepseek", "deepseek-flash", f"prompt-{prompt_id}")
