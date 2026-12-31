from cr_core.research.tasks import task_failure_contract


def test_model_key_failures_have_actionable_stable_user_contracts():
    required = task_failure_contract("failed", "model_key_required")
    invalid = task_failure_contract("failed", "model_key_invalid")

    assert set(required) == {"code", "title", "message", "next_step"}
    assert required["code"] == "model_key_required"
    assert required["next_step"].startswith("打开模型设置")
    assert invalid["code"] == "model_key_invalid"
    assert invalid["next_step"].startswith("打开模型设置")
    assert required != invalid
    assert task_failure_contract("running", "model_key_required") is None
    assert task_failure_contract("failed", None) is None


def test_unknown_failure_code_never_becomes_untrusted_user_copy():
    failure = task_failure_contract("failed", "private-internal-detail")

    assert failure["code"] == "task_failed"
    assert "private-internal-detail" not in str(failure)
