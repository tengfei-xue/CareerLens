"""Short, explicit tenant transactions shared by API and worker.

Caller supplies an authenticated actor (never a model-generated identity). This does
not authenticate HTTP requests. The API layer resolves the authenticated actor from
a verified local login session before calling into these transactions.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session


class _PersonalDataOperation:
    def __init__(self):
        self.started_at: datetime | None = None
        self.lock = Lock()


_personal_data_operation: ContextVar[_PersonalDataOperation | None] = ContextVar(
    "personal_data_operation", default=None
)


@contextmanager
def personal_data_operation():
    """Carry the first DB timestamp across transactions and threadpool hops.

    Only a logical request/run owns this scope, never the process or an actor.
    The mutable holder is intentional: ContextVars are copied into worker threads.
    No transaction or row lock is retained across network calls.
    """
    if _personal_data_operation.get() is not None:
        yield
        return
    token = _personal_data_operation.set(_PersonalDataOperation())
    try:
        yield
    finally:
        _personal_data_operation.reset(token)


def personal_data_started_at() -> datetime | None:
    operation = _personal_data_operation.get()
    return operation.started_at if operation is not None else None


@dataclass(frozen=True)
class WorkspaceContext:
    workspace_id: UUID
    actor_id: UUID

    def __post_init__(self):
        if not isinstance(self.workspace_id, UUID) or not isinstance(self.actor_id, UUID):
            raise ValueError("Workspace and actor must be validated UUIDs")


def require_application_role(connection) -> None:
    """Assert the connection uses the restricted application login.

    Every table enables FORCE ROW LEVEL SECURITY with policies granted to
    ``cr_app``. A superuser (for example ``postgres``) bypasses row level
    security entirely, so connecting as one would silently disable tenant
    isolation. This guard fails fast instead of serving cross-tenant rows.
    """
    valid = connection.execute(
        text("""
        SELECT current_user='cr_app' AND NOT rolsuper AND NOT rolbypassrls
            AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
            AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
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
    engine: Engine,
    identity: WorkspaceContext,
    *,
    read_only: bool = False,
    operation_started_at: datetime | None = None,
) -> Iterator[Session]:
    """SET LOCAL via bound set_config(..., true); automatic commit/rollback and close.

    The outer connection owns the transaction. Session.commit() cannot persist or
    detach tenant context. Exiting (including errors) returns a rolled back/committed
    connection to the pool with both local settings cleared. Do not retain the session
    or ORM objects beyond this boundary; no network calls inside the transaction.
    """
    if not isinstance(identity, WorkspaceContext):
        raise ValueError("An explicit validated WorkspaceContext is required")
    if operation_started_at is not None and (
        not isinstance(operation_started_at, datetime)
        or operation_started_at.tzinfo is None
        or operation_started_at.utcoffset() is None
    ):
        raise ValueError("Operation timestamp must be a timezone-aware database timestamp")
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
        operation = _personal_data_operation.get()
        if operation is not None:
            # A read-only first transaction must establish the fence too. Keep
            # concurrent threadpool entrants on the same first DB timestamp.
            with operation.lock:
                if operation.started_at is None:
                    operation.started_at = connection.scalar(text("SELECT transaction_timestamp()"))
                operation_started_at = min(
                    value
                    for value in (operation_started_at, operation.started_at)
                    if value is not None
                )
        connection.execute(
            text("SELECT set_config('cr.personal_data_started_at',:started,true)"),
            {"started": operation_started_at.isoformat() if operation_started_at else ""},
        )
        if not read_only:
            # Hold through the outer commit, before reading any owner content.
            # A later erasure must wait for this transaction and its writes.
            connection.execute(text("SELECT public.cr_personal_data_write_lock()"))
        with Session(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            session.info["personal_data_operation_started_at"] = operation_started_at
            yield session
            session.flush()
            session.commit()


def capture_personal_data_operation(engine: Engine, identity: WorkspaceContext) -> None:
    """Start a request fence before a network call that precedes all DB work."""
    if _personal_data_operation.get() is None:
        raise RuntimeError("A logical personal data operation scope is required")
    with workspace_session(engine, identity, read_only=True):
        pass
