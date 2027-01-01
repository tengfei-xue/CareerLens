from pathlib import Path

from cr_core.models import Base
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable


def test_model_ddl_compiles_and_every_business_table_has_workspace_boundary():
    assert set(Base.metadata.tables) == {
        "users",
        "workspaces",
        "memberships",
        "user_model_credentials",
        "user_model_provider_settings",
        "user_account_settings",
        "admin_access_events",
        "personal_data_fences",
        "personal_deletion_receipts",
        "sources",
        "source_versions",
        "profile_versions",
        "role_versions",
        "role_progress",
        "interview_reviews",
        "role_requirement_decisions",
        "job_postings",
        "job_discovery_runs",
        "interview_preparation_plans",
        "saved_resources",
        "user_preferences",
        "learning_refreshes",
        "learning_results",
        "preparation_schedules",
        "chunks",
        "embedding_models",
        "chunk_embeddings",
        "infrastructure_checks",
        "research_tasks",
        "research_runs",
        "research_task_events",
        "task_user_questions",
        "research_outbox_events",
        "research_reports",
        "research_claims",
        "research_citations",
        "checkpoint_migrations",
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "model_budget_accounts",
        "model_run_budgets",
        "tool_operations",
        "tool_operation_evidence",
        "tool_attempts",
        "approvals",
        "usage_ledger",
        "model_run_consents",
        "model_run_evidence_seals",
        "model_run_evidence_seal_items",
        "model_report_publications",
        "local_auth_credentials",
        "local_auth_recovery_key_usage",
        "dispatcher_work_cursor",
    }
    for name, table in Base.metadata.tables.items():
        assert "CREATE TABLE" in str(CreateTable(table).compile(dialect=postgresql.dialect()))
        if name in {
            "memberships",
            "user_model_credentials",
            "user_model_provider_settings",
            "user_account_settings",
            "admin_access_events",
            "personal_data_fences",
            "personal_deletion_receipts",
            "sources",
            "source_versions",
            "profile_versions",
            "role_versions",
            "role_progress",
            "interview_reviews",
            "role_requirement_decisions",
            "job_postings",
            "job_discovery_runs",
            "interview_preparation_plans",
            "saved_resources",
            "user_preferences",
            "learning_refreshes",
            "learning_results",
            "preparation_schedules",
            "chunks",
            "embedding_models",
            "chunk_embeddings",
            "research_tasks",
            "research_runs",
            "research_task_events",
            "task_user_questions",
            "research_outbox_events",
            "research_reports",
            "research_claims",
            "research_citations",
            "checkpoints",
            "checkpoint_blobs",
            "checkpoint_writes",
            "model_budget_accounts",
            "model_run_budgets",
            "tool_operations",
            "tool_operation_evidence",
            "tool_attempts",
            "approvals",
            "usage_ledger",
            "model_run_consents",
            "model_run_evidence_seals",
            "model_run_evidence_seal_items",
            "model_report_publications",
        }:
            assert not table.c.workspace_id.nullable


def test_profile_versions_are_owner_scoped_immutable_snapshots():
    profile = Base.metadata.tables["profile_versions"]
    assert {
        "fk_profile_versions_owner",
        "fk_profile_versions_source",
    } == {constraint.name for constraint in profile.foreign_key_constraints}
    assert {
        "uq_profile_versions_owner_revision",
        "uq_profile_versions_owner_request",
    } <= {constraint.name for constraint in profile.constraints}
    assert {"owner_id", "content_json", "content_sha256", "request_id"} <= set(profile.c.keys())
    migration = (
        Path(__file__).resolve().parents[1] / "migrations/versions/0027_profile_versions.sql"
    ).read_text(encoding="utf-8")
    assert migration.count("ENABLE ROW LEVEL SECURITY") == 1
    assert migration.count("FORCE ROW LEVEL SECURITY") == 1
    assert "owner_id=cr_actor_id()" in migration
    assert "GRANT SELECT, INSERT ON profile_versions TO cr_app" in migration
    assert "GRANT SELECT, INSERT, UPDATE" not in migration
    assert "cr_model_consent_ready()" in migration
    assert "0027_profile_versions" in migration


def test_role_versions_are_owner_scoped_immutable_snapshots():
    roles = Base.metadata.tables["role_versions"]
    assert {"fk_role_versions_owner"} == {
        constraint.name for constraint in roles.foreign_key_constraints
    }
    assert {
        "workspace_id",
        "owner_id",
        "role_id",
        "revision",
        "request_id",
        "source_url",
    } <= set(roles.c.keys())
    migration = (
        Path(__file__).resolve().parents[1] / "migrations/versions/0028_role_versions.sql"
    ).read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in migration
    assert "FORCE ROW LEVEL SECURITY" in migration
    assert "owner_id=cr_actor_id()" in migration
    assert "GRANT SELECT, INSERT ON role_versions TO cr_app" in migration
    assert "has_table_privilege('cr_app','role_versions','DELETE') IS TRUE" in migration


def test_interview_preparation_plans_are_tenant_scoped_version_bound_drafts():
    plans = Base.metadata.tables["interview_preparation_plans"]
    assert {
        "fk_preparation_plans_owner",
        "fk_preparation_plans_role_version",
        "fk_preparation_plans_profile_version",
    } == {constraint.name for constraint in plans.foreign_key_constraints}
    assert "time_budget_seconds" in plans.c and not plans.c.workspace_id.nullable
    assert {
        "uq_preparation_plans_owner_request",
        "ck_preparation_plans_budget",
    } <= {constraint.name for constraint in plans.constraints}
    profile_versions = Base.metadata.tables["profile_versions"]
    assert "uq_profile_versions_owner_id_revision" in {
        constraint.name for constraint in profile_versions.constraints
    }
    migration = Path(__file__).resolve().parents[1] / (
        "migrations/versions/0030_interview_preparation_plans.sql"
    )
    sql = migration.read_text(encoding="utf-8")
    normalized_sql = " ".join(sql.split())
    assert "uq_profile_versions_owner_id_revision" in sql
    assert (
        "FOREIGN KEY (workspace_id, owner_id, profile_version_id, profile_revision)"
        in normalized_sql
    )
    assert "ENABLE ROW LEVEL SECURITY" in sql and "FORCE ROW LEVEL SECURITY" in sql
    assert "GRANT SELECT, INSERT ON interview_preparation_plans TO cr_app" in sql
    assert "cr_model_consent_ready()" in sql
