"""Durable authorization decisions, without personal content or client identity claims."""

import base64
import binascii
import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.operations import _role
from cr_core.tenancy import WorkspaceContext, workspace_session

ACTIONS = {"operations_view", "audit_view"}
DECISIONS = {"allowed", "denied"}


def record_access_decision(engine: Engine, identity: WorkspaceContext, action: str) -> bool:
    """Commit the decision before returning, including active members' denials.

    No event is possible for an inactive/unknown identity, rejected HTTP origin,
    or failed database transaction. An allowed event records authorization only,
    not successful completion of the subsequent read. Reads still recheck role.
    """
    if action not in ACTIONS:
        raise ValueError("invalid_audit_action")
    with workspace_session(engine, identity) as session:
        role = _role(session, identity)
        allowed = role in {"owner", "admin"}
        session.execute(
            text("""
            INSERT INTO admin_access_events(workspace_id,actor_id,action,decision,role_at_access)
            VALUES (:w,:a,:action,:decision,:role)
            """),
            {
                "w": identity.workspace_id,
                "a": identity.actor_id,
                "action": action,
                "decision": "allowed" if allowed else "denied",
                "role": role,
            },
        )
    return allowed


def _position(cursor: str | None):
    if cursor is None:
        return None
    try:
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= 512:
            raise ValueError
        body = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if (
            not isinstance(body, dict)
            or set(body) != {"at", "id", "version"}
            or type(body["version"]) is not int
            or body["version"] != 1
            or not isinstance(body["at"], str)
            or not isinstance(body["id"], str)
        ):
            raise ValueError
        at = datetime.fromisoformat(body["at"])
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError
        return at, UUID(body["id"])
    except (ValueError, TypeError, KeyError, binascii.Error):
        raise ValueError("invalid_audit_cursor") from None


def list_access_events(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    limit: int = 25,
    cursor: str | None = None,
    decision: str | None = None,
    action: str | None = None,
) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid_audit_limit")
    if decision is not None and decision not in DECISIONS:
        raise ValueError("invalid_audit_decision")
    if action is not None and action not in ACTIONS:
        raise ValueError("invalid_audit_action")
    position = _position(cursor)
    params = {
        "w": identity.workspace_id,
        "a": identity.actor_id,
        "limit": limit + 1,
        "decision": decision,
        "action": action,
    }
    boundary = "AND (created_at,id)<(:at,:last_id)" if position else ""
    if position:
        params.update(at=position[0], last_id=position[1])
    with workspace_session(engine, identity, read_only=True) as session:
        if _role(session, identity) not in {"owner", "admin"}:
            raise PermissionError("Workspace administrator required")
        session.execute(text("SET LOCAL statement_timeout='2000ms'"))
        checked_at = session.scalar(text("SELECT transaction_timestamp()"))
        rows = (
            session.execute(
                text(f"""
            SELECT id,created_at,action,decision,role_at_access,actor_id=:a AS is_self
            FROM admin_access_events WHERE workspace_id=:w
              AND (CAST(:decision AS text) IS NULL OR decision=:decision)
              AND (CAST(:action AS text) IS NULL OR action=:action) {boundary}
            ORDER BY created_at DESC,id DESC LIMIT :limit
        """),
                params,
            )
            .mappings()
            .all()
        )
    items = [dict(row) for row in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {"at": last.created_at.isoformat(), "id": str(last.id), "version": 1}
            ).encode()
        ).decode()
    return {
        "schema_version": "cr-access-audit-v1",
        "scope": "current_workspace",
        "checked_at": checked_at,
        "items": items,
        "next_cursor": next_cursor,
    }
