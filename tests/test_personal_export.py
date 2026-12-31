"""Real PostgreSQL personal export, historical snapshots and owner isolation."""

import base64
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_core import personal_export
from cr_core.access_audit import record_access_decision
from cr_core.config import Settings
from cr_core.personal_authorizations import list_model_authorizations
from cr_core.personal_export import PersonalExportError, export_personal_data
from cr_core.preferences import SavePreferences, save_preferences
from cr_core.preparation_schedule_service import AddManual, add_manual_item
from cr_core.profile import ReplaceProfile, get_profile, replace_profile
from cr_core.research.model_plans import decide_model_plan
from cr_core.research.planning import ProfileInput
from cr_core.research.plans import create_plan, decide_plan
from cr_core.research.tasks import claim_run
from cr_core.research.workflow import execute_claimed_run
from cr_core.roles import save_role
from cr_core.saved_resources import SaveResource, attach_saved_file, remove_resource, save_resource
from sqlalchemy import create_engine, event, text
from test_database import db as db
from test_memory_storage import add_fact, memory_upgrade
from test_model_plan_consent import create as create_model
from test_model_planning import synthetic_config
from test_model_v2_publish_errors import invoke_publish, succeeded_unpublished_run
from test_preparation_execution import convert, preparation, source
from test_research_planning import profile_input
from test_roles import new_identity, role_request
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


def profile(db, identity, revision=0, summary="合成私人背景"):
    return replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=revision,
            content={
                "basics": {"city": "杭州", "target": "后端", "summary": summary},
                "work": [],
                "projects": [],
                "learning": [],
            },
        ),
    )


def test_export_contains_history_removed_resources_and_only_owned_records(db):
    owner, other = new_identity(db), new_identity(db)
    first = profile(db, owner)
    profile(db, owner, 1, "新版私人背景")
    profile(db, other, summary="禁止导出其他用户甲")
    profile(db, db.b.context, summary="禁止导出其他工作区乙")
    rid = uuid4()
    save_role(db.app, owner, role_request(rid, 0))
    save_role(db.app, owner, role_request(rid, 1).model_copy(update={"archived": True}))
    save_preferences(
        db.app,
        owner,
        SavePreferences(expected_revision=0, time_budget_seconds=1200, timezone="UTC"),
    )
    add_manual_item(
        db.app,
        owner,
        AddManual(
            expected_revision=0, id=uuid4(), title="准备复盘", estimated_minutes=30, priority=1
        ),
    )
    resource = uuid4()
    save_resource(
        db.app,
        owner,
        resource,
        SaveResource(expected_revision=0, title="个人笔记", note="保留移除记录"),
    )
    remove_resource(db.app, owner, resource, 1)
    file_bytes = b"# Exportable private study file\nRAG design notes."
    file_resource = attach_saved_file(
        db.app,
        owner,
        uuid4(),
        expected_revision=0,
        title="私有学习资料",
        file_name="study.md",
        content_type="text/markdown",
        content=file_bytes,
    )
    task_id = uuid4()
    plan = create_plan(db.app, owner, task_id, ProfileInput.model_validate(profile_input()))
    decide_plan(db.app, owner, task_id, 1, plan["digest"], "confirmed")
    create_plan(db.app, other, uuid4(), ProfileInput.model_validate(profile_input()))
    record_access_decision(db.app, owner, "operations_view")
    record_access_decision(db.app, owner, "audit_view")
    record_access_decision(db.app, other, "operations_view")
    record_access_decision(db.app, db.b.context, "audit_view")
    exported = export_personal_data(db.app, owner)
    data = json.loads(exported)
    sections = data["sections"]
    assert data["schema_version"] == "cr-personal-export-v1"
    assert data["actor_id"] == str(owner.actor_id)
    assert len(sections["identity"]) == 1
    assert sections["identity"][0]["actor_id"] == str(owner.actor_id)
    assert sections["identity"][0]["workspace_id"] == str(owner.workspace_id)
    assert sections["identity"][0]["membership_status"] == "active"
    assert sections["identity"][0]["external_subject"]
    assert len(sections["profile_versions"]) == 2
    assert sections["profile_versions"][0]["id"] == str(first["id"])
    assert sections["profile_versions"][1]["content"]["basics"]["summary"] == "新版私人背景"
    assert [row["archived"] for row in sections["role_versions"]] == [False, True]
    assert sections["saved_resources"][0]["removed_at"]
    exported_file = next(
        row for row in sections["saved_resources"] if row["id"] == str(file_resource["id"])
    )
    assert base64.b64decode(exported_file["file_content_base64"]) == file_bytes
    assert exported_file["file_sha256"] == file_resource["file_sha256"]
    assert "original_resume_files" in data["excluded_data"]
    assert sections["preferences"][0]["timezone"] == "UTC"
    assert [row["action"] for row in sections["admin_access_events"]] == [
        "operations_view",
        "audit_view",
    ]
    assert all(row["decision"] == "allowed" for row in sections["admin_access_events"])
    assert all(
        set(row) == {"id", "action", "decision", "role_at_access", "created_at"}
        for row in sections["admin_access_events"]
    )
    assert sections["preparation_schedule"][0]["items"][0]["title"] == "准备复盘"
    assert [row["id"] for row in sections["tasks"]] == [str(task_id)]
    assert len(sections["runs"]) == 1
    assert len(sections["plan_revisions"]) == 2
    assert all("payload" not in row for row in sections["task_activity"])
    assert sections["reports"] == []
    assert "禁止导出" not in exported.decode()
    assert not {"lease_owner", "lease_until", "fencing_token"}.intersection(sections["runs"][0])
    assert data["section_counts"] == {name: len(rows) for name, rows in sections.items()}
    assert data["availability"]["memories"] == "not_installed"
    assert get_profile(db.app, owner)["revision"] == 2
    assert get_profile(db.app, other)["revision"] == 1
    with db.app.connect() as connection:
        assert connection.scalar(text("SHOW transaction_isolation")) == "read committed"
        assert connection.scalar(text("SHOW transaction_read_only")) == "off"


def test_export_uses_one_repeatable_read_snapshot_during_concurrent_save(db):
    owner = new_identity(db)
    profile(db, owner)
    save_preferences(
        db.app, owner, SavePreferences(expected_revision=0, time_budget_seconds=600, timezone="UTC")
    )
    changed = False
    # The fixture deliberately allows only one checkout. A truly concurrent
    # writer needs its own pool rather than waiting on the export's connection.
    writer = create_engine(db.app.url, hide_parameters=True)

    def concurrent_save(connection, cursor, statement, parameters, context, executemany):
        nonlocal changed
        if "FROM profile_versions" not in statement or changed:
            return
        changed = True
        profile(SimpleNamespace(app=writer), owner, 1, "并发新背景")
        save_preferences(
            writer,
            owner,
            SavePreferences(
                expected_revision=1, time_budget_seconds=1200, timezone="Asia/Shanghai"
            ),
        )

    event.listen(db.app, "after_cursor_execute", concurrent_save)
    try:
        data = json.loads(export_personal_data(db.app, owner))
    finally:
        event.remove(db.app, "after_cursor_execute", concurrent_save)
        writer.dispose()
    assert changed
    assert len(data["sections"]["profile_versions"]) == 1
    assert data["sections"]["preferences"][0]["revision"] == 1
    assert get_profile(db.app, owner)["revision"] == 2


def test_limits_fail_instead_of_silently_truncating_or_writing(db, monkeypatch):
    owner = new_identity(db)
    profile(db, owner)
    profile(db, owner, 1)
    monkeypatch.setattr(personal_export, "MAX_SECTION_ROWS", 1)
    with pytest.raises(PersonalExportError, match="personal_export_too_large"):
        export_personal_data(db.app, owner)
    monkeypatch.setattr(personal_export, "MAX_SECTION_ROWS", 10000)
    monkeypatch.setattr(personal_export, "MAX_EXPORT_BYTES", 100)
    with pytest.raises(PersonalExportError, match="personal_export_too_large"):
        export_personal_data(db.app, owner)
    assert get_profile(db.app, owner)["revision"] == 2


def test_empty_member_and_revoked_membership_are_not_confused(db):
    owner = new_identity(db)
    data = json.loads(export_personal_data(db.app, owner))
    assert data["section_counts"]["identity"] == 1
    assert all(count == 0 for name, count in data["section_counts"].items() if name != "identity")
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": owner.workspace_id, "u": owner.actor_id},
        )
    with pytest.raises(PermissionError):
        export_personal_data(db.app, owner)


def submit_no_experience_answers(db, identity, lease):
    """Advance the waiting_user safe point (c0c036a) and reclaim for execution."""
    from cr_core.research.user_interaction import (
        SubmitTaskAnswers,
        get_task_interaction,
        save_task_answers,
    )
    from cr_core.research.user_questions import UserAnswer

    view = get_task_interaction(db.app, identity, lease.task_id)
    receipt = save_task_answers(
        db.app,
        identity,
        lease.task_id,
        SubmitTaskAnswers(
            run_id=lease.run_id,
            request_id=uuid4(),
            expected_version=view["task_version"],
            expected_revision=view["interaction"]["revision"],
            questions_digest=view["interaction"]["questions_digest"],
            answers=[
                UserAnswer(question_id=q["id"], status="no_experience")
                for q in view["interaction"]["questions"]
            ],
        ),
        submit=True,
    )
    assert "continuation" not in receipt and receipt["delivery_no"] > 0, receipt
    return claim_run(
        db.app,
        identity,
        lease.run_id,
        lease.owner + "-continued",
        expected_delivery_no=receipt["delivery_no"],
    )


def test_persisted_preparation_report_claims_and_citations_are_exported(db, artifact, monkeypatch):
    identity, draft = preparation(db)
    _, _, store = source(db, identity, artifact)
    task = convert(db, identity, draft)
    task_id = UUID(task["task_id"])
    decide_plan(db.app, identity, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, identity, UUID(task["run_id"]), "personal-export-test")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.delenv("research_model_dir", raising=False)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    outcome = execute_claimed_run(db.app, identity, lease)
    assert outcome.get("status") == "waiting_user", outcome
    lease = submit_no_experience_answers(db, identity, lease)
    outcome = execute_claimed_run(db.app, identity, lease)
    assert outcome.get("report_id"), outcome
    sections = json.loads(export_personal_data(db.app, identity))["sections"]
    assert sections["preparation_drafts"][0]["id"] == draft["id"]
    assert sections["reports"][0]["id"] == str(outcome["report_id"])
    assert sections["reports"][0]["body"]["preparation"]["draft_id"] == draft["id"]
    assert sections["claims"] and sections["citations"]
    assert all(c["report_id"] == str(outcome["report_id"]) for c in sections["claims"])
    assert all(c["quote"] and c["source_version_id"] for c in sections["citations"])
    assert json.loads(export_personal_data(db.app, new_identity(db)))["sections"]["reports"] == []


def test_confirmed_model_consent_is_included_without_operational_config(db):
    task_id, _, _, draft = create_model(db)
    decide_model_plan(
        db.app, db.a.context, task_id, 1, draft["digest"], "confirmed", synthetic_config()
    )
    other_task, _, _, other = create_model(SimpleNamespace(app=db.app, owner=db.owner, a=db.b))
    decide_model_plan(
        db.app, db.b.context, other_task, 1, other["digest"], "confirmed", synthetic_config()
    )
    sections = json.loads(export_personal_data(db.app, db.a.context))["sections"]
    assert len(sections["model_consents"]) == 1
    consent = sections["model_consents"][0]
    assert consent["task_id"] == str(task_id)
    assert consent["consent"]["processing"]["model"] == "deepseek-flash"
    assert "config_json" not in consent and "config" not in consent
    assert str(other_task) not in json.dumps(sections)
    listed = list_model_authorizations(db.app, db.a.context)
    assert listed["next_offset"] is None
    [item] = listed["items"]
    assert item["task_id"] == task_id
    assert item["status"] == "active"
    assert item["model"] == "deepseek-flash"
    assert "config_json" not in item and "consent" not in item
    assert list_model_authorizations(db.app, db.a.context, offset=1)["items"] == []
    assert list_model_authorizations(db.app, new_identity(db))["items"] == []


def test_model_authorization_withdrawal_cancels_unsent_task_and_replays(db):
    from cr_core.personal_authorizations import AuthorizationError, withdraw_model_authorization
    from cr_core.research.tasks import get_task

    task_id, _, _, draft = create_model(db)
    owner = db.a.context
    decide_model_plan(db.app, owner, task_id, 1, draft["digest"], "confirmed", synthetic_config())
    item = next(
        row
        for row in list_model_authorizations(db.app, owner)["items"]
        if row["task_id"] == task_id
    )
    with pytest.raises(AuthorizationError, match="model_authorization_not_found"):
        withdraw_model_authorization(db.app, new_identity(db), item["run_id"])
    result = withdraw_model_authorization(db.app, owner, item["run_id"])
    assert result["status"] == "withdrawn"
    assert withdraw_model_authorization(db.app, owner, item["run_id"]) == result
    assert get_task(db.app, owner, task_id)["status"] == "cancelled"
    updated = next(
        row
        for row in list_model_authorizations(db.app, owner)["items"]
        if row["task_id"] == task_id
    )
    assert updated["status"] == "withdrawn"
    assert updated["withdrawn_at"] == result["withdrawn_at"]


def test_model_authorization_withdrawal_rejects_a_used_permit(db):
    from cr_core.personal_authorizations import AuthorizationError, withdraw_model_authorization
    from test_model_v2_publish_errors import publish_state

    run, _, _ = succeeded_unpublished_run(db)
    before = publish_state(db, run)
    assert before[:2] == ("SUCCEEDED", "REPORTED")
    with pytest.raises(AuthorizationError, match="model_authorization_already_used"):
        withdraw_model_authorization(db.app, db.a.context, run.run_id)
    assert publish_state(db, run) == before
    item = next(
        row
        for row in list_model_authorizations(db.app, db.a.context)["items"]
        if row["run_id"] == run.run_id
    )
    assert item["status"] == "processed"
    assert item["withdrawn_at"] is None


def test_optional_memory_is_owner_scoped_and_deleted_content_stays_deleted(db):
    from cr_core.memory.service import FactDecision, decide_fact

    with db.owner.begin() as connection:
        memory_upgrade(connection)
    owner, other = new_identity(db), new_identity(db)
    active = add_fact(db, owner, statement="合成保留背景")
    deleted = add_fact(db, owner, statement="合成已删除内容")
    add_fact(db, other, statement="其他用户禁止导出")
    add_fact(db, db.b.context, statement="其他工作区禁止导出")
    decide_fact(db.app, owner, deleted, FactDecision(expected_revision=1), delete=True)
    exported = export_personal_data(db.app, owner)
    data = json.loads(exported)
    assert data["availability"]["memories"] == "included"
    records = {row["id"]: row for row in data["sections"]["memories"]}
    assert set(records) == {str(active), str(deleted)}
    assert records[str(active)]["statement"] == "合成保留背景"
    assert records[str(deleted)]["status"] == "deleted"
    assert records[str(deleted)]["statement"] is None
    assert "禁止导出" not in exported.decode() and "合成已删除内容" not in exported.decode()


def test_model_usage_keeps_reconciliation_fields_and_only_published_report_content(db):
    # Real ledger and publication transactions; StaticTransport is a test-only
    # in-process model response and never calls a paid external provider.
    run, prepared, transport = succeeded_unpublished_run(db)
    sections = json.loads(export_personal_data(db.app, db.a.context))["sections"]
    usage = next(row for row in sections["model_usage"] if row["run_id"] == str(run.run_id))
    assert transport.posts == 1
    assert not any(row["run_id"] == str(run.run_id) for row in sections["reports"])
    with db.owner.connect() as connection:
        actual = connection.execute(
            text(
                "SELECT reported_estimate_micro,reconciliation_id FROM usage_ledger WHERE operation_id=:o"
            ),
            {"o": prepared.operation_id},
        ).one()
    assert usage["reported_estimate_micro"] == actual[0]
    assert usage["reconciliation_id"] == (str(actual[1]) if actual[1] else None)
    assert usage["pricing_version"] and usage["pricing_sha256"] and usage["account_id"]
    invoke_publish(db, run, prepared.operation_id)
    published = json.loads(export_personal_data(db.app, db.a.context))["sections"]
    report = next(row for row in published["reports"] if row["run_id"] == str(run.run_id))
    assert report["body"]
    assert any(row["report_id"] == report["id"] for row in published["claims"])
    assert any(row["report_id"] == report["id"] for row in published["citations"])
    assert (
        json.loads(export_personal_data(db.app, new_identity(db)))["sections"]["model_usage"] == []
    )
