"""Bind an OIDC subject to a provisioned workspace under existing row security."""

from collections.abc import Sequence

from cr_core.models import User
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import SQLAlchemyError

from cr_api.oidc import OIDCSubject


class IdentityProvisioningUnavailable(RuntimeError):
    """The restricted database identity-provisioning contract is unavailable."""


def provision_workspace_identity(engine: Engine, subject: OIDCSubject) -> WorkspaceContext | None:
    """Create or resolve a personal workspace through the restricted database function."""
    try:
        with engine.begin() as connection:
            row = connection.execute(
                text(
                    "SELECT outcome,workspace_id,actor_id "
                    "FROM public.cr_provision_oidc_identity(:issuer,:subject)"
                ),
                {"issuer": subject.issuer, "subject": subject.subject},
            ).one_or_none()
    except SQLAlchemyError as exc:
        if getattr(getattr(exc, "orig", None), "sqlstate", None) == "42501":
            return None
        raise IdentityProvisioningUnavailable("OIDC identity provisioning failed") from None
    if row is None or row.outcome not in {"created", "existing"}:
        return None
    return WorkspaceContext(row.workspace_id, row.actor_id)


def resolve_workspace_identity(
    engine: Engine, subject: OIDCSubject, candidates: Sequence[WorkspaceContext]
) -> WorkspaceContext | None:
    """Resolve a login only when exactly one provisioned membership matches."""
    match = None
    for identity in candidates:
        try:
            with workspace_session(engine, identity, read_only=True) as session:
                actor = session.scalar(
                    select(User.id).where(
                        User.id == identity.actor_id,
                        User.issuer == subject.issuer,
                        User.external_subject == subject.subject,
                    )
                )
        except PermissionError:
            continue
        if actor is not None:
            if match is not None:
                return None
            match = identity
    return match
