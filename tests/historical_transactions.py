"""Explicit transaction compatibility for pre-fence migration fixtures only."""

from contextlib import contextmanager

from sqlalchemy import event, text


@contextmanager
def historical_transactions(engine, revision):
    """Keep the old RLS/guards, omitting only the not-yet-installed fence call.

    Some historical fixtures use current service helpers to produce complete
    ledger states. The adapter is engine-local and removed before upgrading, so
    post-upgrade operations still exercise the real current transaction boundary.
    Never install a stub routine in the historical database or relax production.
    """
    if revision not in {
        "0013_model_operation_coordinator",
        "0014_model_coordinator_repair",
        "0016_model_plan_consent",
        "0018_model_consent_windows",
        "0022_checkpoint_model_owner",
    }:
        raise ValueError("Only the declared historical fixture revisions are supported")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == revision
        assert (
            connection.scalar(
                text("SELECT to_regprocedure('public.cr_personal_data_write_lock()')")
            )
            is None
        )

    def historical_fence(connection, cursor, statement, parameters, context, many):
        if statement == "SELECT public.cr_personal_data_write_lock()":
            # Validate on this transaction too; an accidental adapter retained
            # across upgrade must fail rather than bypass the installed fence.
            cursor.execute("SELECT version_num FROM alembic_version")
            assert cursor.fetchone()[0] == revision
            return "SELECT NULL", parameters
        return statement, parameters

    event.listen(engine, "before_cursor_execute", historical_fence, retval=True)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", historical_fence)
