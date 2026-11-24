"""Retain the origin of newly accepted memory suggestions."""

from alembic import op

revision = "memory_0006"
down_revision = "memory_0005"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE cr_memory.facts DROP CONSTRAINT ck_memory_content,
        ADD CONSTRAINT ck_memory_content CHECK (
            (status='deleted' AND statement IS NULL AND excerpt IS NULL
                AND provenance_kind IS NULL AND evidence_status IS NULL
                AND confirmed_by IS NULL AND confirmed_at IS NULL
                AND expires_at IS NULL AND deleted_at IS NOT NULL) OR
            (status<>'deleted' AND statement IS NOT NULL
                AND char_length(statement) BETWEEN 1 AND 500
                AND statement=btrim(statement)
                AND (excerpt IS NULL OR (char_length(excerpt) BETWEEN 1 AND 1000
                    AND position(statement IN excerpt)>0))
                AND provenance_kind IS NOT NULL AND provenance_kind IN (
                    'user_entered','profile_target','profile_work',
                    'profile_project','profile_learning','task_answer')
                AND evidence_status IS NOT NULL
                AND evidence_status IN ('self_reported','insufficient')
                AND confirmed_by IS NOT NULL AND confirmed_by=owner_id
                AND confirmed_at IS NOT NULL AND deleted_at IS NULL))
    """)


def downgrade():
    raise RuntimeError("Memory provenance requires a reviewed recovery plan")
