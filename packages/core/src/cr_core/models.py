"""S1 identity and immutable source-location records; no authentication or ingestion."""

from datetime import date, datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# Tables use explicit SQLAlchemy types and constraints; migrations keep a frozen DDL copy.
from cr_core.ledger_tables import ledger_tables  # noqa: E402

_ledger = ledger_tables(Base.metadata)


class ModelBudgetAccount(Base):
    __table__ = _ledger[0]


class ModelRunBudget(Base):
    __table__ = _ledger[1]


class ToolOperation(Base):
    __table__ = _ledger[2]


class ToolOperationEvidence(Base):
    __table__ = _ledger[3]


class ToolAttempt(Base):
    __table__ = _ledger[4]


class ModelApproval(Base):
    __table__ = _ledger[5]


class UsageLedger(Base):
    __table__ = _ledger[6]


class ModelRunConsent(Base):
    __table__ = _ledger[7]


class ModelRunEvidenceSeal(Base):
    __table__ = _ledger[8]


class ModelRunEvidenceSealItem(Base):
    __table__ = _ledger[9]


class ModelReportPublication(Base):
    __table__ = _ledger[10]


class Record:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Record, Base):
    __tablename__ = "users"
    issuer: Mapped[str] = mapped_column(Text)
    external_subject: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("issuer", "external_subject", name="uq_users_identity"),
        CheckConstraint(
            "btrim(issuer) <> '' AND btrim(external_subject) <> ''", name="ck_users_identity"
        ),
        CheckConstraint("status IN ('active', 'disabled', 'deleted')", name="ck_users_status"),
        CheckConstraint("version > 0", name="ck_users_version"),
    )


class Workspace(Record, Base):
    __tablename__ = "workspaces"
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="ck_workspaces_name"),
        CheckConstraint("status IN ('active', 'disabled', 'deleted')", name="ck_workspaces_status"),
        CheckConstraint("version > 0", name="ck_workspaces_version"),
    )


class Membership(Record, Base):
    __tablename__ = "memberships"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_memberships_member"),
        CheckConstraint("role IN ('owner', 'admin', 'member')", name="ck_memberships_role"),
        CheckConstraint("status IN ('active', 'revoked')", name="ck_memberships_status"),
        CheckConstraint("version > 0", name="ck_memberships_version"),
        Index("ix_memberships_user", "user_id"),
    )


class AdminAccessEvent(Base):
    __tablename__ = "admin_access_events"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    workspace_id: Mapped[UUID]
    actor_id: Mapped[UUID]
    action: Mapped[str] = mapped_column(String(24))
    decision: Mapped[str] = mapped_column(String(16))
    role_at_access: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "actor_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_admin_access_events_member",
        ),
        CheckConstraint(
            "action IN ('operations_view','audit_view')", name="ck_admin_access_events_action"
        ),
        CheckConstraint("decision IN ('allowed','denied')", name="ck_admin_access_events_decision"),
        CheckConstraint(
            "role_at_access IN ('owner','admin','member')", name="ck_admin_access_events_role"
        ),
        CheckConstraint(
            "(decision='allowed' AND role_at_access IN ('owner','admin')) "
            "OR (decision='denied' AND role_at_access='member')",
            name="ck_admin_access_events_binding",
        ),
        Index("ix_admin_access_events_workspace", "workspace_id", "created_at", "id"),
        Index("ix_admin_access_events_actor", "workspace_id", "actor_id", "created_at"),
    )


class PersonalDataFence(Base):
    __tablename__ = "personal_data_fences"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    last_erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_personal_data_fences_owner",
        ),
    )


class PersonalDeletionReceipt(Base):
    __tablename__ = "personal_deletion_receipts"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    request_id: Mapped[UUID] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(String(16))
    authorization_xid: Mapped[str] = mapped_column(
        String(32), server_default=text("pg_current_xact_id()::text")
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_personal_deletion_receipts_owner",
        ),
        CheckConstraint(
            "(state='started' AND completed_at IS NULL) OR "
            "(state='completed' AND completed_at IS NOT NULL)",
            name="ck_personal_deletion_receipts_state",
        ),
    )


class Source(Record, Base):
    __tablename__ = "sources"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    owner_id: Mapped[UUID | None] = mapped_column(server_default=func.cr_actor_id())
    kind: Mapped[str] = mapped_column(String(24))
    canonical_uri: Mapped[str | None] = mapped_column(Text)
    credential_ref: Mapped[str | None] = mapped_column(Text)
    access_scope: Mapped[str] = mapped_column(String(16), server_default="private")
    active_version_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_sources_workspace_id"),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_sources_owner",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "id", "active_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_sources_active_version",
            use_alter=True,
            deferrable=True,
        ),
        CheckConstraint(
            "kind IN ('jd', 'personal_file', 'web', 'paper', 'repository')", name="ck_sources_kind"
        ),
        CheckConstraint("access_scope IN ('private', 'workspace')", name="ck_sources_scope"),
        CheckConstraint(
            "canonical_uri IS NULL OR btrim(canonical_uri) <> ''", name="ck_sources_uri"
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'disabled', 'deleted')", name="ck_sources_status"
        ),
        CheckConstraint("version > 0", name="ck_sources_version"),
        CheckConstraint(
            "access_scope = 'workspace' OR owner_id IS NOT NULL",
            name="ck_sources_private_owner",
        ),
        Index("ix_sources_workspace_status", "workspace_id", "status"),
        Index("ix_sources_workspace_owner", "workspace_id", "owner_id"),
        Index(
            "uq_sources_workspace_uri",
            "workspace_id",
            "canonical_uri",
            unique=True,
            postgresql_where=text("access_scope = 'workspace' AND canonical_uri IS NOT NULL"),
        ),
        Index(
            "uq_sources_private_owner_uri",
            "workspace_id",
            "owner_id",
            "canonical_uri",
            unique=True,
            postgresql_where=text("access_scope = 'private' AND canonical_uri IS NOT NULL"),
        ),
    )


class SourceVersion(Record, Base):
    """Publication is sealed; tombstoning locks the owning source via DB triggers."""

    __tablename__ = "source_versions"
    workspace_id: Mapped[UUID]
    source_id: Mapped[UUID]
    content_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    etag: Mapped[str | None] = mapped_column(Text)
    commit_sha: Mapped[str | None] = mapped_column(Text)
    object_key: Mapped[str] = mapped_column(Text)
    storage_format: Mapped[str] = mapped_column(Text, server_default="legacy-v1")
    manifest_sha256: Mapped[str | None] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(Text)
    index_config_version: Mapped[str] = mapped_column(Text)
    embedding_model_id: Mapped[str | None] = mapped_column(Text)
    index_status: Mapped[str] = mapped_column(String(16), server_default="pending")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", "embedding_model_id", name="uq_versions_embedding"),
        ForeignKeyConstraint(
            ["workspace_id", "embedding_model_id"],
            ["embedding_models.workspace_id", "embedding_models.id"],
            name="fk_versions_embedding",
        ),
        CheckConstraint(
            "(embedding_model_id IS NULL AND index_config_version NOT LIKE 'markdown-hybrid-v1:%') OR "
            "(embedding_model_id IS NOT NULL AND index_config_version LIKE 'markdown-hybrid-v1:%')",
            name="ck_versions_embedding_config",
        ),
        UniqueConstraint("workspace_id", "id", name="uq_source_versions_workspace_id"),
        UniqueConstraint("workspace_id", "source_id", "id", name="uq_source_versions_source_id"),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "content_hash",
            "parser_version",
            "index_config_version",
            name="uq_source_versions_content",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_source_versions_source",
        ),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_source_versions_hash"),
        CheckConstraint(
            "(storage_format = 'legacy-v1' AND manifest_sha256 IS NULL) OR "
            "(storage_format = 'sha256-v1' AND manifest_sha256 IS NOT NULL "
            "AND manifest_sha256 ~ '^[0-9a-f]{64}$')",
            name="ck_source_versions_storage",
        ),
        CheckConstraint(
            "btrim(object_key) <> '' AND btrim(parser_version) <> '' AND btrim(index_config_version) <> ''",
            name="ck_source_versions_config",
        ),
        CheckConstraint(
            "index_status IN ('pending', 'indexing', 'ready', 'failed', 'deleted')",
            name="ck_source_versions_status",
        ),
        CheckConstraint("version > 0", name="ck_source_versions_version"),
        CheckConstraint(
            "(published_at IS NULL AND index_status <> 'ready') OR "
            "(published_at IS NOT NULL AND index_status IN ('ready','deleted'))",
            name="ck_source_versions_publication",
        ),
    )


class ProfileVersion(Base):
    __tablename__ = "profile_versions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column()
    owner_id: Mapped[UUID] = mapped_column()
    revision: Mapped[int] = mapped_column(Integer)
    schema_version: Mapped[str] = mapped_column(String(32))
    content_json: Mapped[dict] = mapped_column(JSONB)
    content_sha256: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[UUID] = mapped_column()
    source_version_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_profile_versions_workspace_id"),
        UniqueConstraint(
            "workspace_id",
            "owner_id",
            "revision",
            name="uq_profile_versions_owner_revision",
        ),
        UniqueConstraint(
            "workspace_id",
            "owner_id",
            "id",
            "revision",
            name="uq_profile_versions_owner_id_revision",
        ),
        UniqueConstraint(
            "workspace_id", "owner_id", "request_id", name="uq_profile_versions_owner_request"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_profile_versions_owner",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.id"],
            name="fk_profile_versions_source",
        ),
        CheckConstraint(
            "schema_version = 'interview-profile-v1'",
            name="ck_profile_versions_schema",
        ),
        CheckConstraint(
            "jsonb_typeof(content_json) = 'object' AND content_json <> '{}'::jsonb",
            name="ck_profile_versions_content",
        ),
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_profile_versions_content_sha256",
        ),
        CheckConstraint("revision > 0", name="ck_profile_versions_revision"),
        CheckConstraint("revision <= 100000", name="ck_profile_versions_revision_limit"),
        Index("ix_profile_versions_source", "workspace_id", "source_version_id"),
    )


class RoleProgress(Base):
    __tablename__ = "role_progress"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    role_id: Mapped[UUID] = mapped_column(primary_key=True)
    role_revision: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "role_id", "role_revision"],
            [
                "role_versions.workspace_id",
                "role_versions.owner_id",
                "role_versions.role_id",
                "role_versions.revision",
            ],
            name="fk_role_progress_role",
        ),
        CheckConstraint("revision > 0", name="ck_role_progress_revision"),
        CheckConstraint(
            "stage IN ('watching','preparing','applied')", name="ck_role_progress_stage"
        ),
    )


class InterviewReview(Base):
    __tablename__ = "interview_reviews"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    role_id: Mapped[UUID] = mapped_column()
    role_revision: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    interview_date: Mapped[date] = mapped_column(Date)
    round_name: Mapped[str] = mapped_column(String(60))
    outcome: Mapped[str] = mapped_column(String(16))
    rejection_reason: Mapped[str | None] = mapped_column(String(24))
    notes: Mapped[str] = mapped_column(String(4000))
    next_practice: Mapped[str] = mapped_column(String(240))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "role_id", "role_revision"],
            [
                "role_versions.workspace_id",
                "role_versions.owner_id",
                "role_versions.role_id",
                "role_versions.revision",
            ],
            name="fk_interview_reviews_role",
        ),
        CheckConstraint("revision > 0", name="ck_interview_reviews_revision"),
        CheckConstraint("btrim(round_name) <> ''", name="ck_interview_reviews_round"),
        CheckConstraint(
            "outcome IN ('pending','passed','rejected','offer')",
            name="ck_interview_reviews_outcome",
        ),
        CheckConstraint(
            "rejection_reason IS NULL OR (outcome='rejected' AND rejection_reason IN "
            "('technical','experience','communication','role_fit','hiring_change','other'))",
            name="ck_interview_reviews_reason",
        ),
        Index(
            "ix_interview_reviews_role",
            "workspace_id",
            "owner_id",
            "role_id",
            "interview_date",
            "id",
        ),
    )


class RoleVersion(Base):
    __tablename__ = "role_versions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column()
    owner_id: Mapped[UUID] = mapped_column()
    role_id: Mapped[UUID] = mapped_column()
    revision: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[UUID] = mapped_column()
    title: Mapped[str] = mapped_column(String(120))
    company: Mapped[str | None] = mapped_column(String(120))
    location: Mapped[str | None] = mapped_column(String(120))
    source_kind: Mapped[str] = mapped_column(String(24))
    source_url: Mapped[str | None] = mapped_column(Text)
    discovery_provider: Mapped[str | None] = mapped_column(String(32))
    provider_job_id: Mapped[str | None] = mapped_column(String(120))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    availability: Mapped[str | None] = mapped_column(String(32))
    archived: Mapped[bool] = mapped_column(server_default=text("false"))
    description: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_role_versions_workspace_id"),
        UniqueConstraint(
            "workspace_id",
            "owner_id",
            "role_id",
            "revision",
            name="uq_role_versions_owner_revision",
        ),
        UniqueConstraint(
            "workspace_id", "owner_id", "request_id", name="uq_role_versions_owner_request"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_role_versions_owner",
        ),
        CheckConstraint("revision > 0 AND revision <= 100000", name="ck_role_versions_revision"),
        CheckConstraint("btrim(title) <> ''", name="ck_role_versions_title"),
        CheckConstraint(
            "btrim(description) <> '' AND length(description) <= 12000",
            name="ck_role_versions_description",
        ),
        CheckConstraint(
            "source_kind IN ('manual', 'user_url', 'platform')", name="ck_role_versions_source_kind"
        ),
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name="ck_role_versions_content_sha256"
        ),
        CheckConstraint(
            "source_url IS NULL OR (source_url ~ '^https?://' AND source_url !~ '^https?://[^/]*@')",
            name="ck_role_versions_source_url",
        ),
        CheckConstraint(
            "(discovery_provider IS NULL AND provider_job_id IS NULL "
            "AND published_at IS NULL AND fetched_at IS NULL AND availability IS NULL) OR "
            "(source_kind = 'platform' AND discovery_provider IS NOT NULL "
            "AND discovery_provider ~ '^[a-z][a-z0-9_-]{0,31}$' "
            "AND provider_job_id IS NOT NULL "
            "AND provider_job_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$' "
            "AND source_url IS NOT NULL AND fetched_at IS NOT NULL "
            "AND availability IS NOT NULL AND availability = 'listed_at_fetch')",
            name="ck_role_versions_discovery_provenance",
        ),
        Index("ix_role_versions_owner", "workspace_id", "owner_id", "created_at"),
    )


class JobPosting(Base):
    __tablename__ = "job_postings"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column()
    owner_id: Mapped[UUID] = mapped_column()
    platform: Mapped[str] = mapped_column(String(24))
    platform_job_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(120))
    company: Mapped[str] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(500))
    salary: Mapped[str | None] = mapped_column(String(120))
    salary_min: Mapped[int | None] = mapped_column(Integer)
    salary_max: Mapped[int | None] = mapped_column(Integer)
    salary_months: Mapped[int | None] = mapped_column(Integer)
    salary_bucket: Mapped[str | None] = mapped_column(String(16))
    experience: Mapped[str | None] = mapped_column(String(16))
    education: Mapped[str | None] = mapped_column(String(16))
    industry: Mapped[str | None] = mapped_column(String(64))
    company_size: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str | None] = mapped_column(String(200))
    requirements: Mapped[str] = mapped_column(Text)
    duties: Mapped[str] = mapped_column(Text)
    career: Mapped[str | None] = mapped_column(String(120))
    source_url: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    discovery_run_id: Mapped[UUID | None] = mapped_column(nullable=True)
    deliver_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "owner_id",
            "platform",
            "platform_job_id",
            name="uq_job_postings_owner_platform_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_job_postings_owner",
        ),
        CheckConstraint("platform = 'nowcoder'", name="ck_job_postings_platform"),
        CheckConstraint("platform_job_id > 0", name="ck_job_postings_platform_job_id"),
        CheckConstraint(
            "btrim(title) <> '' AND btrim(company) <> ''", name="ck_job_postings_identity"
        ),
        CheckConstraint("length(city) <= 500", name="ck_job_postings_city"),
        CheckConstraint(
            "btrim(requirements) <> '' AND length(requirements) <= 12000",
            name="ck_job_postings_requirements",
        ),
        CheckConstraint(
            "btrim(duties) <> '' AND length(duties) <= 12000", name="ck_job_postings_duties"
        ),
        CheckConstraint(
            "source_url ~ '^https://www\\.nowcoder\\.com/jobs/detail/[1-9][0-9]{0,11}$'",
            name="ck_job_postings_source_url",
        ),
        CheckConstraint(
            "salary_min IS NULL OR salary_min BETWEEN 0 AND 10000",
            name="ck_job_postings_salary_min",
        ),
        CheckConstraint(
            "salary_max IS NULL OR salary_max BETWEEN 0 AND 10000",
            name="ck_job_postings_salary_max",
        ),
        CheckConstraint(
            "salary_min IS NULL OR salary_max IS NULL OR salary_max >= salary_min",
            name="ck_job_postings_salary_range",
        ),
        CheckConstraint(
            "salary_months IS NULL OR salary_months BETWEEN 1 AND 36",
            name="ck_job_postings_salary_months",
        ),
        CheckConstraint(
            "salary_bucket IS NULL OR salary_bucket IN "
            "('3K以下','3-5K','5-10K','10-15K','15-20K','20-30K','30-50K','50K以上')",
            name="ck_job_postings_salary_bucket",
        ),
        CheckConstraint("status IN ('active','expired','unknown')", name="ck_job_postings_status"),
        Index("ix_job_postings_owner_fetched", "workspace_id", "owner_id", "fetched_at", "id"),
        Index(
            "ix_job_postings_owner_discovery_run",
            "workspace_id",
            "owner_id",
            "discovery_run_id",
        ),
    )


class JobDiscoveryRun(Base):
    __tablename__ = "job_discovery_runs"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column()
    owner_id: Mapped[UUID] = mapped_column()
    request_id: Mapped[UUID] = mapped_column()
    platform: Mapped[str] = mapped_column(String(24), server_default="nowcoder")
    query: Mapped[str] = mapped_column(String(120))
    city: Mapped[str | None] = mapped_column(String(120))
    result_limit: Mapped[int] = mapped_column(Integer)
    input_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    scanned_count: Mapped[int] = mapped_column(Integer, server_default="0")
    skipped_count: Mapped[int] = mapped_column(Integer, server_default="0")
    discovered_count: Mapped[int] = mapped_column(Integer, server_default="0")
    lease_owner: Mapped[str | None] = mapped_column(String(160))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "owner_id", "request_id", name="uq_job_discovery_runs_request"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_job_discovery_runs_owner",
        ),
        CheckConstraint("platform = 'nowcoder'", name="ck_job_discovery_runs_platform"),
        CheckConstraint("btrim(query) <> ''", name="ck_job_discovery_runs_query"),
        CheckConstraint("result_limit BETWEEN 1 AND 100", name="ck_job_discovery_runs_limit"),
        CheckConstraint("input_sha256 ~ '^[0-9a-f]{64}$'", name="ck_job_discovery_runs_digest"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','partial','failed')",
            name="ck_job_discovery_runs_status",
        ),
        CheckConstraint(
            "scanned_count >= 0 AND skipped_count >= 0 AND discovered_count >= 0 AND attempts >= 0",
            name="ck_job_discovery_runs_counts",
        ),
        Index(
            "ix_job_discovery_runs_owner_created",
            "workspace_id",
            "owner_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_job_discovery_runs_dispatch",
            "created_at",
            "id",
            postgresql_where=text("status='queued'"),
        ),
    )


class PreparationSchedule(Base):
    __tablename__ = "preparation_schedules"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    availability_json: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    items_json: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_preparation_schedules_owner",
        ),
        CheckConstraint(
            "revision BETWEEN 1 AND 1000000000", name="ck_preparation_schedules_revision"
        ),
        CheckConstraint(
            "availability_json IS NULL OR jsonb_typeof(availability_json)='object'",
            name="ck_preparation_schedules_availability",
        ),
        CheckConstraint(
            "jsonb_typeof(items_json)='array' AND jsonb_array_length(items_json)<=500",
            name="ck_preparation_schedules_items",
        ),
    )


class UserPreference(Base):
    __tablename__ = "user_preferences"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    time_budget_seconds: Mapped[int] = mapped_column(Integer)
    timezone: Mapped[str] = mapped_column(String(64))
    memory_reuse_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    remind_questions: Mapped[bool] = mapped_column(server_default=text("false"))
    remind_results: Mapped[bool] = mapped_column(server_default=text("false"))
    remind_interrupted: Mapped[bool] = mapped_column(server_default=text("false"))
    learning_auto_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    learning_notify_new: Mapped[bool] = mapped_column(server_default=text("false"))
    learning_dismissed_urls: Mapped[list[str]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    diagnostic_snapshots: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    job_dismissed: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    feedback_tone: Mapped[str] = mapped_column(String(16), server_default="direct")
    daily_minutes: Mapped[int] = mapped_column(Integer, server_default="30")
    preferred_days: Mapped[list[int]] = mapped_column(
        JSONB, server_default=text("'[1,2,3,4,5]'::jsonb")
    )
    global_note: Mapped[str | None] = mapped_column(Text)
    notify_report_done: Mapped[bool] = mapped_column(server_default=text("false"))
    notify_overdue: Mapped[bool] = mapped_column(server_default=text("false"))
    use_personal_background: Mapped[bool] = mapped_column(server_default=text("true"))
    use_saved_sources: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_user_preferences_owner",
        ),
        CheckConstraint("revision BETWEEN 1 AND 100001", name="ck_user_preferences_revision"),
        CheckConstraint(
            "jsonb_typeof(learning_dismissed_urls) = 'array' "
            "AND jsonb_array_length(learning_dismissed_urls) <= 1000",
            name="ck_learning_dismissed_urls",
        ),
        CheckConstraint(
            "jsonb_typeof(diagnostic_snapshots) = 'array' "
            "AND jsonb_array_length(diagnostic_snapshots) <= 50",
            name="ck_diagnostic_snapshots",
        ),
        CheckConstraint(
            "jsonb_typeof(job_dismissed) = 'array' AND jsonb_array_length(job_dismissed) <= 1000",
            name="ck_job_dismissed",
        ),
        CheckConstraint(
            "time_budget_seconds IN (600,1200,1800)", name="ck_user_preferences_budget"
        ),
        CheckConstraint(
            "NOT learning_notify_new OR learning_auto_enabled", name="ck_learning_notify_enabled"
        ),
        CheckConstraint(
            "timezone IN ('Asia/Shanghai','Asia/Hong_Kong','Asia/Tokyo','UTC',"
            "'America/Los_Angeles','America/New_York','Europe/London')",
            name="ck_user_preferences_timezone",
        ),
    )


class LearningRefresh(Base):
    __tablename__ = "learning_refreshes"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    next_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claim_id: Mapped[UUID | None]
    result: Mapped[dict | None] = mapped_column(JSONB)
    failed: Mapped[bool] = mapped_column(server_default=text("false"))
    new_count: Mapped[int] = mapped_column(server_default=text("0"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["user_preferences.workspace_id", "user_preferences.owner_id"],
            name="fk_learning_refresh_owner",
            ondelete="CASCADE",
        ),
        CheckConstraint("new_count BETWEEN 0 AND 8", name="ck_learning_refresh_new_count"),
    )


class LearningResult(Base):
    __tablename__ = "learning_results"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    role_id: Mapped[UUID] = mapped_column(primary_key=True)
    topic: Mapped[str] = mapped_column(String(32), primary_key=True)
    role_revision: Mapped[int] = mapped_column(Integer)
    profile_revision: Mapped[int] = mapped_column(Integer)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    incomplete: Mapped[bool]
    items: Mapped[list] = mapped_column(JSONB)
    next_search_page: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    __table_args__ = (
        CheckConstraint("next_search_page BETWEEN 1 AND 66", name="ck_learning_results_page"),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "role_id", "role_revision"],
            [
                "role_versions.workspace_id",
                "role_versions.owner_id",
                "role_versions.role_id",
                "role_versions.revision",
            ],
            name="fk_learning_results_role",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "profile_revision"],
            [
                "profile_versions.workspace_id",
                "profile_versions.owner_id",
                "profile_versions.revision",
            ],
            name="fk_learning_results_profile",
        ),
        CheckConstraint(
            "jsonb_typeof(items) = 'array' AND jsonb_array_length(items) <= 8 "
            "AND octet_length(items::text) <= 50000",
            name="ck_learning_results_items",
        ),
    )


class RoleRequirementDecision(Base):
    __tablename__ = "role_requirement_decisions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column()
    owner_id: Mapped[UUID] = mapped_column()
    role_id: Mapped[UUID] = mapped_column()
    requirement_line: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[UUID] = mapped_column()
    request_sha256: Mapped[str] = mapped_column(String(64))
    role_revision: Mapped[int] = mapped_column(Integer)
    role_sha256: Mapped[str] = mapped_column(String(64))
    profile_version_id: Mapped[UUID] = mapped_column()
    profile_revision: Mapped[int] = mapped_column(Integer)
    profile_sha256: Mapped[str] = mapped_column(String(64))
    requirement_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    detail: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "owner_id", "request_id", name="uq_requirement_decisions_request"
        ),
        UniqueConstraint(
            "workspace_id",
            "owner_id",
            "role_id",
            "requirement_line",
            "revision",
            name="uq_requirement_decisions_revision",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_requirement_decisions_owner",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "role_id", "role_revision"],
            [
                "role_versions.workspace_id",
                "role_versions.owner_id",
                "role_versions.role_id",
                "role_versions.revision",
            ],
            name="fk_requirement_decisions_role_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "profile_version_id", "profile_revision"],
            [
                "profile_versions.workspace_id",
                "profile_versions.owner_id",
                "profile_versions.id",
                "profile_versions.revision",
            ],
            name="fk_requirement_decisions_profile_version",
        ),
        CheckConstraint("requirement_line > 0", name="ck_requirement_decisions_line"),
        CheckConstraint("revision BETWEEN 1 AND 100000", name="ck_requirement_decisions_revision"),
        CheckConstraint(
            "role_revision > 0 AND profile_revision > 0",
            name="ck_requirement_decisions_revisions",
        ),
        CheckConstraint(
            "request_sha256 ~ '^[0-9a-f]{64}$' AND role_sha256 ~ '^[0-9a-f]{64}$' "
            "AND profile_sha256 ~ '^[0-9a-f]{64}$' AND requirement_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_requirement_decisions_hashes",
        ),
        CheckConstraint(
            "status IN ('has_experience','no_experience','unsure','cleared') "
            "AND length(detail) <= 4000 "
            "AND (status <> 'has_experience' OR btrim(detail) <> '')",
            name="ck_requirement_decisions_content",
        ),
        Index(
            "ix_requirement_decisions_latest",
            "workspace_id",
            "owner_id",
            "role_id",
            "requirement_line",
            text("revision DESC"),
        ),
    )


class UserModelCredential(Base):
    __tablename__ = "user_model_credentials"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_user_model_credentials_owner",
        ),
        CheckConstraint(
            "provider ~ '^[a-z][a-z0-9_-]{0,31}$'",
            name="ck_user_model_credentials_provider",
        ),
        CheckConstraint(
            "length(ciphertext) BETWEEN 32 AND 4096",
            name="ck_user_model_credentials_ciphertext",
        ),
    )


class UserModelProviderSetting(Base):
    __tablename__ = "user_model_provider_settings"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    base_url: Mapped[str | None] = mapped_column(Text)
    models: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    active_model: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_model_provider_settings_owner",
        ),
        CheckConstraint(
            "provider IN ('platform','deepseek','openai','qwen','zhipu','custom')",
            name="ck_model_provider_settings_provider",
        ),
        CheckConstraint(
            "revision BETWEEN 1 AND 1000000000", name="ck_model_provider_settings_revision"
        ),
        Index(
            "uq_model_provider_settings_enabled",
            "workspace_id",
            "owner_id",
            unique=True,
            postgresql_where=text("enabled"),
        ),
    )


class LocalAuthCredential(Base):
    __tablename__ = "local_auth_credentials"
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column()
    username: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    recovery_code_hash: Mapped[str] = mapped_column(String(64))
    recovery_key_id: Mapped[str] = mapped_column(String(64), server_default="legacy-redis-v1")
    auth_version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_local_auth_membership",
        ),
        CheckConstraint(
            "username=lower(username) AND username ~ '^[a-z][a-z0-9_.-]{2,31}$'",
            name="ck_local_auth_username",
        ),
        CheckConstraint(
            r"password_hash ~ '^scrypt\$16384\$8\$1\$[A-Za-z0-9_-]{22}\$[0-9a-f]{64}$'",
            name="ck_local_auth_password_hash",
        ),
        CheckConstraint(
            "recovery_code_hash ~ '^[0-9a-f]{64}$'", name="ck_local_auth_recovery_hash"
        ),
        CheckConstraint(
            "recovery_key_id ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'",
            name="ck_local_auth_recovery_key_id",
        ),
        CheckConstraint("auth_version BETWEEN 1 AND 1000000000", name="ck_local_auth_version"),
        Index("uq_local_auth_username", "username", unique=True),
    )


class LocalAuthRecoveryKeyUsage(Base):
    __tablename__ = "local_auth_recovery_key_usage"
    key_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserAccountSetting(Base):
    __tablename__ = "user_account_settings"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    display_name: Mapped[str | None] = mapped_column(Text)
    avatar_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    avatar_content_type: Mapped[str | None] = mapped_column(String(32))
    avatar_sha256: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(Text)
    pending_email: Mapped[str | None] = mapped_column(Text)
    email_code_sha256: Mapped[str | None] = mapped_column(String(64))
    email_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_user_account_settings_owner",
        ),
        CheckConstraint(
            "revision BETWEEN 1 AND 1000000000", name="ck_user_account_settings_revision"
        ),
    )


class SavedResource(Base):
    __tablename__ = "saved_resources"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(160))
    url: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(48), server_default="")
    note: Mapped[str] = mapped_column(Text, server_default="")
    tags: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    file_name: Mapped[str | None] = mapped_column(String(160))
    file_content_type: Mapped[str | None] = mapped_column(String(48))
    file_size: Mapped[int | None] = mapped_column(Integer)
    file_sha256: Mapped[str | None] = mapped_column(String(64))
    file_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    file_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_id: Mapped[UUID | None]
    source_version_id: Mapped[UUID | None]
    origin: Mapped[str] = mapped_column(String(16), server_default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_saved_resources_owner",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_saved_resources_source_version",
        ),
        CheckConstraint("revision BETWEEN 1 AND 100001", name="ck_saved_resources_revision"),
        CheckConstraint("btrim(title) <> ''", name="ck_saved_resources_title"),
        CheckConstraint(
            "length(note) <= 12000 AND (url IS NOT NULL OR btrim(note) <> '' "
            "OR file_bytes IS NOT NULL OR file_deleted_at IS NOT NULL)",
            name="ck_saved_resources_content",
        ),
        CheckConstraint(
            "(file_bytes IS NULL AND file_name IS NULL AND file_content_type IS NULL "
            "AND file_size IS NULL AND file_sha256 IS NULL AND file_deleted_at IS NULL) OR "
            "(file_bytes IS NOT NULL AND file_name IS NOT NULL AND file_content_type IS NOT NULL "
            "AND file_size IS NOT NULL AND file_sha256 IS NOT NULL "
            "AND file_content_type IN ('application/pdf','text/plain','text/markdown') "
            "AND file_size=octet_length(file_bytes) AND file_size BETWEEN 1 AND 2097152 "
            "AND file_sha256 ~ '^[0-9a-f]{64}$' AND file_deleted_at IS NULL) OR "
            "(file_bytes IS NULL AND file_name IS NOT NULL AND file_content_type IS NOT NULL "
            "AND file_size IS NOT NULL AND file_sha256 IS NOT NULL "
            "AND file_content_type IN ('application/pdf','text/plain','text/markdown') "
            "AND file_size BETWEEN 1 AND 2097152 AND file_sha256 ~ '^[0-9a-f]{64}$' "
            "AND file_deleted_at IS NOT NULL)",
            name="ck_saved_resources_file_state",
        ),
        CheckConstraint(
            "url IS NULL OR (length(url) <= 2048 AND url ~ '^https?://' AND url !~ '^https?://[^/]*@')",
            name="ck_saved_resources_url",
        ),
        CheckConstraint(
            "(source_id IS NULL) = (source_version_id IS NULL)",
            name="ck_saved_resources_source_pair",
        ),
        CheckConstraint(
            "origin IN ('manual','discover','report')",
            name="ck_saved_resources_origin",
        ),
        CheckConstraint(
            "jsonb_typeof(tags) = 'array' AND jsonb_array_length(tags) <= 8",
            name="ck_saved_resources_tags",
        ),
        Index("ix_saved_resources_owner_updated", "workspace_id", "owner_id", "updated_at"),
        Index(
            "uq_saved_resources_owner_url",
            "workspace_id",
            "owner_id",
            "url",
            unique=True,
            postgresql_where=text("removed_at IS NULL AND url IS NOT NULL"),
        ),
    )


class InterviewPreparationPlan(Base):
    __tablename__ = "interview_preparation_plans"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column()
    owner_id: Mapped[UUID] = mapped_column()
    request_id: Mapped[UUID] = mapped_column()
    role_id: Mapped[UUID] = mapped_column()
    role_revision: Mapped[int] = mapped_column(Integer)
    role_sha256: Mapped[str] = mapped_column(String(64))
    profile_version_id: Mapped[UUID] = mapped_column()
    profile_revision: Mapped[int] = mapped_column(Integer)
    profile_sha256: Mapped[str] = mapped_column(String(64))
    deliverables_json: Mapped[list] = mapped_column(JSONB)
    time_budget_seconds: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[dict] = mapped_column(JSONB)
    snapshot_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "owner_id", "request_id", name="uq_preparation_plans_owner_request"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_preparation_plans_owner",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "role_id", "role_revision"],
            [
                "role_versions.workspace_id",
                "role_versions.owner_id",
                "role_versions.role_id",
                "role_versions.revision",
            ],
            name="fk_preparation_plans_role_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id", "profile_version_id", "profile_revision"],
            [
                "profile_versions.workspace_id",
                "profile_versions.owner_id",
                "profile_versions.id",
                "profile_versions.revision",
            ],
            name="fk_preparation_plans_profile_version",
        ),
        CheckConstraint(
            "role_revision > 0 AND profile_revision > 0", name="ck_preparation_plans_revisions"
        ),
        CheckConstraint(
            "role_sha256 ~ '^[0-9a-f]{64}$' AND profile_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_preparation_plans_input_hashes",
        ),
        CheckConstraint(
            "jsonb_typeof(deliverables_json) = 'array' AND jsonb_array_length(deliverables_json) BETWEEN 1 AND 3",
            name="ck_preparation_plans_deliverables",
        ),
        CheckConstraint(
            "time_budget_seconds IN (600, 1200, 1800)", name="ck_preparation_plans_budget"
        ),
        CheckConstraint(
            "jsonb_typeof(snapshot_json) = 'object' AND snapshot_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_preparation_plans_snapshot",
        ),
        Index("ix_preparation_plans_owner_created", "workspace_id", "owner_id", "created_at"),
    )


class Chunk(Record, Base):
    __tablename__ = "chunks"
    workspace_id: Mapped[UUID]
    source_version_id: Mapped[UUID]
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    tokenized_text: Mapped[str] = mapped_column(Text, server_default="")
    tsvector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, tokenized_text)", persisted=True)
    )
    locator_json: Mapped[dict] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("workspace_id", "source_version_id", "id", name="uq_chunks_version_id"),
        UniqueConstraint("workspace_id", "id", name="uq_chunks_workspace_id"),
        UniqueConstraint("workspace_id", "source_version_id", "ordinal", name="uq_chunks_ordinal"),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.id"],
            name="fk_chunks_source_version",
        ),
        CheckConstraint("ordinal >= 0", name="ck_chunks_ordinal"),
        CheckConstraint("btrim(text) <> ''", name="ck_chunks_text"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_chunks_hash"),
        CheckConstraint(
            "jsonb_typeof(locator_json) = 'object' AND locator_json <> '{}'::jsonb",
            name="ck_chunks_locator",
        ),
        Index("ix_chunks_tsvector", "tsvector", postgresql_using="gin"),
    )


class EmbeddingModel(Base):
    __tablename__ = "embedding_models"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    dimension: Mapped[int] = mapped_column(Integer)
    config_json: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        CheckConstraint("id ~ '^embedding-v1:[0-9a-f]{64}$'", name="ck_embedding_model_id"),
        CheckConstraint(
            "dimension BETWEEN 1 AND 16000 AND config_json->>'dimension'=dimension::text",
            name="ck_embedding_model_dimension",
        ),
        CheckConstraint("jsonb_typeof(config_json)='object'", name="ck_embedding_model_config"),
    )


class ChunkEmbedding(Base):
    __tablename__ = "chunk_embeddings"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_version_id: Mapped[UUID]
    # Dimension-agnostic; a trigger binds each row to its model's registered dimension.
    vector: Mapped[list[float]] = mapped_column(VECTOR())
    windows_json: Mapped[list] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "chunk_id"],
            ["chunks.workspace_id", "chunks.source_version_id", "chunks.id"],
            name="fk_embedding_chunk",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "model_id"],
            [
                "source_versions.workspace_id",
                "source_versions.id",
                "source_versions.embedding_model_id",
            ],
            name="fk_embedding_version_model",
        ),
        CheckConstraint("vector_norm(vector)>0", name="ck_embedding_nonzero"),
        CheckConstraint(
            "jsonb_typeof(windows_json)='array' AND jsonb_array_length(windows_json)>0",
            name="ck_embedding_windows",
        ),
    )


class ResearchTask(Base):
    __tablename__ = "research_tasks"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID]
    task_type: Mapped[str] = mapped_column(String(32), server_default="source_research")
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), server_default="queued")
    current_run_id: Mapped[UUID | None]
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    cancel_requested: Mapped[bool] = mapped_column(server_default="false")
    pause_requested: Mapped[bool] = mapped_column(server_default="false")
    model_ledger_required: Mapped[bool] = mapped_column(server_default="false")
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_research_tasks_owner",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "id", "current_run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_research_tasks_current_run",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        CheckConstraint("task_type='source_research'", name="ck_research_tasks_type"),
        CheckConstraint(
            "btrim(goal) <> '' AND char_length(goal) <= 4000", name="ck_research_tasks_goal"
        ),
        CheckConstraint(
            "status IN ('queued','running','waiting_user','paused','retry_wait','reconciling',"
            "'succeeded','partial','failed','cancelled')",
            name="ck_research_tasks_status",
        ),
        CheckConstraint("version > 0", name="ck_research_tasks_version"),
        Index("ix_research_tasks_workspace_status", "workspace_id", "status", "created_at"),
    )


class ResearchRun(Base):
    __tablename__ = "research_runs"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    task_id: Mapped[UUID]
    parent_run_id: Mapped[UUID | None]
    generation: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), server_default="queued")
    graph_version: Mapped[str] = mapped_column(Text)
    model_ledger_required: Mapped[bool] = mapped_column(server_default="false")
    input_snapshot: Mapped[dict] = mapped_column(JSONB)
    budget: Mapped[dict] = mapped_column(JSONB)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fencing_token: Mapped[int] = mapped_column(Integer, server_default="0")
    resume_no: Mapped[int] = mapped_column(Integer, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("workspace_id", "task_id", "id", name="uq_research_runs_task_id"),
        UniqueConstraint(
            "workspace_id", "task_id", "generation", name="uq_research_runs_generation"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["research_tasks.workspace_id", "research_tasks.id"],
            name="fk_research_runs_task",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "parent_run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_research_runs_parent",
        ),
        CheckConstraint(
            "generation > 0 AND fencing_token >= 0", name="ck_research_runs_generation"
        ),
        CheckConstraint(
            "status IN ('queued','running','waiting_user','paused','retry_wait','reconciling',"
            "'succeeded','partial','failed','cancelled')",
            name="ck_research_runs_status",
        ),
        CheckConstraint("jsonb_typeof(input_snapshot)='object'", name="ck_research_runs_input"),
        CheckConstraint("jsonb_typeof(budget)='object'", name="ck_research_runs_budget"),
        CheckConstraint("btrim(graph_version) <> ''", name="ck_research_runs_graph_version"),
        CheckConstraint(
            "(status='running' AND lease_owner IS NOT NULL AND lease_until IS NOT NULL) OR "
            "(status<>'running')",
            name="ck_research_runs_lease",
        ),
        CheckConstraint("resume_no >= 0", name="ck_research_runs_resume_no"),
        Index("ix_research_runs_lease", "status", "lease_until"),
    )


class TaskUserQuestions(Base):
    __tablename__ = "task_user_questions"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID]
    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_no: Mapped[int] = mapped_column(Integer, primary_key=True, server_default="1")
    owner_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    plan_digest: Mapped[str] = mapped_column(String(64))
    questions_json: Mapped[list] = mapped_column(JSONB)
    answers_json: Mapped[list] = mapped_column(JSONB, server_default="[]")
    submitted_request_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_task_questions_run",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_task_questions_owner",
        ),
        CheckConstraint("revision BETWEEN 1 AND 100001", name="ck_task_questions_revision"),
        CheckConstraint("batch_no BETWEEN 1 AND 3", name="ck_task_user_questions_batch_no"),
        CheckConstraint("plan_digest ~ '^[0-9a-f]{64}$'", name="ck_task_questions_digest"),
        CheckConstraint(
            "jsonb_typeof(questions_json)='array' AND jsonb_array_length(questions_json) BETWEEN 1 AND 8",
            name="ck_task_questions_questions",
        ),
        CheckConstraint(
            "jsonb_typeof(answers_json)='array' AND jsonb_array_length(answers_json)<=8 "
            "AND octet_length(answers_json::text)<=150000",
            name="ck_task_questions_answers",
        ),
        CheckConstraint(
            "(submitted_at IS NULL)=(submitted_request_id IS NULL)",
            name="ck_task_questions_submission",
        ),
        Index(
            "uq_task_user_questions_submitted_request",
            "workspace_id",
            "run_id",
            "submitted_request_id",
            unique=True,
            postgresql_where=text("submitted_request_id IS NOT NULL"),
        ),
    )


class ResearchTaskEvent(Base):
    __tablename__ = "research_task_events"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[UUID | None]
    event_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["research_tasks.workspace_id", "research_tasks.id"],
            name="fk_research_events_task",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_research_events_run",
        ),
        CheckConstraint("seq > 0 AND btrim(event_type) <> ''", name="ck_research_events_values"),
        CheckConstraint("jsonb_typeof(payload)='object'", name="ck_research_events_payload"),
    )


class ResearchOutboxEvent(Base):
    __tablename__ = "research_outbox_events"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    task_id: Mapped[UUID]
    run_id: Mapped[UUID]
    event_type: Mapped[str] = mapped_column(Text, server_default="research.run")
    payload: Mapped[dict] = mapped_column(JSONB)
    resume_no: Mapped[int] = mapped_column(Integer, server_default="0")
    delivery_no: Mapped[int] = mapped_column(Integer, server_default="0")
    resume_key: Mapped[str | None] = mapped_column(Text)
    resume_actor_id: Mapped[UUID | None]
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    claim_owner: Mapped[str | None] = mapped_column(Text)
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "run_id",
            "event_type",
            "resume_no",
            "delivery_no",
            name="uq_research_outbox_run",
        ),
        CheckConstraint("delivery_no >= 0", name="ck_research_outbox_delivery_no"),
        CheckConstraint(
            "(event_type = 'research.run.delivery' AND delivery_no > 0 AND resume_no = 0) OR "
            "(event_type <> 'research.run.delivery' AND delivery_no = 0)",
            name="ck_research_outbox_delivery_event",
        ),
        UniqueConstraint(
            "workspace_id", "resume_actor_id", "resume_key", name="uq_research_outbox_resume_key"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "resume_actor_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name="fk_research_outbox_resume_actor",
        ),
        CheckConstraint(
            "(event_type <> 'research.run.resume' AND resume_no=0 AND resume_key IS NULL AND resume_actor_id IS NULL) OR "
            "(event_type='research.run.resume' AND resume_no>0 AND resume_key IS NOT NULL AND "
            "btrim(resume_key)<>'' AND char_length(resume_key)<=128 AND resume_actor_id IS NOT NULL)",
            name="ck_research_outbox_resume",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_research_outbox_run",
        ),
        CheckConstraint("attempts >= 0 AND btrim(event_type) <> ''", name="ck_research_outbox"),
        CheckConstraint(
            "(claim_owner IS NULL AND claim_until IS NULL) OR "
            "(claim_owner IS NOT NULL AND claim_until IS NOT NULL)",
            name="ck_research_outbox_claim",
        ),
        CheckConstraint("jsonb_typeof(payload)='object'", name="ck_research_outbox_payload"),
        Index("ix_research_outbox_pending", "published_at", "next_attempt_at"),
    )


class DispatcherWorkCursor(Base):
    __tablename__ = "dispatcher_work_cursor"
    singleton: Mapped[bool] = mapped_column(primary_key=True, server_default=text("true"))
    workspace_id: Mapped[UUID | None]
    actor_id: Mapped[UUID | None]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint(
            "singleton",
            name="dispatcher_work_cursor_singleton_check",
        ),
        CheckConstraint(
            "(workspace_id IS NULL)=(actor_id IS NULL)",
            name="dispatcher_work_cursor_check",
        ),
    )


class ResearchReport(Base):
    __tablename__ = "research_reports"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    task_id: Mapped[UUID]
    run_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer)
    schema_version: Mapped[str] = mapped_column(Text)
    body_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("workspace_id", "task_id", "revision", name="uq_research_report_revision"),
        UniqueConstraint("workspace_id", "run_id", name="uq_research_report_run"),
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_research_reports_run",
        ),
        CheckConstraint(
            "revision > 0 AND btrim(schema_version) <> ''", name="ck_research_reports_revision"
        ),
        CheckConstraint("jsonb_typeof(body_json)='object'", name="ck_research_reports_body"),
    )


class ResearchClaim(Base):
    __tablename__ = "research_claims"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    report_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    claim_type: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(16))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "report_id"],
            ["research_reports.workspace_id", "research_reports.id"],
            name="fk_research_claims_report",
        ),
        CheckConstraint(
            "claim_type IN ('fact','inference','unknown')", name="ck_research_claim_type"
        ),
        CheckConstraint(
            "review_status IN ('verified','unverified','unknown')", name="ck_research_claim_review"
        ),
        CheckConstraint("btrim(text) <> ''", name="ck_research_claim_text"),
    )


class ResearchCitation(Base):
    __tablename__ = "research_citations"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    report_id: Mapped[UUID] = mapped_column(primary_key=True)
    claim_id: Mapped[UUID] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_version_id: Mapped[UUID] = mapped_column(primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(primary_key=True)
    quote: Mapped[str] = mapped_column(Text)
    locator_json: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "report_id", "claim_id"],
            ["research_claims.workspace_id", "research_claims.report_id", "research_claims.id"],
            name="fk_research_citations_claim",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_research_citations_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "chunk_id"],
            ["chunks.workspace_id", "chunks.source_version_id", "chunks.id"],
            name="fk_research_citations_chunk",
        ),
        CheckConstraint("ordinal >= 0 AND btrim(quote) <> ''", name="ck_research_citations_quote"),
        CheckConstraint(
            "jsonb_typeof(locator_json)='object'", name="ck_research_citations_locator"
        ),
    )


# Schema-compatible tables for langgraph-checkpoint-postgres==3.2.0. Alembic owns
# their lifecycle; the restricted runtime role never calls PostgresSaver.setup().
class CheckpointMigration(Base):
    __tablename__ = "checkpoint_migrations"
    v: Mapped[int] = mapped_column(Integer, primary_key=True)


class Checkpoint(Base):
    __tablename__ = "checkpoints"
    workspace_id: Mapped[UUID] = mapped_column(server_default=func.cr_workspace_id())
    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(Text, primary_key=True, server_default="")
    checkpoint_id: Mapped[str] = mapped_column(Text, primary_key=True)
    parent_checkpoint_id: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str | None] = mapped_column(Text)
    checkpoint: Mapped[dict] = mapped_column(JSONB)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONB, server_default="{}")
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name="fk_checkpoints_workspace"),
        Index("checkpoints_thread_id_idx", "thread_id"),
    )


class CheckpointBlob(Base):
    __tablename__ = "checkpoint_blobs"
    workspace_id: Mapped[UUID] = mapped_column(server_default=func.cr_workspace_id())
    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(Text, primary_key=True, server_default="")
    channel: Mapped[str] = mapped_column(Text, primary_key=True)
    version: Mapped[str] = mapped_column(Text, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    blob: Mapped[bytes | None] = mapped_column()
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name="fk_checkpoint_blobs_workspace"
        ),
        Index("checkpoint_blobs_thread_id_idx", "thread_id"),
    )


class CheckpointWrite(Base):
    __tablename__ = "checkpoint_writes"
    workspace_id: Mapped[UUID] = mapped_column(server_default=func.cr_workspace_id())
    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(Text, primary_key=True, server_default="")
    checkpoint_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(Text)
    type: Mapped[str | None] = mapped_column(Text)
    blob: Mapped[bytes] = mapped_column()
    task_path: Mapped[str] = mapped_column(Text, server_default="")
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name="fk_checkpoint_writes_workspace"
        ),
        Index("checkpoint_writes_thread_id_idx", "thread_id"),
    )


# Diagnostic table is deliberately global and contains synthetic infrastructure outcomes only.
# It is in metadata so Alembic drift checks cover the complete formal schema.
class InfrastructureCheck(Base):
    __tablename__ = "infrastructure_checks"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint("status IN ('retry','failed','succeeded')", name="ck_check_status"),
        CheckConstraint("attempts > 0", name="ck_check_attempts"),
    )
