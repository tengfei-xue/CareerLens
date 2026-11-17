"""Short, explicit tenant transactions shared by API and worker.

Caller supplies an authenticated actor (never a model-generated identity). This does
not authenticate HTTP requests. A future identity layer must verify the OIDC subject.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class WorkspaceContext:
    workspace_id: UUID
    actor_id: UUID

    def __post_init__(self):
        if not isinstance(self.workspace_id, UUID) or not isinstance(self.actor_id, UUID):
            raise ValueError("Workspace and actor must be validated UUIDs")


def require_application_role(connection) -> None:
    valid = connection.execute(
        text("""
        SELECT current_user='cr_app' AND NOT rolsuper AND NOT rolbypassrls
            AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
            AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datname=current_database() AND datdba=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='public' AND nspowner=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid AND relnamespace=
                (SELECT oid FROM pg_namespace WHERE nspname='public'))
        FROM pg_roles r WHERE rolname=current_user
    """)
    ).scalar_one()
    if not valid:
        raise RuntimeError("Application access requires the restricted cr_app database login")


@contextmanager
def workspace_session(
    engine: Engine, identity: WorkspaceContext, *, read_only: bool = False
) -> Iterator[Session]:
    """SET LOCAL via bound set_config(..., true); automatic commit/rollback and close.

    The outer connection owns the transaction. Session.commit() cannot persist or
    detach tenant context. Exiting (including errors) returns a rolled back/committed
    connection to the pool with both local settings cleared. Do not retain the session
    or ORM objects beyond this boundary; no network calls inside the transaction.
    """
    if not isinstance(identity, WorkspaceContext):
        raise ValueError("An explicit validated WorkspaceContext is required")
    with engine.begin() as connection:
        if read_only:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        require_application_role(connection)
        connection.execute(
            text(
                "SELECT set_config('cr.workspace_id', :workspace, true), "
                "set_config('cr.actor_id', :actor, true)"
            ),
            {"workspace": str(identity.workspace_id), "actor": str(identity.actor_id)},
        )
        if not connection.execute(
            text("SELECT EXISTS (SELECT 1 FROM workspaces WHERE id=:id)"),
            {"id": identity.workspace_id},
        ).scalar_one():
            raise PermissionError("No active membership in workspace")
        if not read_only:
            # Hold through the outer commit, before reading any owner content.
            # A later erasure must wait for this transaction and its writes.
            connection.execute(text("SELECT public.cr_personal_data_write_lock()"))
        with Session(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
            session.flush()
            session.commit()
