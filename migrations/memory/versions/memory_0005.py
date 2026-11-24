"""Allow dismissal decisions to reference submitted task answers."""

from alembic import op

revision = "memory_0005"
down_revision = "memory_0004"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE cr_memory.suggestion_dismissals
            ALTER COLUMN profile_revision DROP NOT NULL,
            ADD COLUMN task_run_id uuid,
            ADD COLUMN task_batch_no integer,
            ADD CONSTRAINT ck_memory_dismissal_source CHECK (
                (profile_revision IS NOT NULL AND task_run_id IS NULL AND task_batch_no IS NULL)
                OR (profile_revision IS NULL AND task_run_id IS NOT NULL AND task_batch_no IS NOT NULL)
            ),
            ADD CONSTRAINT fk_memory_dismissal_answer FOREIGN KEY
                (workspace_id, task_run_id, task_batch_no)
                REFERENCES public.task_user_questions(workspace_id, run_id, batch_no)
                ON DELETE CASCADE;
        CREATE INDEX ix_memory_dismissal_answer
            ON cr_memory.suggestion_dismissals(workspace_id, task_run_id, task_batch_no)
            WHERE task_run_id IS NOT NULL;
        ALTER POLICY memory_dismissal_owner ON cr_memory.suggestion_dismissals
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
                AND (task_run_id IS NULL OR EXISTS (
                    SELECT 1 FROM public.task_user_questions q
                    WHERE q.workspace_id=suggestion_dismissals.workspace_id
                        AND q.owner_id=suggestion_dismissals.owner_id
                        AND q.run_id=task_run_id AND q.batch_no=task_batch_no
                        AND q.submitted_at IS NOT NULL)));
    """)


def downgrade():
    raise RuntimeError("Removing Memory review history requires a reviewed recovery plan")
