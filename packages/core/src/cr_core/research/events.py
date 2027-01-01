"""Append immutable audit events while the caller owns the task row lock."""

import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from cr_core.tenancy import WorkspaceContext


def append_task_event(
    session: Session,
    identity: WorkspaceContext,
    task_id: UUID,
    run_id: UUID | None,
    kind: str,
    payload: dict,
) -> None:
    session.execute(
        text("""INSERT INTO research_task_events(workspace_id,task_id,run_id,seq,event_type,payload)
            SELECT :w,:t,:r,coalesce(max(seq),0)+1,:kind,CAST(:payload AS jsonb)
            FROM research_task_events WHERE workspace_id=:w AND task_id=:t"""),
        {
            "w": identity.workspace_id,
            "t": task_id,
            "r": run_id,
            "kind": kind,
            "payload": json.dumps(payload),
        },
    )
