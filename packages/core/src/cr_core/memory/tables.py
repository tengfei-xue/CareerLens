"""Independent Memory metadata, excluded from the core migration chain."""

from sqlalchemy import Column, DateTime, Integer, MetaData, Table, Text
from sqlalchemy.dialects.postgresql import UUID

metadata = MetaData(schema="cr_memory")
facts = Table(
    "facts",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("workspace_id", UUID, nullable=False),
    Column("owner_id", UUID, nullable=False),
    Column("kind", Text, nullable=False),
    Column("statement", Text),
    Column("excerpt", Text),
    Column("provenance_kind", Text),
    Column("evidence_status", Text),
    Column("confirmed_by", UUID),
    Column("confirmed_at", DateTime(timezone=True)),
    Column("revision", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True)),
    Column("deleted_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
dismissals = Table(
    "suggestion_dismissals",
    metadata,
    Column("workspace_id", UUID, primary_key=True),
    Column("owner_id", UUID, primary_key=True),
    Column("suggestion_id", UUID, primary_key=True),
    Column("profile_revision", Integer),
    Column("task_run_id", UUID),
    Column("task_batch_no", Integer),
)
