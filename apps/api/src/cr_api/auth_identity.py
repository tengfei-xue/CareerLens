"""Bind an OIDC subject to a provisioned workspace under existing row security."""

from collections.abc import Sequence

from cr_core.models import User
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import Engine, select

from cr_api.oidc import OIDCSubject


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
