"""确认状态值是明确的协议字符串，供 API 与持久化层共用。"""

from harness_core.domain.states import RunStatus, StepStatus


def test_run_status_is_explicit() -> None:
    assert RunStatus.WAITING_APPROVAL.value == "waiting_approval"
    assert StepStatus.COMPLETED.value == "completed"
