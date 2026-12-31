"""Real migration, authorization decisions, append-only grants and scoped pagination."""

import base64
import json
from pathlib import Path
from uuid import uuid4

import pytest
from cr_core.access_audit import list_access_events, record_access_decision
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_operations import change_role
from test_roles import new_identity

pytestmark = pytest.mark.integration


def isolated_identity(db):
    original = new_identity(db)
    workspace = uuid4()
    with db.owner.begin() as connection:
        connection.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'audit fixture')"), {"w": workspace}
        )
        connection.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:a,'owner')"
            ),
            {"id": uuid4(), "w": workspace, "a": original.actor_id},
        )
    return WorkspaceContext(workspace, original.actor_id)


def test_decisions_persist_and_listing_is_workspace_admin_only(db):
    admin, other, member = new_identity(db), new_identity(db), new_identity(db)
    change_role(db, other, "admin")
    change_role(db, member, "member")
    assert record_access_decision(db.app, admin, "operations_view") is True
    assert record_access_decision(db.app, other, "audit_view") is True
    assert record_access_decision(db.app, member, "operations_view") is False
    assert record_access_decision(db.app, db.b.context, "operations_view") is True
    result = list_access_events(db.app, admin)
    assert len(result["items"]) == 3
    assert sum(row["is_self"] for row in result["items"]) == 1
    assert {row["decision"] for row in result["items"]} == {"allowed", "denied"}
    for row in result["items"]:
        assert set(row) == {"id", "created_at", "action", "decision", "role_at_access", "is_self"}
    encoded = json.dumps(result, default=str)
    for private in (str(other.actor_id), str(admin.workspace_id), str(db.b.u)):
        assert private not in encoded
    with pytest.raises(PermissionError):
        list_access_events(db.app, member)
    with workspace_session(db.app, member) as session:
        assert session.scalar(text("SELECT count(*) FROM admin_access_events")) == 1
    change_role(db, admin, "member")
    with pytest.raises(PermissionError):
        list_access_events(db.app, admin)
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:a"),
            {"w": admin.workspace_id, "a": admin.actor_id},
        )
    with pytest.raises(PermissionError):
        record_access_decision(db.app, admin, "operations_view")


def test_audit_keyset_pagination_filters_and_invalid_cursors(db):
    admin = isolated_identity(db)
    for _ in range(5):
        record_access_decision(db.app, admin, "operations_view")
    first = list_access_events(db.app, admin, limit=2)
    second = list_access_events(db.app, admin, limit=2, cursor=first["next_cursor"])
    third = list_access_events(db.app, admin, limit=2, cursor=second["next_cursor"])
    assert [len(x["items"]) for x in (first, second, third)] == [2, 2, 1]
    ids = [row["id"] for x in (first, second, third) for row in x["items"]]
    assert len(set(ids)) == 5 and third["next_cursor"] is None
    assert list_access_events(db.app, admin, decision="denied")["items"] == []
    assert list_access_events(db.app, admin, action="audit_view")["items"] == []
    invalid = ["garbage", "", "x" * 513]
    for body in (
        {"at": "2026-11-17", "id": str(uuid4()), "version": 1},
        {"at": "2026-11-17T00:00:00+00:00", "id": 3, "version": 1},
        {"at": "2026-11-17T00:00:00+00:00", "id": str(uuid4()), "version": True},
    ):
        invalid.append(base64.urlsafe_b64encode(json.dumps(body).encode()).decode())
    for cursor in invalid:
        with pytest.raises(ValueError, match="invalid_audit_cursor"):
            list_access_events(db.app, admin, cursor=cursor)
    for kwargs in ({"limit": True}, {"limit": 101}, {"decision": "success"}, {"action": "private"}):
        with pytest.raises(ValueError):
            list_access_events(db.app, admin, **kwargs)


def test_rls_prevents_forged_actor_role_cross_workspace_and_history_rewrite(db):
    admin, member = new_identity(db), new_identity(db)
    change_role(db, member, "member")
    record_access_decision(db.app, admin, "operations_view")
    sql = "INSERT INTO admin_access_events(workspace_id,actor_id,action,decision,role_at_access) VALUES (:w,:a,'operations_view',:d,:r)"
    for identity, w, a, d, r in (
        (member, member.workspace_id, member.actor_id, "allowed", "admin"),
        (admin, admin.workspace_id, member.actor_id, "denied", "member"),
        (admin, db.b.w, db.b.u, "allowed", "owner"),
        (admin, admin.workspace_id, admin.actor_id, "denied", "owner"),
    ):
        with pytest.raises(DBAPIError), workspace_session(db.app, identity) as session:
            session.execute(text(sql), {"w": w, "a": a, "d": d, "r": r})
    for statement in (
        "UPDATE admin_access_events SET action='audit_view'",
        "DELETE FROM admin_access_events",
        "TRUNCATE admin_access_events",
        "INSERT INTO admin_access_events(id,workspace_id,actor_id,action,decision,role_at_access) VALUES (gen_random_uuid(),:w,:a,'operations_view','allowed','owner')",
        "INSERT INTO admin_access_events(workspace_id,actor_id,action,decision,role_at_access,created_at) VALUES (:w,:a,'operations_view','allowed','owner',now())",
    ):
        with pytest.raises(DBAPIError), workspace_session(db.app, admin) as session:
            session.execute(text(statement), {"w": admin.workspace_id, "a": admin.actor_id})


def test_readiness_rejects_rls_extra_policy_and_history_mutation_grants(db):
    assert database_health(db.app)["migration"] == BASELINE_REVISION
    for statement in (
        "ALTER TABLE admin_access_events DISABLE ROW LEVEL SECURITY",
        "CREATE POLICY audit_bypass ON admin_access_events TO cr_app USING (true)",
        "GRANT UPDATE ON admin_access_events TO cr_app",
        "GRANT INSERT(created_at) ON admin_access_events TO cr_app",
    ):
        with db.owner.connect() as connection:
            transaction = connection.begin()
            try:
                assert connection.scalar(text("SELECT cr_model_consent_ready()")) is True
                connection.execute(text(statement))
                assert connection.scalar(text("SELECT cr_model_consent_ready()")) is False
            finally:
                transaction.rollback()


def test_readiness_survives_role_oid_reallocation(db):
    """Replay the installed helper against a same-name role with a new real OID."""
    suffix = uuid4().hex[:12]
    role, previous = f"audit_role_{suffix}", f"audit_old_{suffix}"
    table, helper = f"audit_probe_{suffix}", f"audit_ready_{suffix}"
    with db.owner.connect() as connection:
        transaction = connection.begin()
        try:
            definition = connection.scalar(
                text("SELECT pg_get_functiondef('public.admin_access_audit_ready()'::regprocedure)")
            )
            connection.exec_driver_sql(f"CREATE ROLE {role}")
            old_oid = connection.scalar(
                text("SELECT oid FROM pg_roles WHERE rolname=:name"), {"name": role}
            )
            connection.exec_driver_sql(f"CREATE TABLE {table} (LIKE admin_access_events)")
            policies = Path("migrations/versions/0034_admin_access_audit.sql").read_text(
                encoding="utf-8"
            )
            policies = policies[
                policies.index("CREATE POLICY") : policies.index("-- The application")
            ]
            connection.exec_driver_sql(
                policies.replace("admin_access_events", table).replace("cr_app", role)
            )
            connection.exec_driver_sql(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            connection.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            grant = (
                f"GRANT SELECT ON {table} TO {role}; "
                f"GRANT INSERT(workspace_id,actor_id,action,decision,role_at_access) ON {table} TO {role}"
            )
            connection.exec_driver_sql(grant)
            connection.exec_driver_sql(
                definition.replace("admin_access_audit_ready", helper)
                .replace("admin_access_events", table)
                .replace("cr_app", role)
            )
            assert connection.scalar(text(f"SELECT {helper}()")) is True
            connection.exec_driver_sql(f"ALTER ROLE {role} RENAME TO {previous}")
            connection.exec_driver_sql(f"CREATE ROLE {role}")
            new_oid = connection.scalar(
                text("SELECT oid FROM pg_roles WHERE rolname=:name"), {"name": role}
            )
            assert old_oid != new_oid
            for policy in ("read", "append"):
                connection.exec_driver_sql(f"ALTER POLICY {table}_{policy} ON {table} TO {role}")
            connection.exec_driver_sql(grant)
            assert connection.scalar(text(f"SELECT {helper}()")) is True
            connection.exec_driver_sql(f"ALTER POLICY {table}_read ON {table} USING (true)")
            assert connection.scalar(text(f"SELECT {helper}()")) is False
        finally:
            transaction.rollback()


def test_normalization_upgrade_does_not_bless_existing_policy_drift(db):
    with db.owner.connect() as connection:
        transaction = connection.begin()
        try:
            definition = connection.scalar(
                text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
            )
            connection.exec_driver_sql(
                definition.replace(BASELINE_REVISION, "0034_admin_access_audit")
            )
            connection.exec_driver_sql(
                "ALTER POLICY admin_access_events_read ON admin_access_events USING (true)"
            )
            connection.exec_driver_sql(
                Path("migrations/versions/0035_audit_policy_roles.sql").read_text(encoding="utf-8"),
                execution_options={"no_parameters": True},
            )
            assert connection.scalar(text("SELECT admin_access_audit_ready()")) is False
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()


def test_readiness_ignores_own_temp_namespace_but_rejects_durable_create_grants(db):
    suffix = uuid4().hex[:12]
    with db.owner.connect() as connection:
        transaction = connection.begin()
        try:
            connection.exec_driver_sql(f"CREATE TEMP TABLE audit_temp_{suffix}(id integer)")
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is True
            connection.exec_driver_sql(f"CREATE SCHEMA audit_durable_{suffix}")
            connection.exec_driver_sql(
                f"GRANT CREATE ON SCHEMA audit_durable_{suffix} TO cr_model_resume_executor"
            )
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()
