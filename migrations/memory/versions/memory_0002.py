"""Honor the independent core personal-data lock without modifying public DDL."""

from alembic import op

revision = "memory_0002"
down_revision = "memory_0001"
branch_labels = None
depends_on = None


def upgrade():
    # Core 0037 installs the identical trigger when Memory predates its upgrade.
    op.execute("""
        CREATE OR REPLACE TRIGGER personal_data_write_fence
            BEFORE INSERT OR UPDATE OR DELETE ON cr_memory.facts
            FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard();
    """)


def downgrade():
    raise RuntimeError("Removing personal data write fencing requires a reviewed recovery plan")
