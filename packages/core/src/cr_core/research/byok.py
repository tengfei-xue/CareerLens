"""Bind a reviewed plan to its provider without recording the credential."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from cr_core.research.ledger_json import canonical_sha256
from cr_core.tenancy import WorkspaceContext


def route_digest(route: dict) -> str:
    # Allowlist the non-secret fields. Runtime targets also carry an API key.
    return canonical_sha256(
        {key: route[key] for key in ("provider", "base_url", "model", "revision")}
    )


def byok_route_matches(
    session: Session, identity: WorkspaceContext, task_id: UUID, digest: str, route: dict | None
) -> bool:
    if route is None:
        return False
    # Manual retries create another run under the same task and plan digest.
    expected = session.scalar(
        text("""
            SELECT payload->>'route_digest' FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task AND event_type='byok_route_bound'
              AND payload->>'plan_digest'=:digest ORDER BY seq LIMIT 1
        """),
        {"workspace": identity.workspace_id, "task": task_id, "digest": digest},
    )
    return expected == route_digest(route)
