"""Database contracts for local username and password accounts."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.tenancy import WorkspaceContext, workspace_session


@dataclass(frozen=True)
class LocalAuthRecord:
    user_id: UUID
    workspace_id: UUID
    password_hash: str
    auth_version: int
    status: str
    recovery_key_id: str = "legacy-redis-v1"

    @property
    def identity(self) -> WorkspaceContext:
        return WorkspaceContext(self.workspace_id, self.user_id)

    @property
    def active(self) -> bool:
        return self.status == "active"


def register_local_account(
    engine: Engine,
    username: str,
    password_hash: str,
    recovery_hash: str,
    recovery_key_id: str,
) -> tuple[str, WorkspaceContext | None]:
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "SELECT outcome,user_id,workspace_id "
                "FROM public.cr_local_auth_register_keyed("
                ":username,:password_hash,:recovery_hash,:recovery_key_id)"
            ),
            {
                "username": username,
                "password_hash": password_hash,
                "recovery_hash": recovery_hash,
                "recovery_key_id": recovery_key_id,
            },
        ).one_or_none()
    if row is None:
        raise RuntimeError("Local account registration returned no outcome")
    if row.outcome == "exists":
        return "exists", None
    if row.outcome != "created" or row.user_id is None or row.workspace_id is None:
        raise RuntimeError("Local account registration returned an invalid outcome")
    return "created", WorkspaceContext(row.workspace_id, row.user_id)


def read_local_auth(engine: Engine, username: str) -> LocalAuthRecord | None:
    with engine.begin() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT user_id,workspace_id,password_digest,auth_version,status,"
                    "recovery_key_id "
                    "FROM public.cr_local_auth_read_keyed(:username)"
                ),
                {"username": username},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return LocalAuthRecord(
        user_id=row["user_id"],
        workspace_id=row["workspace_id"],
        password_hash=row["password_digest"],
        auth_version=row["auth_version"],
        status=row["status"],
        recovery_key_id=row["recovery_key_id"],
    )


def reset_local_password(
    engine: Engine,
    username: str,
    recovery_hash: str,
    password_hash: str,
    new_recovery_hash: str,
    old_recovery_key_id: str,
    new_recovery_key_id: str,
) -> tuple[str, int | None]:
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "SELECT outcome,auth_version "
                "FROM public.cr_local_auth_reset_password_keyed("
                ":username,:recovery_hash,:password_hash,:new_recovery_hash,"
                ":old_recovery_key_id,:new_recovery_key_id)"
            ),
            {
                "username": username,
                "recovery_hash": recovery_hash,
                "password_hash": password_hash,
                "new_recovery_hash": new_recovery_hash,
                "old_recovery_key_id": old_recovery_key_id,
                "new_recovery_key_id": new_recovery_key_id,
            },
        ).one_or_none()
    if row is None:
        raise RuntimeError("Local password reset returned no outcome")
    return row.outcome, row.auth_version


def change_local_password(
    engine: Engine,
    username: str,
    identity: WorkspaceContext,
    expected_auth_version: int,
    new_password_hash: str,
) -> tuple[str, int | None]:
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "SELECT outcome,auth_version "
                "FROM public.cr_local_auth_change_password("
                ":username,:user_id,:expected_version,:password_hash)"
            ),
            {
                "username": username,
                "user_id": identity.actor_id,
                "expected_version": expected_auth_version,
                "password_hash": new_password_hash,
            },
        ).one_or_none()
    if row is None:
        raise RuntimeError("Local password change returned no outcome")
    return row.outcome, row.auth_version


def local_auth_version(engine: Engine, identity: WorkspaceContext) -> int | None:
    with workspace_session(engine, identity, read_only=True) as session:
        return session.scalar(
            text(
                "SELECT auth_version FROM local_auth_credentials "
                "WHERE workspace_id=:workspace AND user_id=:actor"
            ),
            {"workspace": identity.workspace_id, "actor": identity.actor_id},
        )


__all__ = [
    "LocalAuthRecord",
    "change_local_password",
    "local_auth_version",
    "read_local_auth",
    "register_local_account",
    "reset_local_password",
]
