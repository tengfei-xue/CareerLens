import json
from uuid import UUID, uuid4

import pytest
from cr_core.personal_deletion import erase_personal_data, preview_personal_deletion
from cr_core.personal_export import export_personal_data
from cr_core.preparation import PreparationError, get_role_preparation_context
from cr_core.preparation_execution import convert_preparation_plan
from cr_core.preparation_plans import (
    CreatePreparationPlan,
    PreparationPlanError,
    create_preparation_plan,
)
from cr_core.requirement_decisions import (
    RequirementDecision,
    RequirementDecisionError,
    SaveRequirementDecision,
    current_decision,
    requirement_sha256,
    save_requirement_decision,
)
from cr_core.roles import save_role
from pydantic import ValidationError
from sqlalchemy import text
from test_database import db as db
from test_personal_export import profile
from test_roles import new_identity, role_request


def comparison():
    return {
        "role_id": str(uuid4()),
        "role_revision": 3,
        "role_sha256": "a" * 64,
        "profile_revision": 5,
        "profile_sha256": "b" * 64,
    }


def requirement():
    return {
        "line": 2,
        "source_line": 8,
        "text": "PostgreSQL 查询优化",
        "priority": "required",
    }


def test_requirement_hash_is_stable_and_bound_to_the_exact_role_requirement():
    context = comparison()
    item = requirement()

    digest = requirement_sha256(context, item)

    assert digest == requirement_sha256(context, item)
    assert digest != requirement_sha256(context, {**item, "text": "PostgreSQL"})
    assert digest != requirement_sha256({**context, "profile_revision": 6}, item)


@pytest.mark.parametrize("status", ["has_experience", "no_experience", "unsure"])
def test_decisions_require_a_real_description_for_self_reported_experience(status):
    payload = {"status": status, "detail": "我负责过慢查询排查"}
    if status == "has_experience":
        payload["detail"] = "参与过查询优化"
    decision = RequirementDecision.model_validate(payload)
    assert decision.status == status


def test_experience_cannot_be_confirmed_without_a_description():
    with pytest.raises(ValidationError):
        RequirementDecision.model_validate({"status": "has_experience", "detail": " "})


def test_cleared_decision_has_no_detail_and_is_not_current():
    assert RequirementDecision.model_validate({"status": None, "detail": " "}).status is None
    with pytest.raises(ValidationError):
        RequirementDecision.model_validate({"status": None, "detail": "仍有内容"})
    context = comparison()
    item = requirement()
    row = {
        "role_revision": context["role_revision"],
        "role_sha256": context["role_sha256"],
        "profile_revision": context["profile_revision"],
        "profile_sha256": context["profile_sha256"],
        "requirement_sha256": requirement_sha256(context, item),
        "revision": 3,
        "status": "cleared",
        "detail": "",
    }
    assert current_decision(row, context, item) is None


def test_decisions_reject_unknown_status_and_unexpected_fields():
    with pytest.raises(ValidationError):
        RequirementDecision.model_validate({"status": "confirmed_gap", "detail": ""})
    with pytest.raises(ValidationError):
        RequirementDecision.model_validate(
            {"status": "unsure", "detail": "", "profile_evidence": "伪造证据"}
        )


def test_only_decision_bound_to_current_role_profile_and_requirement_is_effective():
    context = comparison()
    item = requirement()
    row = {
        "role_revision": context["role_revision"],
        "role_sha256": context["role_sha256"],
        "profile_revision": context["profile_revision"],
        "profile_sha256": context["profile_sha256"],
        "requirement_sha256": requirement_sha256(context, item),
        "revision": 2,
        "status": "no_experience",
        "detail": "暂未做过",
    }

    assert current_decision(row, context, item) == {
        "revision": 2,
        "status": "no_experience",
        "detail": "暂未做过",
        "origin": "user_self_report",
    }
    assert current_decision({**row, "status": "unsure"}, context, item)["status"] == "unsure"
    assert current_decision({**row, "profile_revision": 4}, context, item) is None
    assert current_decision({**row, "requirement_sha256": "0" * 64}, context, item) is None


@pytest.mark.integration
def test_requirement_decisions_are_versioned_private_and_erasable(db):
    identity, other = new_identity(db), new_identity(db)
    role_id = uuid4()
    profile(db, identity)
    save_role(
        db.app,
        identity,
        role_request(role_id, 0).model_copy(update={"description": "任职要求：\nPostgreSQL"}),
    )
    context = get_role_preparation_context(db.app, identity, role_id)
    assert context["comparison"]["requirements"][0]["source_line"] == 2
    request = SaveRequirementDecision(
        request_id=uuid4(),
        expected_revision=0,
        role_revision=context["role"]["revision"],
        role_sha256=context["role"]["content_sha256"],
        profile_revision=context["profile"]["revision"],
        profile_sha256=context["profile"]["content_sha256"],
        requirement_sha256=context["decisions"][0]["requirement_sha256"],
        status="has_experience",
        detail="维护过测试环境",
    )
    first = save_requirement_decision(db.app, identity, role_id, 1, request)
    assert save_requirement_decision(db.app, identity, role_id, 1, request) == first
    with pytest.raises(RequirementDecisionError, match="request_conflict"):
        save_requirement_decision(
            db.app, identity, role_id, 1, request.model_copy(update={"detail": "另一段描述"})
        )
    with pytest.raises(RequirementDecisionError, match="revision_conflict"):
        save_requirement_decision(
            db.app, identity, role_id, 1, request.model_copy(update={"request_id": uuid4()})
        )
    current = get_role_preparation_context(db.app, identity, role_id)
    assert current["decisions"][0]["status"] == "has_experience"
    assert current["comparison"] == context["comparison"]
    assert current["decisions_sha256"] != context["decisions_sha256"]
    with pytest.raises(PreparationError, match="role_not_found"):
        save_requirement_decision(db.app, other, role_id, 1, request)
    draft_request = CreatePreparationPlan(
        request_id=uuid4(),
        role_id=role_id,
        role_revision=request.role_revision,
        role_sha256=request.role_sha256,
        profile_revision=request.profile_revision,
        profile_sha256=request.profile_sha256,
        decisions_sha256=current["decisions_sha256"],
        deliverables=["gap_report"],
        time_budget_seconds=600,
    )
    draft = create_preparation_plan(db.app, identity, draft_request)
    assert draft["snapshot"]["schema_version"] == "interview-preparation-plan-v2"
    assert draft["snapshot"]["preparation_focus"][0]["self_report_status"] == "has_experience"
    assert draft["snapshot"]["decisions_sha256"] == current["decisions_sha256"]
    assert create_preparation_plan(db.app, identity, draft_request) == draft
    update = request.model_copy(
        update={
            "request_id": uuid4(),
            "expected_revision": 1,
            "status": "no_experience",
            "detail": "",
        }
    )
    save_requirement_decision(db.app, identity, role_id, 1, update)
    with pytest.raises(PreparationPlanError, match="preparation_context_stale"):
        create_preparation_plan(
            db.app, identity, draft_request.model_copy(update={"request_id": uuid4()})
        )
    with pytest.raises(PreparationPlanError, match="preparation_context_stale"):
        convert_preparation_plan(db.app, identity, UUID(draft["id"]), draft["digest"])
    assert create_preparation_plan(db.app, identity, draft_request) == draft
    profile(db, identity, 1, summary="更新了背景")
    assert save_requirement_decision(db.app, identity, role_id, 1, request) == first
    stale = request.model_copy(update={"request_id": uuid4(), "expected_revision": 2})
    with pytest.raises(RequirementDecisionError, match="context_stale"):
        save_requirement_decision(db.app, identity, role_id, 1, stale)
    assert (
        get_role_preparation_context(db.app, identity, role_id)["decisions"][0]["is_current"]
        is False
    )
    assert preview_personal_deletion(db.app, identity)["counts"]["role_requirement_decisions"] == 2
    records = json.loads(export_personal_data(db.app, identity))["sections"][
        "role_requirement_decisions"
    ]
    assert [item["detail"] for item in records] == ["维护过测试环境", ""]
    erase_personal_data(db.app, identity, uuid4())
    assert preview_personal_deletion(db.app, identity)["counts"]["role_requirement_decisions"] == 0


@pytest.mark.integration
def test_requirement_decision_can_be_cleared_and_restored_without_rewriting_history(db):
    identity = new_identity(db)
    role_id = uuid4()
    profile(db, identity)
    save_role(
        db.app,
        identity,
        role_request(role_id, 0).model_copy(update={"description": "任职要求：\nPostgreSQL"}),
    )
    context = get_role_preparation_context(db.app, identity, role_id)
    base = SaveRequirementDecision(
        request_id=uuid4(),
        expected_revision=0,
        role_revision=context["role"]["revision"],
        role_sha256=context["role"]["content_sha256"],
        profile_revision=context["profile"]["revision"],
        profile_sha256=context["profile"]["content_sha256"],
        requirement_sha256=context["decisions"][0]["requirement_sha256"],
        status="has_experience",
        detail="维护过 PostgreSQL 测试库",
    )
    save_requirement_decision(db.app, identity, role_id, 1, base)

    clear = base.model_copy(
        update={
            "request_id": uuid4(),
            "expected_revision": 1,
            "status": None,
            "detail": "",
        }
    )
    receipt = save_requirement_decision(db.app, identity, role_id, 1, clear)
    assert receipt["status"] is None
    assert receipt["detail"] == ""
    assert receipt["revision"] == 2
    assert save_requirement_decision(db.app, identity, role_id, 1, clear) == receipt
    cleared = get_role_preparation_context(db.app, identity, role_id)
    assert cleared["decisions"][0]["status"] is None
    assert cleared["decisions"][0]["is_current"] is False
    assert cleared["decisions"][0]["revision"] == 2

    with pytest.raises(RequirementDecisionError, match="revision_conflict"):
        save_requirement_decision(
            db.app,
            identity,
            role_id,
            1,
            clear.model_copy(update={"request_id": uuid4()}),
        )
    restored = clear.model_copy(
        update={
            "request_id": uuid4(),
            "expected_revision": 2,
            "status": "unsure",
            "detail": "",
        }
    )
    assert save_requirement_decision(db.app, identity, role_id, 1, restored)["status"] == "unsure"
    with db.owner.begin() as connection:
        rows = connection.execute(
            text(
                "SELECT status,detail FROM role_requirement_decisions "
                "WHERE workspace_id=:workspace AND owner_id=:owner "
                "ORDER BY revision"
            ),
            {"workspace": identity.workspace_id, "owner": identity.actor_id},
        ).all()
    assert rows == [("has_experience", "维护过 PostgreSQL 测试库"), ("cleared", ""), ("unsure", "")]
