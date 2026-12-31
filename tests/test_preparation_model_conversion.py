"""Real transactional conversion, with synthetic authorization and no provider requests."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from cr_core.preparation_execution import convert_preparation_plan
from cr_core.research.model_planning import ConsentConfig
from cr_core.research.model_plans import ModelPlanError, decide_model_plan
from cr_core.research.preparation_adapter import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    preparation_artifact_hashes,
)
from cr_core.research.preparation_answer_adapter import ADAPTER_VERSION as ANSWER_ADAPTER_VERSION
from cr_core.research.preparation_answer_adapter import PAYLOAD_VERSION as ANSWER_PAYLOAD_VERSION
from cr_core.research.preparation_answer_adapter import answer_artifact_hashes
from cr_core.research.user_interaction import get_task_interaction
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_preparation_execution import outbox_count, preparation, source
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


def config():
    value = synthetic_config().model_dump()
    value.update(
        adapter_version=ADAPTER_VERSION,
        payload_version=PAYLOAD_VERSION,
        **preparation_artifact_hashes(),
    )
    return ConsentConfig.model_validate(value)


def answer_config():
    return ConsentConfig.model_validate(
        config().model_dump()
        | dict(
            adapter_version=ANSWER_ADAPTER_VERSION,
            payload_version=ANSWER_PAYLOAD_VERSION,
            **answer_artifact_hashes(),
        )
    )


def test_model_conversion_exposes_questions_before_dispatch(db, artifact):
    identity, draft = preparation(db, identity=db.a.context)
    source(db, identity, artifact)
    plan = convert_preparation_plan(
        db.app,
        identity,
        UUID(draft["id"]),
        draft["digest"],
        model_account_id=add_account(db),
        model_config=answer_config(),
        model_quota=quota(),
    )
    view = get_task_interaction(db.app, identity, UUID(plan["task_id"]))
    assert view["continuation"] == "review_plan"
    assert view["interaction"]["questions"]
    assert outbox_count(db, plan) == 0


def test_model_conversion_is_atomic_idempotent_and_requires_confirmation(db, artifact):
    identity, draft = preparation(db, identity=db.a.context)
    published, _, _ = source(db, identity, artifact)
    trusted = dict(model_account_id=add_account(db), model_config=config(), model_quota=quota())

    def convert():
        return convert_preparation_plan(
            db.app, identity, UUID(draft["id"]), draft["digest"], **trusted
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: convert(), range(2)))
    assert first == second
    snapshot = first["snapshot"]
    assert snapshot["schema_version"] == "profile-plan-v2"
    assert snapshot["preparation"]["draft_id"] == draft["id"]
    assert snapshot["preparation"]["source_version_ids"] == [str(published.source_version_id)]
    assert snapshot["plan"]["model_consent"]["processing"]["adapter_version"] == ADAPTER_VERSION
    assert first["task_status"] == "waiting_user"
    assert outbox_count(db, first) == 0
    task_id = UUID(first["task_id"])
    confirmed = decide_model_plan(
        db.app, identity, task_id, 1, first["digest"], "confirmed", trusted["model_config"]
    )
    assert confirmed["task_status"] == "queued"
    assert outbox_count(db, first) == 1
    replay = convert()
    assert replay["snapshot"]["plan"]["status"] == "confirmed"
    assert replay["digest"] == first["digest"]
    assert outbox_count(db, first) == 1


def test_invalid_account_conversion_rolls_back_without_orphan_task(db, artifact):
    identity, draft = preparation(db, identity=db.a.context)
    source(db, identity, artifact)
    with pytest.raises(ModelPlanError, match="model_authorization_not_found"):
        convert_preparation_plan(
            db.app,
            identity,
            UUID(draft["id"]),
            draft["digest"],
            model_account_id=uuid4(),
            model_config=config(),
            model_quota=quota(),
        )
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_tasks WHERE workspace_id=:w"),
                {"w": identity.workspace_id},
            )
            == 0
        )
