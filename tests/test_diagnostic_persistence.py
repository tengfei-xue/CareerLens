import pytest
from cr_core.diagnostic import DiagnosticInput, DiagnosticJob, PersonalFact
from cr_core.diagnostic_persistence import (
    DiagnosticPersistenceError,
    confirm_persisted_review,
    execute_persisted_diagnostic,
    inspect_review,
    list_diagnostic_sessions,
    mark_reviewed,
    read_result,
    revise_review,
    submit_input,
)
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration


def _request(job_id, fact_statement):
    return DiagnosticInput(
        job=DiagnosticJob(
            job_id=job_id, title="Backend Engineer", text="Python experience required"
        ),
        facts=(
            PersonalFact(
                fact_id="fact-1",
                statement=fact_statement,
                evidence_status="self_reported",
            ),
        ),
    )


def test_raw_input_runs_through_persistence_and_readback(db):
    identity = db.a.context
    submitted = submit_input(
        db.app, identity, _request("persisted-a", "I built Python services in production")
    )
    assert submitted["revision"] == 1

    digest = inspect_review(db.app, identity, submitted["session_id"])["review_digest"]
    reviewed = mark_reviewed(db.app, identity, submitted["session_id"], expected_digest=digest)
    assert reviewed["state"] == "reviewed"
    confirmed = confirm_persisted_review(
        db.app, identity, submitted["session_id"], expected_digest=digest
    )
    assert confirmed["state"] == "confirmed"

    report = execute_persisted_diagnostic(
        db.app, identity, submitted["session_id"], expected_digest=digest
    )
    readback = read_result(db.app, identity, submitted["session_id"])
    assert report.model_dump(mode="json") == readback.model_dump(mode="json")
    assert report.assessments[0].relation == "direct_practice_claim"
    assert report.outcome == "complete"
    assert report.actions == ()


def test_diagnostic_list_returns_company_and_location_from_the_frozen_input(db):
    identity = new_identity(db)
    request = _request("persisted-location", "I built Python services in production")
    request = request.model_copy(
        update={"job": request.job.model_copy(update={"company": "示例公司", "location": "上海"})}
    )
    submit_input(db.app, identity, request)

    listed = list_diagnostic_sessions(db.app, identity)["items"][0]

    assert listed["title"] == "Backend Engineer"
    assert listed["company"] == "示例公司"
    assert listed["location"] == "上海"


def test_new_snapshot_invalidates_previous_confirmation(db):
    identity = db.a.context
    submitted = submit_input(
        db.app,
        identity,
        _request("persisted-stale", "I built Python services in production"),
    )
    digest = inspect_review(db.app, identity, submitted["session_id"])["review_digest"]
    mark_reviewed(db.app, identity, submitted["session_id"], expected_digest=digest)
    confirm_persisted_review(db.app, identity, submitted["session_id"], expected_digest=digest)

    replaced = submit_input(
        db.app, identity, _request("persisted-stale", "I only read Python tutorials")
    )
    assert replaced["revision"] == 2
    with pytest.raises(DiagnosticPersistenceError, match="stale_or_invalid_confirmation"):
        execute_persisted_diagnostic(
            db.app, identity, replaced["session_id"], expected_digest=digest
        )


def test_review_revision_invalidates_confirmed_result_and_readback(db):
    identity = db.a.context
    submitted = submit_input(db.app, identity, _request("revision-edit", "I built Python services"))
    sid = submitted["session_id"]
    digest = inspect_review(db.app, identity, sid)["review_digest"]
    mark_reviewed(db.app, identity, sid, expected_digest=digest)
    confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    execute_persisted_diagnostic(db.app, identity, sid, expected_digest=digest)
    revised = revise_review(
        db.app, identity, sid, expected_digest=digest, changes={"req-1": {"priority": "preferred"}}
    )
    assert revised["revision"] == 2
    assert inspect_review(db.app, identity, sid)["state"] == "draft"
    with pytest.raises(DiagnosticPersistenceError, match="stale_or_invalid_confirmation"):
        execute_persisted_diagnostic(db.app, identity, sid, expected_digest=digest)
    with pytest.raises(DiagnosticPersistenceError, match="stale_or_invalid_confirmation"):
        confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    with pytest.raises(DiagnosticPersistenceError, match="diagnostic_result_not_found"):
        read_result(db.app, identity, sid)
    new_digest = revised["review_digest"]
    mark_reviewed(db.app, identity, sid, expected_digest=new_digest)
    confirm_persisted_review(db.app, identity, sid, expected_digest=new_digest)
    result = execute_persisted_diagnostic(db.app, identity, sid, expected_digest=new_digest)
    assert result.review.revision == 2
    assert read_result(db.app, identity, sid) == result


@pytest.mark.parametrize(
    "jd,fact,relation,position",
    [
        (
            "Python required",
            "I built Python services",
            "direct_practice_claim",
            "relevant_practice_claim",
        ),
        (
            "Python required",
            "I read Python tutorials",
            "learning_or_exposure_only",
            "learning_only",
        ),
        ("Python required", "I built web pages", "no_relevant_fact", "evidence_gap"),
        (
            "Work with stakeholders",
            "I built Python services",
            "no_relevant_fact",
            "requirement_ambiguous",
        ),
    ],
)
def test_raw_cases_a_to_d_through_real_postgresql(db, jd, fact, relation, position):
    request = _request("raw-case", fact)
    request = request.model_copy(update={"job": request.job.model_copy(update={"text": jd})})
    identity = db.a.context
    sid = submit_input(db.app, identity, request)["session_id"]
    digest = inspect_review(db.app, identity, sid)["review_digest"]
    with pytest.raises(DiagnosticPersistenceError, match="reviewed_state_required"):
        confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    mark_reviewed(db.app, identity, sid, expected_digest=digest)
    confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    result = execute_persisted_diagnostic(db.app, identity, sid, expected_digest=digest)
    assert result.assessments[0].relation == relation
    assert result.findings[0]["position"] == position
    assert read_result(db.app, identity, sid) == result


def test_database_guards_and_owner_isolation(db):
    from cr_core.tenancy import workspace_session
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    identity = db.a.context
    sid = submit_input(db.app, identity, _request("db-guards", "I built Python services"))[
        "session_id"
    ]
    digest = inspect_review(db.app, identity, sid)["review_digest"]
    with pytest.raises(DiagnosticPersistenceError, match="diagnostic_session_not_found"):
        inspect_review(db.app, db.b.context, sid)
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, identity) as session:
            session.execute(
                text(
                    "UPDATE cr_diagnostic.reviews SET state='confirmed',confirmed_digest=review_digest WHERE session_id=:id"
                ),
                {"id": sid},
            )
    mark_reviewed(db.app, identity, sid, expected_digest=digest)
    confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    result = execute_persisted_diagnostic(db.app, identity, sid, expected_digest=digest)
    for statement in [
        "UPDATE cr_diagnostic.results SET body_json='{}'::jsonb WHERE session_id=:id",
        "DELETE FROM cr_diagnostic.results WHERE session_id=:id",
        "UPDATE cr_diagnostic.reviews SET body_json='{}'::jsonb WHERE session_id=:id",
        "UPDATE cr_diagnostic.input_snapshots SET body_json='{}'::jsonb WHERE job_id='db-guards' AND :id IS NOT NULL",
    ]:
        with pytest.raises(DBAPIError):
            with db.owner.begin() as session:
                session.execute(text(statement), {"id": sid})
    assert read_result(db.app, identity, sid) == result


def test_user_rewording_cannot_silently_change_evidence_scope(db):
    identity = db.a.context
    sid = submit_input(db.app, identity, _request("reword-scope", "I built Python services"))[
        "session_id"
    ]
    digest = inspect_review(db.app, identity, sid)["review_digest"]
    revised = revise_review(
        db.app,
        identity,
        sid,
        expected_digest=digest,
        changes={"req-1": {"normalized_text": "Java required"}},
    )
    digest = revised["review_digest"]
    mark_reviewed(db.app, identity, sid, expected_digest=digest)
    confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    result = execute_persisted_diagnostic(db.app, identity, sid, expected_digest=digest)
    assert result.findings[0]["position"] == "requirement_ambiguous"
    assert result.assessments[0].relation == "unclear_user_claim"
    assert result.review.requirements[0].job_evidence.quote == "Python experience required"


def test_readback_refreshes_legacy_wording_without_touching_stored_history(db):
    import json

    from sqlalchemy import text

    identity = db.a.context
    sid = submit_input(
        db.app, identity, _request("legacy-copy", "I read Python tutorials and studied Python")
    )["session_id"]
    digest = inspect_review(db.app, identity, sid)["review_digest"]
    mark_reviewed(db.app, identity, sid, expected_digest=digest)
    confirm_persisted_review(db.app, identity, sid, expected_digest=digest)
    current = execute_persisted_diagnostic(db.app, identity, sid, expected_digest=digest)

    legacy = current.model_dump(mode="json")
    for key in ("outcome", "coverage", "findings"):
        legacy.pop(key, None)
    legacy["headline"] = "已完成本次要求覆盖诊断。"
    legacy["assessments"][0]["explanation"] = "材料含学习或接触限定词，不能据此断言直接实践。"
    legacy["assessments"][0]["unknowns"] = ["用户实践能力、范围及结果尚不能确定。"]
    legacy["actions"][0]["why_now"] = "现有材料只有学习或接触记录，无法证明直接实践。"
    body = json.dumps(legacy, ensure_ascii=False)
    with db.owner.begin() as session:
        session.execute(
            text("ALTER TABLE cr_diagnostic.results DISABLE TRIGGER diagnostic_result_immutable")
        )
        try:
            session.execute(
                text(
                    "UPDATE cr_diagnostic.results SET body_json=CAST(:body AS jsonb) WHERE session_id=:id"
                ),
                {"body": body, "id": sid},
            )
        finally:
            session.execute(
                text("ALTER TABLE cr_diagnostic.results ENABLE TRIGGER diagnostic_result_immutable")
            )

    readback = read_result(db.app, identity, sid)
    assert readback == current
    assert "材料含学习或接触限定词" not in readback.assessments[0].explanation
    assert readback.headline == "已完成本次岗位要求对照。"
    with db.owner.begin() as session:
        stored = session.execute(
            text("SELECT body_json FROM cr_diagnostic.results WHERE session_id=:id"),
            {"id": sid},
        ).scalar_one()
    assert (
        stored["assessments"][0]["explanation"] == "材料含学习或接触限定词，不能据此断言直接实践。"
    )
