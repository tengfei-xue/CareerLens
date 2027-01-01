"""Hermetic status projection regressions for failed-task retry eligibility."""

from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from cr_core.research import tasks
from cr_core.research.planning import PlanSnapshot, ProfileInput, generate_plan

SOURCE = "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a" * 40 + "/README.md"


def confirmed_profile_snapshot():
    request = ProfileInput.model_validate(
        {
            "goal": "合成岗位研究",
            "profile": [{"statement": "练习过事务", "evidence_status": "self_reported"}],
            "job": {"title": "合成后端岗位", "text": "事务与并发"},
            "source_urls": [SOURCE],
        }
    )
    return PlanSnapshot(
        request=request,
        plan={
            "revision": 1,
            "status": "confirmed",
            "content": generate_plan(request),
        },
    ).model_dump(mode="json")


def install_projection(monkeypatch, retry_input_snapshot, **overrides):
    actor_id = uuid4()
    row = {
        "id": uuid4(),
        "goal": "合成岗位研究",
        "status": "failed",
        "current_run_id": uuid4(),
        "version": 2,
        "cancel_requested": False,
        "pause_requested": False,
        "generation": 1,
        "parent_run_id": None,
        "run_status": "failed",
        "error_code": "worker_lost",
        "owner_id": actor_id,
        "input_schema": "profile-plan-v1",
        "task_model": False,
        "run_model": False,
        "graph_version": "research-v1",
        "retry_count": 0,
        "retry_report": False,
        "retry_operation": False,
        "retry_pending_outbox": False,
        "retry_answers_pending": False,
        "retry_budgets": 1,
        "retry_consents": 1,
        "recovery_attempts": 0,
        "recovery_last_attempt_at": None,
        "recovery_pending": False,
        "retry_input_snapshot": retry_input_snapshot,
    }
    row.update(overrides)
    statements = []

    class Session:
        def execute(self, statement, _parameters):
            statements.append(str(statement))
            result = SimpleNamespace()
            result.mappings = lambda: result
            result.one_or_none = lambda: row
            return result

    session = Session()
    monkeypatch.setattr(tasks, "workspace_session", lambda *_args: nullcontext(session))
    identity = SimpleNamespace(workspace_id=uuid4(), actor_id=actor_id)
    return identity, statements


def test_get_task_retry_status_uses_private_snapshot_projection(monkeypatch):
    confirmed = confirmed_profile_snapshot()
    identity, statements = install_projection(monkeypatch, confirmed)

    result = tasks.get_task(object(), identity, uuid4())

    assert result["status"] == result["run_status"] == "failed"
    assert result["retry_available"] is True
    assert "retry_input_snapshot" not in result
    assert "input_snapshot" not in result
    assert len(statements) == 1
    assert (
        "CASE WHEN t.status IN ('paused','failed') THEN r.input_snapshot END AS retry_input_snapshot"
        in statements[0]
    )

    invalid_budget = deepcopy(confirmed)
    invalid_budget["plan"]["content"]["budget"]["timeout_seconds"] = True
    identity, _ = install_projection(monkeypatch, invalid_budget)

    assert tasks.get_task(object(), identity, uuid4())["retry_available"] is False


def test_v2_configuration_failure_is_retryable_but_unknown_outcome_is_not(monkeypatch):
    snapshot = confirmed_profile_snapshot()
    snapshot["schema_version"] = "profile-plan-v2"
    snapshot["plan"]["model_consent"] = {"consent_version": "model-consent-v1"}
    v2 = {
        "input_schema": "profile-plan-v2",
        "graph_version": "research-model-v2",
        "task_model": True,
        "run_model": True,
    }
    identity, _ = install_projection(
        monkeypatch,
        snapshot,
        error_code="model_config_mismatch",
        **v2,
    )
    assert tasks.get_task(object(), identity, uuid4())["retry_available"] is True

    identity, _ = install_projection(
        monkeypatch,
        snapshot,
        error_code="model_result_unknown",
        **v2,
    )
    assert tasks.get_task(object(), identity, uuid4())["retry_available"] is False


def test_v2_retry_requires_parent_budget_and_consent(monkeypatch):
    snapshot = confirmed_profile_snapshot()
    snapshot["schema_version"] = "profile-plan-v2"
    snapshot["plan"]["model_consent"] = {"consent_version": "model-consent-v1"}
    v2 = {
        "input_schema": "profile-plan-v2",
        "graph_version": "research-model-v2",
        "task_model": True,
        "run_model": True,
        "error_code": "model_config_mismatch",
    }
    identity, _ = install_projection(monkeypatch, snapshot, retry_budgets=0, **v2)
    assert tasks.get_task(object(), identity, uuid4())["retry_available"] is False

    identity, _ = install_projection(monkeypatch, snapshot, retry_consents=0, **v2)
    assert tasks.get_task(object(), identity, uuid4())["retry_available"] is False


def test_v1_non_worker_failure_is_not_retryable_and_does_not_raise(monkeypatch):
    identity, _ = install_projection(
        monkeypatch,
        confirmed_profile_snapshot(),
        error_code="read_failure",
    )
    assert tasks.get_task(object(), identity, uuid4())["retry_available"] is False
