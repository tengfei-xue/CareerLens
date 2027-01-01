"""Focused v2 recovery/runtime checks against isolated PostgreSQL."""

import asyncio
import json

import pytest
from cr_core.research.generation import GenerationError
from cr_core.research.ledger_coordinator import start_operation
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.model_v2 import evidence_items, seal_evidence
from cr_core.research.model_v2_runtime import (
    _prepare,
    execute_v2_once,
    publish_v2,
    run_v2_once,
    sealed_evidence_id,
)
from cr_core.research.report import load_published_report
from cr_core.research.tasks import (
    ResearchTaskError,
    claim_run,
    fail_expired_run,
    mark_run_finished,
    request_cancel,
    request_pause,
    resume_task,
)
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_graph_adapter import prepare as prepare_operation
from test_model_planning import synthetic_config

pytestmark = pytest.mark.integration


class StaticTransport:
    def __init__(self, text: str):
        self.text = text
        self.posts = 0

    async def send(self, payload, config):
        self.posts += 1
        return json.dumps(
            {
                "model": config.model,
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "function": {
                                        "name": "submit_research_report",
                                        "arguments": json.dumps(
                                            {
                                                "claims": [
                                                    {
                                                        "kind": "extract",
                                                        "text": self.text,
                                                        "citations": [{"evidence_id": "e1"}],
                                                    }
                                                ],
                                                "unknowns": [],
                                            },
                                            ensure_ascii=False,
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
            ensure_ascii=False,
        ).encode()


class UnknownTransport:
    posts = 0

    async def send(self, payload, config):
        self.posts += 1
        raise GenerationError("model_timeout_unknown", outcome="unknown")


class RejectedTransport:
    def __init__(self):
        self.posts = 0

    async def send(self, payload, config):
        self.posts += 1
        raise GenerationError("model_output_rejected", outcome="rejected")


def test_v2_run_publishes_once_and_reuses_without_post(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    reference = source.refs[0]
    transport = StaticTransport(reference.text)
    result = asyncio.run(
        run_v2_once(
            db.app,
            db.a.context,
            run.lease,
            transport,
            references=(reference,),
        )
    )
    assert result.status == "succeeded"
    assert transport.posts == 1
    published = load_published_report(db.app, db.a.context, run.run_id)
    assert published["report_id"] == result.report_id

    def fail_after_publication(step, state):
        if step == "return_published":
            raise RuntimeError("synthetic checkpoint write failed after publication")

    reused = asyncio.run(
        run_v2_once(db.app, db.a.context, run.lease, transport, checkpoint=fail_after_publication)
    )
    assert reused.report_id == result.report_id
    assert transport.posts == 1

    with pytest.raises(DBAPIError, match="model publication conflict"):
        publish_v2(
            db.app,
            db.a.context,
            run.lease,
            result.operation_id,
            "0" * 64,
            sealed_evidence_id(db.app, db.a.context, run.run_id),
        )


def test_v2_rejected_result_is_failed_and_never_retried(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    transport = RejectedTransport()
    with pytest.raises(GenerationError, match="model_output_rejected"):
        asyncio.run(
            run_v2_once(
                db.app,
                db.a.context,
                run.lease,
                transport,
                references=(source.refs[0],),
            )
        )

    with db.owner.connect() as conn:
        before = conn.execute(
            text(
                "SELECT o.status,o.error_code,a.status AS attempt_status,u.cost_status "
                "FROM tool_operations o "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id "
                "WHERE o.run_id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert tuple(before) == ("FAILED", "model_output_rejected", "FAILED", "UNKNOWN")

    result = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport))
    assert result.status == "failed"
    assert result.error_code == "model_output_rejected"
    assert transport.posts == 1


@pytest.mark.parametrize(
    ("control", "error"),
    ((request_pause, "task_paused"), (request_cancel, "task_cancelled")),
    ids=("pause", "cancel"),
)
def test_v2_control_request_wins_before_seal_or_operation(db, control, error):
    run = confirmed_run(db)
    control(db.app, db.a.context, run.task_id)

    with pytest.raises(ResearchTaskError, match=error):
        asyncio.run(
            run_v2_once(
                db.app,
                db.a.context,
                run.lease,
                StaticTransport("unreachable"),
            )
        )

    with db.owner.connect() as conn:
        counts = conn.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM model_run_evidence_seals WHERE run_id=:run), "
                "(SELECT count(*) FROM tool_operations WHERE run_id=:run)"
            ),
            {"run": run.run_id},
        ).one()
    assert counts == (0, 0)
    mark_run_finished(db.app, db.a.context, run.lease, "failed", "test_control_request")


def test_v2_unknown_keeps_hold_and_never_retries(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    transport = UnknownTransport()
    with pytest.raises(GenerationError, match="model_timeout_unknown"):
        asyncio.run(
            run_v2_once(
                db.app,
                db.a.context,
                run.lease,
                transport,
                references=(source.refs[0],),
            )
        )
    with db.owner.connect() as conn:
        before = conn.execute(
            text(
                "SELECT o.status,a.held_cost_micro FROM tool_operations o "
                "JOIN model_budget_accounts a ON a.id=o.account_id WHERE o.run_id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert before.status == "UNKNOWN"
    result = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport))
    assert result.status == "reconciling"
    assert result.error_code == "model_result_unknown"
    assert transport.posts == 1
    with db.owner.connect() as conn:
        after = conn.execute(
            text(
                "SELECT o.status,a.held_cost_micro FROM tool_operations o "
                "JOIN model_budget_accounts a ON a.id=o.account_id WHERE o.run_id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert after == before


def test_v2_expired_lease_does_not_mark_started_before_deadline(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepared = prepare_operation(db, run, items)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)

    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:run"
            ),
            {"run": run.run_id},
        )
    assert fail_expired_run(db.app, db.a.context, run.run_id) is False
    with db.owner.connect() as conn:
        row = conn.execute(
            text(
                "SELECT o.status,a.status AS attempt_status,u.cost_status,"
                "m.blocked,m.held_cost_micro "
                "FROM tool_operations o "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id "
                "JOIN model_budget_accounts m ON m.id=o.account_id "
                "WHERE o.id=:operation"
            ),
            {"operation": prepared.operation_id},
        ).one()
    assert row.status == "STARTED"
    assert row.attempt_status == "STARTED"
    assert row.cost_status == "RESERVED"
    assert row.blocked is False
    assert row.held_cost_micro > 0


def test_v2_started_operation_is_not_resent(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepared = prepare_operation(db, run, items)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)
    transport = StaticTransport("unreachable")

    result = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport))

    assert result.status == "started"
    assert result.operation_id == prepared.operation_id
    assert transport.posts == 0
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT status FROM tool_operations WHERE id=:operation"),
                {"operation": prepared.operation_id},
            )
            == "STARTED"
        )


@pytest.mark.parametrize(
    ("control", "error"),
    ((request_pause, "task_paused"), (request_cancel, "task_cancelled")),
    ids=("pause", "cancel"),
)
def test_v2_control_request_blocks_prepared_resend(db, control, error):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepared = prepare_operation(db, run, items)
    control(db.app, db.a.context, run.task_id)
    transport = StaticTransport("unreachable")

    with pytest.raises(ResearchTaskError, match=error):
        asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport))

    assert transport.posts == 0
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT status FROM tool_operations WHERE id=:operation"),
                {"operation": prepared.operation_id},
            )
            == "PREPARED"
        )
    mark_run_finished(db.app, db.a.context, run.lease, "failed", "test_control_request")


def test_v2_prepared_operation_resumes_into_single_post(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, _, _, _ = _prepare(db.app, db.a.context, run.lease, snapshot, source.refs)
    transport = StaticTransport(source.refs[0].text)

    result = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport))

    assert result.status == "succeeded"
    assert result.operation_id == prepared.operation_id
    assert transport.posts == 1
    assert load_published_report(db.app, db.a.context, run.run_id)["report_id"] == result.report_id


@pytest.mark.parametrize(
    ("control", "error", "terminal"),
    (
        (request_pause, "task_paused", "paused"),
        (request_cancel, "task_cancelled", "cancelled"),
    ),
    ids=("pause", "cancel"),
)
def test_v2_control_between_finish_and_publish_keeps_succeeded_result(db, control, error, terminal):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, prepared_report, config, _ = _prepare(
        db.app, db.a.context, run.lease, snapshot, source.refs
    )
    asyncio.run(
        execute_v2_once(
            db.app,
            db.a.context,
            run.lease,
            prepared,
            prepared_report,
            config,
            StaticTransport(source.refs[0].text),
            restore_quote=lambda ref: ref.text,
        )
    )
    control(db.app, db.a.context, run.task_id)

    with pytest.raises(ResearchTaskError, match=error):
        asyncio.run(run_v2_once(db.app, db.a.context, run.lease, StaticTransport("unreachable")))

    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM model_report_publications WHERE run_id=:run"),
                {"run": run.run_id},
            )
            == 0
        )
        assert (
            conn.scalar(
                text("SELECT status FROM tool_operations WHERE run_id=:run"),
                {"run": run.run_id},
            )
            == "SUCCEEDED"
        )
    mark_run_finished(db.app, db.a.context, run.lease, terminal, error)

    if terminal == "cancelled":
        # Cancellation is terminal: the succeeded result stays unpublished and
        # the task cannot be resumed.
        with pytest.raises(ResearchTaskError, match="task_not_resumable"):
            resume_task(db.app, db.a.context, run.task_id)
        return

    resume_task(db.app, db.a.context, run.task_id)
    resumed = claim_run(
        db.app,
        db.a.context,
        run.run_id,
        "v2-adapter-worker",
        expected_delivery_no=1,
    )
    retry = StaticTransport("unreachable")
    recovered = asyncio.run(run_v2_once(db.app, db.a.context, resumed, retry))
    assert recovered.status == "succeeded"
    assert recovered.operation_id == prepared.operation_id
    assert retry.posts == 0


def test_generation_config_denies_network_and_key_by_default():
    # The durable consent is authoritative: a False consent never grants network
    # access, and no key is even read from the environment.
    from cr_core.research.model_v2_runtime import _generation_config

    config = synthetic_config().model_dump(mode="json")
    built = _generation_config(config)
    assert built.allow_network is False
    assert built.api_key is None


def test_generation_config_opt_in_without_a_key_fails_closed(monkeypatch):
    # An explicit consent enables network use, but a missing chat_api_key must
    # still stop the send rather than fall back to an unauthenticated call.
    from types import SimpleNamespace

    from cr_core.research.model_v2_runtime import _generation_config

    monkeypatch.setattr(
        "cr_core.research.model_v2_runtime.get_settings",
        lambda: SimpleNamespace(
            chat_provider="zhipu", chat_model=None, chat_base_url=None, chat_api_key=None
        ),
    )
    config = synthetic_config().model_dump(mode="json")
    config.update(provider="zhipu", model="glm-5.3-flash", allow_network=True)
    built = _generation_config(config)
    assert built.allow_network is True
    assert built.api_key is None


def test_generation_config_reads_the_generic_platform_key(monkeypatch):
    from types import SimpleNamespace

    from cr_core.research.model_v2_runtime import _generation_config
    from pydantic import SecretStr

    monkeypatch.setattr(
        "cr_core.research.model_v2_runtime.get_settings",
        lambda: SimpleNamespace(
            chat_provider="zhipu",
            chat_model=None,
            chat_base_url=None,
            chat_api_key=SecretStr("synthetic-platform-key"),
        ),
    )
    config = synthetic_config().model_dump(mode="json")
    config["allow_network"] = True
    config.update(provider="zhipu", model="glm-5.3-flash")
    built = _generation_config(config)
    assert built.api_key.get_secret_value() == "synthetic-platform-key"


def test_generation_config_ignores_non_boolean_consent_values():
    # Only a literal JSON boolean true grants network use; truthy look-alikes do not.
    from cr_core.research.model_v2_runtime import _generation_config

    config = synthetic_config().model_dump(mode="json")
    for value in (1, "true", None, [], {"allow": True}):
        config["allow_network"] = value
        assert _generation_config(config).allow_network is False


def test_platform_key_cannot_follow_a_previous_provider(monkeypatch):
    from types import SimpleNamespace

    from cr_core.research.model_v2_runtime import _generation_config
    from pydantic import SecretStr

    settings = SimpleNamespace(
        chat_provider="qiniu", chat_api_key=SecretStr("synthetic-platform-key")
    )
    monkeypatch.setattr("cr_core.research.model_v2_runtime.get_settings", lambda: settings)
    config = synthetic_config().model_dump(mode="json")
    config.update(provider="zhipu", model="glm-5.3-flash", allow_network=True)
    with pytest.raises(GenerationError, match="model_provider_changed") as error:
        _generation_config(config)
    assert error.value.outcome == "not_sent"


@pytest.mark.parametrize("slow_step", ["collect_retrieve", "invoke_model"])
def test_elapsed_task_budget_is_checked_after_slow_retrieval_or_final_checkpoint(
    db, monkeypatch, slow_step
):
    import time
    from types import SimpleNamespace

    from cr_core.research import model_v2_runtime, run_leases

    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    transport = StaticTransport(source.refs[0].text)
    real_clock = time.monotonic
    elapsed = 0
    clock = SimpleNamespace(monotonic=lambda: real_clock() + elapsed)
    monkeypatch.setattr(run_leases, "time", clock)
    monkeypatch.setattr(model_v2_runtime, "time", clock)

    def checkpoint(step, state):
        nonlocal elapsed
        if step == slow_step:
            elapsed = run.lease.budget.get("timeout_seconds", 1200) + 1

    with pytest.raises(ResearchTaskError, match="task_timeout"):
        asyncio.run(
            run_v2_once(
                db.app,
                db.a.context,
                run.lease,
                transport,
                references=(source.refs[0],),
                checkpoint=checkpoint,
            )
        )
    assert transport.posts == 0
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM tool_attempts WHERE run_id=:r"), {"r": run.run_id}
            )
            == 0
        )
