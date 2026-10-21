"""Add short-lived dispatcher claims for durable research outbox delivery."""

from alembic import op

revision = "0008_research_outbox_lease"
down_revision = "0007_research_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE research_outbox_events
        ADD COLUMN claim_owner text,
        ADD COLUMN claim_until timestamptz;
    ALTER TABLE research_outbox_events ADD CONSTRAINT ck_research_outbox_claim CHECK (
        (claim_owner IS NULL AND claim_until IS NULL) OR
        (claim_owner IS NOT NULL AND claim_until IS NOT NULL));
    """)


def downgrade():
    raise RuntimeError("Removing outbox lease safety requires an explicit recovery plan")
