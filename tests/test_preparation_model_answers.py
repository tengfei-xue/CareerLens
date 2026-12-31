"""Task-local answers create a review revision, never implicit model execution."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from cr_core.preparation_plans import CreatePreparationPlan, create_preparation_plan
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.research.model_plans import create_model_plan, decide_model_plan, get_model_plan
from cr_core.research.planning import PreparationBinding, ProfileInput
from cr_core.research.tasks import ResearchTaskError
from cr_core.research.user_interaction import get_task_interaction, save_task_answers
from cr_core.research.user_questions import UserAnswer
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_preparation_answer_schema import batch_config, pending_model
from test_preparation_execution import convert, preparation, source
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_source_publication import artifact as artifact
from test_task_user_interaction import request

pytestmark = pytest.mark.integration


def policy_for(db, identity, task, trusted):
    from cr_core.preparation_model_policy import PreparationModelPolicy

    return PreparationModelPolicy(
        account_id=UUID(task["snapshot"]["plan"]["model_consent"]["authorization"]["account_id"]),
        config=trusted,
        quota=quota(),
    )


def test_v5_plan_without_questions_can_be_confirmed(db, artifact):
    identity, baseline = preparation(db, identity=db.a.context)
    role = baseline["snapshot"]["role"]
    profile = replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=UUID("00000000-0000-4000-8000-000000000011"),
            expected_revision=baseline["snapshot"]["profile"]["revision"],
            content={"basics": {"summary": "LangGraph durable execution checkpoint recovery"}},
        ),
    )
    draft = create_preparation_plan(
        db.app,
        identity,
        CreatePreparationPlan(
            request_id=UUID("00000000-0000-4000-8000-000000000012"),
            role_id=UUID(role["id"]),
            role_revision=role["revision"],
            role_sha256=role["sha256"],
            profile_revision=profile["revision"],
            profile_sha256=profile["content_sha256"],
            deliverables=baseline["snapshot"]["deliverables"],
            time_budget_seconds=baseline["snapshot"]["time_budget_seconds"],
        ),
    )
    source(db, identity, artifact)
    reviewed = convert(db, identity, draft)["snapshot"]
    assert all(
        item["status"] == "related_background" for item in draft["snapshot"]["preparation_focus"]
    )

    trusted = batch_config()
    task = create_model_plan(
        db.app,
        identity,
        UUID("00000000-0000-4000-8000-000000000013"),
        ProfileInput.model_validate(reviewed["request"]),
        add_account(db),
        trusted,
        quota(),
        preparation=PreparationBinding.model_validate(reviewed["preparation"]),
    )
    assert task["snapshot"].get("answer_batches") is None
    assert get_task_interaction(db.app, identity, UUID(task["task_id"]))["available"] is False

    confirmed = decide_model_plan(
        db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed", trusted
    )

    assert confirmed["task_status"] == "queued"
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:r"),
                {"r": task["run_id"]},
            )
            == 1
        )


def test_v5_batches_advance_before_review_and_confirm_once(db, artifact):
    identity, task, trusted, questions = pending_model(
        db, artifact, model_config_factory=batch_config
    )
    task_id = UUID(task["task_id"])
    view = get_task_interaction(db.app, identity, task_id)
    assert view["interaction"]["batch_no"] == 1
    policy = policy_for(db, identity, task, trusted)
    first_command = request(view, final=True)
    first_receipt = save_task_answers(
        db.app, identity, task_id, first_command, submit=True, model_policy=policy
    )
    assert first_receipt["continuation"] == "answer_questions"
    assert first_receipt["next_batch_no"] == 2
    assert (
        save_task_answers(
            db.app, identity, task_id, first_command, submit=True, model_policy=policy
        )
        == first_receipt
    )

    follow_up = get_task_interaction(db.app, identity, task_id)
    assert follow_up["interaction"]["batch_no"] == 2
    assert follow_up["interaction"]["completed_batches"] == 1
    assert all(q["reason"] == "background_follow_up" for q in follow_up["interaction"]["questions"])
    second_command = request(
        follow_up,
        final=True,
        answers=[
            UserAnswer(question_id=q["id"], status="unsure")
            for q in follow_up["interaction"]["questions"]
        ],
    )
    final_receipt = save_task_answers(
        db.app, identity, task_id, second_command, submit=True, model_policy=policy
    )
    assert final_receipt["continuation"] == "review_plan"
    assert final_receipt["plan_revision"] == 2
    reviewed = get_model_plan(db.app, identity, task_id)
    assert [batch["batch_no"] for batch in reviewed["snapshot"]["answer_batches"]] == [1, 2]
    assert reviewed["task_status"] == "waiting_user"
    with db.owner.connect() as connection:
        for table in ("model_run_budgets", "model_run_consents", "research_outbox_events"):
            assert (
                connection.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE run_id=:r"), {"r": task["run_id"]}
                )
                == 0
            )
    decide_model_plan(db.app, identity, task_id, 2, reviewed["digest"], "confirmed", trusted)
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:r"),
                {"r": task["run_id"]},
            )
            == 1
        )


def test_model_answers_draft_and_idempotent_submit_return_to_review(db, artifact):
    identity, task, config, _ = pending_model(db, artifact)
    task_id = UUID(task["task_id"])
    policy = policy_for(db, identity, task, config)
    view = get_task_interaction(db.app, identity, task_id)
    assert view["continuation"] == "review_plan"
    saved = save_task_answers(db.app, identity, task_id, request(view), model_policy=policy)
    assert saved["interaction"]["submitted_at"] is None
    command = request(saved, final=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(
            pool.map(
                lambda _: save_task_answers(
                    db.app, identity, task_id, command, submit=True, model_policy=policy
                ),
                range(2),
            )
        )
    assert receipts[0] == receipts[1]
    assert receipts[0]["continuation"] == "review_plan"
    assert "event_id" not in receipts[0] and "delivery_no" not in receipts[0]
    reviewed = get_model_plan(db.app, identity, task_id)
    assert reviewed["revision"] == 2 and reviewed["task_status"] == "waiting_user"
    assert reviewed["digest"] == receipts[0]["plan_digest"] != task["digest"]
    assert reviewed["snapshot"]["answer_round"]["answers"] == [
        a.model_dump() for a in command.answers
    ]
    with db.owner.connect() as c:
        for table in (
            "model_run_budgets",
            "model_run_consents",
            "tool_operations",
            "research_outbox_events",
        ):
            assert (
                c.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE run_id=:r"), {"r": task["run_id"]}
                )
                == 0
            )
    decide_model_plan(db.app, identity, task_id, 2, reviewed["digest"], "confirmed", config)
    assert (
        save_task_answers(db.app, identity, task_id, command, submit=True, model_policy=policy)
        == receipts[0]
    )
    with pytest.raises(ResearchTaskError, match="interaction_already_submitted"):
        save_task_answers(
            db.app,
            identity,
            task_id,
            command.model_copy(update={"request_id": uuid4()}),
            submit=True,
            model_policy=policy,
        )


def test_stale_answers_do_not_revise_model_plan(db, artifact):
    identity, task, _, _ = pending_model(db, artifact)
    task_id = UUID(task["task_id"])
    view = get_task_interaction(db.app, identity, task_id)
    with pytest.raises(ResearchTaskError, match="interaction_version_conflict"):
        save_task_answers(
            db.app, identity, task_id, request(view, final=True, expected_version=99), submit=True
        )
    assert get_model_plan(db.app, identity, task_id)["digest"] == task["digest"]


def test_revised_plan_rebinds_consent_to_current_policy_account(db, artifact):
    from cr_core.preparation_model_policy import PreparationModelPolicy

    identity, task, trusted, _ = pending_model(db, artifact, model_config_factory=batch_config)
    task_id = UUID(task["task_id"])
    stale_account = UUID(task["snapshot"]["plan"]["model_consent"]["authorization"]["account_id"])
    current_account = add_account(
        db,
        workspace_id=identity.workspace_id,
        owner_actor_id=identity.actor_id,
        authorized_by=identity.actor_id,
    )
    policy = PreparationModelPolicy(account_id=current_account, config=trusted, quota=quota())

    receipt = None
    for _ in range(4):
        view = get_task_interaction(db.app, identity, task_id)
        receipt = save_task_answers(
            db.app, identity, task_id, request(view, final=True), submit=True, model_policy=policy
        )
        if receipt["continuation"] == "review_plan":
            break
    assert receipt is not None and receipt["continuation"] == "review_plan"

    reviewed = get_model_plan(db.app, identity, task_id)
    rebound = UUID(reviewed["snapshot"]["plan"]["model_consent"]["authorization"]["account_id"])
    assert rebound == current_account
    assert rebound != stale_account
    assert reviewed["revision"] == 2
    assert reviewed["digest"] == receipt["plan_digest"]

    confirmed = decide_model_plan(
        db.app, identity, task_id, 2, reviewed["digest"], "confirmed", trusted
    )
    assert confirmed["task_status"] == "queued"
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT account_id FROM model_run_consents WHERE run_id=:r"),
                {"r": task["run_id"]},
            )
            == current_account
        )


def test_plan_revision_keeps_completed_answer_batches(db, artifact):
    from cr_core.preparation_model_policy import PreparationModelPolicy
    from cr_core.research.model_plans import revise_model_plan
    from cr_core.research.planning import PlanContent

    identity, task, trusted, _ = pending_model(db, artifact, model_config_factory=batch_config)
    task_id = UUID(task["task_id"])
    account = UUID(task["snapshot"]["plan"]["model_consent"]["authorization"]["account_id"])
    policy = PreparationModelPolicy(account_id=account, config=trusted, quota=quota())
    for _ in range(4):
        view = get_task_interaction(db.app, identity, task_id)
        receipt = save_task_answers(
            db.app, identity, task_id, request(view, final=True), submit=True, model_policy=policy
        )
        if receipt["continuation"] == "review_plan":
            break
    assert receipt["continuation"] == "review_plan"

    reviewed = get_model_plan(db.app, identity, task_id)
    batches = reviewed["snapshot"]["answer_batches"]
    answer_round = reviewed["snapshot"].get("answer_round")
    assert batches
    content = PlanContent.model_validate(reviewed["snapshot"]["plan"]["content"])
    content.gap_questions = ["确认岗位要求与个人背景的差距"]
    revised = revise_model_plan(
        db.app,
        identity,
        task_id,
        reviewed["revision"],
        content,
        account,
        trusted,
        quota(),
    )

    assert revised["revision"] == reviewed["revision"] + 1
    assert revised["snapshot"]["answer_batches"] == batches
    assert revised["snapshot"].get("answer_round") == answer_round


def test_model_plan_submission_without_policy_never_keeps_stale_consent(db, artifact):
    from cr_core.preparation_model_policy import PreparationModelPolicy

    identity, task, trusted, _ = pending_model(db, artifact, model_config_factory=batch_config)
    task_id = UUID(task["task_id"])
    view = get_task_interaction(db.app, identity, task_id)
    policy = PreparationModelPolicy(
        account_id=UUID(task["snapshot"]["plan"]["model_consent"]["authorization"]["account_id"]),
        config=trusted,
        quota=quota(),
    )
    while view["interaction"]["batch_no"] < 3:
        save_task_answers(
            db.app, identity, task_id, request(view, final=True), submit=True, model_policy=policy
        )
        view = get_task_interaction(db.app, identity, task_id)
    assert view["interaction"]["batch_no"] == 3
    with pytest.raises(ResearchTaskError, match="preparation_model_unavailable"):
        save_task_answers(db.app, identity, task_id, request(view, final=True), submit=True)
    reviewed = get_model_plan(db.app, identity, task_id)
    assert reviewed["revision"] == 1
    assert reviewed["snapshot"].get("answer_batches") is None


@pytest.mark.parametrize("recover", [False, True])
def test_answered_model_report_publishes_and_recovers_without_second_call(
    db, artifact, monkeypatch, recover
):
    from cr_core.config import Settings
    from cr_core.preparation_execution import convert_preparation_plan
    from cr_core.research import model_v2_runtime, workflow
    from cr_core.research.model_planning import ConsentConfig
    from cr_core.research.model_plans import create_model_plan
    from cr_core.research.planning import PreparationBinding, ProfileInput
    from cr_core.research.preparation_answer_adapter import (
        ADAPTER_VERSION,
        PAYLOAD_VERSION,
        answer_artifact_hashes,
    )
    from cr_core.research.report import load_report
    from cr_core.research.tasks import claim_run
    from test_model_plan_consent import add_account, quota
    from test_preparation_execution import preparation, source
    from test_preparation_model_conversion import config as old_config
    from test_preparation_model_outputs import PreparationTransport

    identity, original = preparation(db, identity=db.a.context)
    _, _, store = source(db, identity, artifact)
    reviewed = convert_preparation_plan(db.app, identity, UUID(original["id"]), original["digest"])[
        "snapshot"
    ]
    value = old_config().model_dump()
    value.update(
        adapter_version=ADAPTER_VERSION, payload_version=PAYLOAD_VERSION, **answer_artifact_hashes()
    )
    config = ConsentConfig.model_validate(value)
    task_id = uuid4()
    task = create_model_plan(
        db.app,
        identity,
        task_id,
        ProfileInput.model_validate(reviewed["request"]),
        add_account(db),
        config,
        quota(),
        preparation=PreparationBinding.model_validate(reviewed["preparation"]),
    )
    view = get_task_interaction(db.app, identity, task_id)
    receipt = save_task_answers(
        db.app,
        identity,
        task_id,
        request(view, final=True),
        submit=True,
        model_policy=policy_for(db, identity, task, config),
    )
    decide_model_plan(db.app, identity, task_id, 2, receipt["plan_digest"], "confirmed", config)
    lease = claim_run(db.app, identity, UUID(task["run_id"]), "synthetic-answered-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    transport = PreparationTransport()
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr(workflow, "storage_client", lambda _: store.client)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", lambda: transport)
    publish = model_v2_runtime._publish
    if recover:

        def interrupted(*args, **kwargs):
            raise RuntimeError("synthetic interruption after answer result")

        monkeypatch.setattr(model_v2_runtime, "_publish", interrupted)
        with pytest.raises(RuntimeError, match="synthetic interruption"):
            workflow._execute_model_v2_claimed_run(db.app, identity, lease, settings)
        monkeypatch.setattr(model_v2_runtime, "_publish", publish)
    result = workflow.execute_claimed_run(db.app, identity, lease)
    assert result.get("report_id"), result
    assert transport.posts == 1
    supplements = [
        r["background_supplement"]
        for r in transport.document["preparation"]["requirements"]
        if "background_supplement" in r
    ]
    assert supplements and all(s["answer_status"] == "has_experience" for s in supplements)
    report = load_report(db.app, identity, task_id)
    assert report["body_json"]["adapter"] == ADAPTER_VERSION
    for section in report["body_json"]["preparation"]["sections"]:
        assert any(item.get("answer_status") == "has_experience" for item in section["items"])
    assert workflow.execute_claimed_run(db.app, identity, lease)["report_id"] == result["report_id"]
    assert transport.posts == 1
