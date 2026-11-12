"""Tenant-scoped persistence for the runnable single-job diagnostic slice."""

from __future__ import annotations

import json
from collections.abc import Iterable
from uuid import UUID, uuid4

from sqlalchemy import text

from cr_core.diagnostic import (
    DiagnosticInput,
    DiagnosticReport,
    InputSnapshot,
    RequirementReview,
    freeze_input,
    review_digest,
)
from cr_core.diagnostic_execution import (
    ExtractedReview,
    confirm_review,
    execute_diagnostic,
    extract_requirements,
    review_requirements,
)
from cr_core.tenancy import WorkspaceContext, workspace_session


class DiagnosticPersistenceError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _snapshot_from_row(row) -> InputSnapshot:
    try:
        return InputSnapshot.model_validate(row["body_json"])
    except ValueError as exc:
        raise DiagnosticPersistenceError("stored_snapshot_invalid") from exc


def _review_from_row(row) -> RequirementReview:
    try:
        return RequirementReview.model_validate(row["body_json"])
    except ValueError as exc:
        raise DiagnosticPersistenceError("stored_review_invalid") from exc


def _session_row(session, session_id: UUID, *, lock: bool = False):
    statement = text(
        """
        SELECT id,job_id,current_snapshot_digest,current_review_revision,review_state,current_result_id
        FROM cr_diagnostic.sessions WHERE id=:id
        """
    )
    if lock:
        statement = statement.execution_options(synchronize_session=False)
        # The explicit lock is kept in SQL because this is the lifecycle authority.
        statement = text(str(statement) + " FOR UPDATE")
    row = session.execute(statement, {"id": session_id}).mappings().one_or_none()
    if row is None:
        raise DiagnosticPersistenceError("diagnostic_session_not_found")
    return row


def _latest_review(session, session_id: UUID, *, lock: bool = False):
    suffix = " FOR UPDATE" if lock else ""
    row = (
        session.execute(
            text(
                """
            SELECT id,session_id,snapshot_digest,revision,state,review_digest,confirmed_digest,body_json
            FROM cr_diagnostic.reviews WHERE session_id=:session_id
            ORDER BY revision DESC LIMIT 1
            """
                + suffix
            ),
            {"session_id": session_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise DiagnosticPersistenceError("diagnostic_review_not_found")
    return row


def _snapshot(session, digest: str) -> InputSnapshot:
    row = (
        session.execute(
            text(
                "SELECT body_json FROM cr_diagnostic.input_snapshots WHERE snapshot_digest=:digest"
            ),
            {"digest": digest},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise DiagnosticPersistenceError("diagnostic_snapshot_not_found")
    return _snapshot_from_row(row)


def _event(session, session_id: UUID, owner_id: UUID, event_type: str, payload: dict) -> None:
    session.execute(
        text(
            """
            INSERT INTO cr_diagnostic.events(workspace_id,id,session_id,owner_id,event_type,payload)
            VALUES (current_setting('cr.workspace_id')::uuid,:id,:session_id,:owner_id,:event_type,CAST(:payload AS jsonb))
            """
        ),
        {
            "id": uuid4(),
            "session_id": session_id,
            "owner_id": owner_id,
            "event_type": event_type,
            "payload": _json(payload),
        },
    )


def _insert_review(
    session, identity: WorkspaceContext, session_id: UUID, review: RequirementReview
) -> None:
    session.execute(
        text(
            """
            INSERT INTO cr_diagnostic.reviews(
                workspace_id,id,session_id,owner_id,snapshot_digest,revision,state,review_digest,
                confirmed_digest,body_json
            ) VALUES (
                current_setting('cr.workspace_id')::uuid,:id,:session_id,:owner_id,:snapshot_digest,
                :revision,:state,:review_digest,:confirmed_digest,CAST(:body_json AS jsonb)
            )
            """
        ),
        {
            "id": uuid4(),
            "session_id": session_id,
            "owner_id": identity.actor_id,
            "snapshot_digest": review.snapshot_digest,
            "revision": review.revision,
            "state": "draft",
            "review_digest": review_digest(review),
            "confirmed_digest": None,
            "body_json": _json(review.model_dump(mode="json")),
        },
    )


def submit_input(engine, identity: WorkspaceContext, request: DiagnosticInput) -> dict:
    """Freeze raw input, extract requirements, and create a draft session."""
    snapshot = freeze_input(request)
    extracted = extract_requirements(snapshot)
    with workspace_session(engine, identity) as session:
        existing = (
            session.execute(
                text("SELECT * FROM cr_diagnostic.sessions WHERE job_id=:job_id FOR UPDATE"),
                {"job_id": request.job.job_id},
            )
            .mappings()
            .one_or_none()
        )
        session.execute(
            text(
                """
                INSERT INTO cr_diagnostic.input_snapshots(workspace_id,owner_id,snapshot_digest,job_id,body_json)
                VALUES (current_setting('cr.workspace_id')::uuid,:owner_id,:digest,:job_id,CAST(:body AS jsonb))
                ON CONFLICT (workspace_id,owner_id,snapshot_digest) DO NOTHING
                """
            ),
            {
                "owner_id": identity.actor_id,
                "digest": snapshot.snapshot_digest,
                "job_id": request.job.job_id,
                "body": _json(snapshot.model_dump(mode="json")),
            },
        )
        if existing is None:
            session_id = uuid4()
            revision = 1
            session.execute(
                text(
                    """
                    INSERT INTO cr_diagnostic.sessions(
                        workspace_id,id,owner_id,job_id,current_snapshot_digest,current_review_revision,review_state
                    ) VALUES (current_setting('cr.workspace_id')::uuid,:id,:owner_id,:job_id,:digest,:revision,'draft')
                    """
                ),
                {
                    "id": session_id,
                    "owner_id": identity.actor_id,
                    "job_id": request.job.job_id,
                    "digest": snapshot.snapshot_digest,
                    "revision": revision,
                },
            )
            _insert_review(session, identity, session_id, extracted)
            _event(session, session_id, identity.actor_id, "draft", {"revision": revision})
            return {
                "session_id": session_id,
                "snapshot_digest": snapshot.snapshot_digest,
                "revision": revision,
            }

        if existing["current_snapshot_digest"] == snapshot.snapshot_digest:
            return {
                "session_id": existing["id"],
                "snapshot_digest": snapshot.snapshot_digest,
                "revision": existing["current_review_revision"],
            }
        next_revision = int(
            session.execute(
                text(
                    "SELECT COALESCE(MAX(revision),0)+1 FROM cr_diagnostic.reviews WHERE session_id=:id"
                ),
                {"id": existing["id"]},
            ).scalar_one()
        )
        session.execute(
            text(
                """
                UPDATE cr_diagnostic.sessions
                SET current_snapshot_digest=:digest,current_review_revision=:revision,
                    review_state='draft',current_result_id=NULL,updated_at=now()
                WHERE id=:id
                """
            ),
            {"digest": snapshot.snapshot_digest, "revision": next_revision, "id": existing["id"]},
        )
        reviewed = extracted.model_copy(update={"revision": next_revision})
        _insert_review(session, identity, existing["id"], reviewed)
        _event(
            session,
            existing["id"],
            identity.actor_id,
            "input_replaced",
            {"revision": next_revision},
        )
        return {
            "session_id": existing["id"],
            "snapshot_digest": snapshot.snapshot_digest,
            "revision": next_revision,
        }


def mark_reviewed(
    engine, identity: WorkspaceContext, session_id: UUID, *, exclude_ids: Iterable[str] = ()
) -> dict:
    with workspace_session(engine, identity) as session:
        current = _session_row(session, session_id, lock=True)
        if current["review_state"] != "draft":
            raise DiagnosticPersistenceError("review_draft_required")
        row = _latest_review(session, session_id, lock=True)
        snapshot = _snapshot(session, row["snapshot_digest"])
        review = _review_from_row(row)
        reviewed = review_requirements(
            ExtractedReview(snapshot=snapshot, review=review), exclude_ids=exclude_ids
        )
        reviewed = reviewed.model_copy(update={"revision": row["revision"]})
        session.execute(
            text(
                """
                UPDATE cr_diagnostic.reviews
                SET state='reviewed',review_digest=:digest,body_json=CAST(:body AS jsonb),updated_at=now()
                WHERE id=:id
                """
            ),
            {
                "id": row["id"],
                "digest": review_digest(reviewed),
                "body": _json(reviewed.model_dump(mode="json")),
            },
        )
        session.execute(
            text(
                "UPDATE cr_diagnostic.sessions SET review_state='reviewed',updated_at=now() WHERE id=:id"
            ),
            {"id": session_id},
        )
        _event(session, session_id, identity.actor_id, "reviewed", {"revision": row["revision"]})
        return {"session_id": session_id, "revision": row["revision"], "state": "reviewed"}


def confirm_persisted_review(engine, identity: WorkspaceContext, session_id: UUID) -> dict:
    with workspace_session(engine, identity) as session:
        current = _session_row(session, session_id, lock=True)
        if current["review_state"] != "reviewed":
            raise DiagnosticPersistenceError("reviewed_state_required")
        row = _latest_review(session, session_id, lock=True)
        review = _review_from_row(row)
        confirmed = confirm_review(review)
        session.execute(
            text(
                """
                UPDATE cr_diagnostic.reviews
                SET state='confirmed',confirmed_digest=:confirmed_digest,
                    body_json=CAST(:body AS jsonb),updated_at=now()
                WHERE id=:id
                """
            ),
            {
                "id": row["id"],
                "confirmed_digest": confirmed.confirmed_digest,
                "body": _json(confirmed.model_dump(mode="json")),
            },
        )
        session.execute(
            text(
                "UPDATE cr_diagnostic.sessions SET review_state='confirmed',updated_at=now() WHERE id=:id"
            ),
            {"id": session_id},
        )
        _event(session, session_id, identity.actor_id, "confirmed", {"revision": row["revision"]})
        return {"session_id": session_id, "revision": row["revision"], "state": "confirmed"}


def execute_persisted_diagnostic(
    engine, identity: WorkspaceContext, session_id: UUID
) -> DiagnosticReport:
    with workspace_session(engine, identity) as session:
        current = _session_row(session, session_id, lock=True)
        if current["review_state"] not in {"confirmed", "executed"}:
            raise DiagnosticPersistenceError("confirmed_state_required")
        row = _latest_review(session, session_id, lock=True)
        snapshot = _snapshot(session, row["snapshot_digest"])
        review = _review_from_row(row)
        if row["state"] != "confirmed" or review.confirmed_digest != review_digest(review):
            raise DiagnosticPersistenceError("stale_or_invalid_confirmation")
        report = execute_diagnostic(snapshot, review)
        result_id = current["current_result_id"] or uuid4()
        if current["current_result_id"] is None:
            session.execute(
                text(
                    """
                    INSERT INTO cr_diagnostic.results(
                        workspace_id,id,session_id,owner_id,snapshot_digest,review_revision,body_json
                    ) VALUES (current_setting('cr.workspace_id')::uuid,:id,:session_id,:owner_id,:snapshot_digest,:revision,CAST(:body AS jsonb))
                    """
                ),
                {
                    "id": result_id,
                    "session_id": session_id,
                    "owner_id": identity.actor_id,
                    "snapshot_digest": snapshot.snapshot_digest,
                    "revision": row["revision"],
                    "body": _json(report.model_dump(mode="json")),
                },
            )
            session.execute(
                text(
                    "UPDATE cr_diagnostic.sessions SET review_state='executed',current_result_id=:result_id,updated_at=now() WHERE id=:id"
                ),
                {"result_id": result_id, "id": session_id},
            )
            _event(
                session,
                session_id,
                identity.actor_id,
                "executed",
                {"revision": row["revision"], "result_id": str(result_id)},
            )
        return report


def read_result(engine, identity: WorkspaceContext, session_id: UUID) -> DiagnosticReport:
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """
                SELECT body_json FROM cr_diagnostic.results
                WHERE session_id=:session_id ORDER BY created_at DESC LIMIT 1
                """
                ),
                {"session_id": session_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise DiagnosticPersistenceError("diagnostic_result_not_found")
        try:
            return DiagnosticReport.model_validate(row["body_json"])
        except ValueError as exc:
            raise DiagnosticPersistenceError("stored_result_invalid") from exc
