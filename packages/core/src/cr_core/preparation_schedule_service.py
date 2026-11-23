"""Owner-scoped long-term plans; previews never write and old previews cannot apply."""

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, TypeAdapter, model_validator
from sqlalchemy import Engine, func, select, text

from cr_core.models import PreparationSchedule
from cr_core.preparation_schedule import (
    Availability,
    ScheduleContract,
    ScheduleItem,
    local_day,
    preview_schedule,
)
from cr_core.research.preparation_report import PreparationReport
from cr_core.research.report import ReportError, load_task_report
from cr_core.tenancy import WorkspaceContext, workspace_session


class ScheduleError(ValueError):
    pass


class StoredItem(ScheduleItem):
    instructions: str = Field(default="", max_length=16000)
    completion_note: str = Field(default="", max_length=1000)
    completed_at: datetime | None = None
    source_task_id: UUID | None = None
    source_report_id: UUID | None = None

    @model_validator(mode="after")
    def consistent_source_and_completion(self):
        if (self.status == "completed") != (self.completed_at is not None):
            raise ValueError("completion requires an explicit user timestamp")
        if self.completed_at is not None and self.completed_at.tzinfo is None:
            raise ValueError("completion timestamp must be timezone aware")
        if self.origin == "report" and (not self.source_task_id or not self.source_report_id):
            raise ValueError("report suggestions require a saved report binding")
        if self.origin == "manual" and (self.source_task_id or self.source_report_id):
            raise ValueError("manual actions cannot claim a report origin")
        return self


class Versioned(ScheduleContract):
    expected_revision: int = Field(ge=0, lt=1000000000)


class AddManual(Versioned):
    id: UUID
    title: str = Field(min_length=1, max_length=240)
    estimated_minutes: int = Field(ge=15, le=480)
    priority: int = Field(ge=1, le=3)
    scheduled_date: date | None = None


class ImportReport(Versioned):
    task_id: UUID


class ChangeItem(Versioned):
    action: Literal["edit", "accept", "complete", "skip", "reopen", "remove"]
    title: str | None = Field(default=None, min_length=1, max_length=240)
    estimated_minutes: int | None = Field(default=None, ge=15, le=480)
    priority: int | None = Field(default=None, ge=1, le=3)
    scheduled_date: date | None = None
    completion_note: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_action_fields(self):
        edits = {"title", "estimated_minutes", "priority", "scheduled_date"}
        if self.action == "edit":
            if not self.model_fields_set & edits or self.completion_note:
                raise ValueError("edit requires editable fields only")
            if any(
                getattr(self, key) is None
                for key in self.model_fields_set & (edits - {"scheduled_date"})
            ):
                raise ValueError("editable fields cannot be null")
        elif self.model_fields_set & edits or (self.completion_note and self.action != "complete"):
            raise ValueError("unexpected fields for schedule action")
        return self


class PreviewRequest(Versioned):
    availability: Availability


class ApplyPreview(PreviewRequest):
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def _items(row: PreparationSchedule | None) -> list[StoredItem]:
    return TypeAdapter(list[StoredItem]).validate_json(json.dumps(row.items_json)) if row else []


def _availability(row: PreparationSchedule | None) -> Availability | None:
    return (
        Availability.model_validate_json(json.dumps(row.availability_json))
        if row and row.availability_json is not None
        else None
    )


def _view(row: PreparationSchedule | None, now: datetime) -> dict:
    available = _availability(row)
    items = _items(row)
    return {
        "revision": row.revision if row else 0,
        "availability": available.model_dump(mode="json") if available else None,
        "items": [item.model_dump(mode="json") for item in items if item.status != "removed"],
        "capacity": {
            "limit": 500,
            "used": len(items),
            "removed": sum(item.status == "removed" for item in items),
        },
        "today": local_day(now, available.timezone if available else "Asia/Shanghai").isoformat(),
        "timezone": available.timezone if available else "Asia/Shanghai",
        "updated_at": row.updated_at if row else None,
    }


def _locked(session, identity, expected_revision):
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"schedule:{identity.workspace_id}:{identity.actor_id}"},
    )
    row = session.scalar(
        select(PreparationSchedule)
        .where(
            PreparationSchedule.workspace_id == identity.workspace_id,
            PreparationSchedule.owner_id == identity.actor_id,
        )
        .with_for_update()
    )
    if (row.revision if row else 0) != expected_revision:
        raise ScheduleError("schedule_revision_conflict")
    return row


def _save(session, identity, row, items, availability):
    if len(items) > 500:
        raise ScheduleError("schedule_item_limit")
    if row is None:
        row = PreparationSchedule(
            workspace_id=identity.workspace_id, owner_id=identity.actor_id, revision=1
        )
        session.add(row)
    else:
        row.revision += 1
        row.updated_at = func.now()
    row.items_json = [item.model_dump(mode="json") for item in items]
    row.availability_json = availability.model_dump(mode="json") if availability else None
    session.flush()
    session.refresh(row)
    return row


def get_schedule(engine: Engine, identity: WorkspaceContext, *, now=None) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.get(PreparationSchedule, (identity.workspace_id, identity.actor_id))
        return _view(row, now or datetime.now(timezone.utc))


def add_manual_item(engine: Engine, identity: WorkspaceContext, payload: AddManual) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        items = _items(row)
        if any(item.id == payload.id for item in items):
            raise ScheduleError("schedule_item_exists")
        new_item = StoredItem(
            **payload.model_dump(exclude={"expected_revision"}),
            origin="manual",
            status="accepted",
            user_override=True,
        )
        if not new_item.title.strip():
            raise ScheduleError("schedule_empty_title")
        row = _save(session, identity, row, [*items, new_item], _availability(row))
        return _view(row, datetime.now(timezone.utc))


def change_schedule_item(
    engine: Engine, identity: WorkspaceContext, item_id: UUID, payload: ChangeItem, *, now=None
) -> dict:
    now = now or datetime.now(timezone.utc)
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        items = _items(row)
        item = next((item for item in items if item.id == item_id), None)
        if item is None:
            raise ScheduleError("schedule_item_not_found")
        if item.status == "removed":
            raise ScheduleError("schedule_item_not_found")
        if payload.action == "remove":
            removed = StoredItem.model_validate(
                {
                    **item.model_dump(),
                    "status": "removed",
                    "completed_at": None,
                    "completion_note": "",
                }
            )
            # Retain identity so importing the same report cannot resurrect a removal.
            items = [removed if value.id == item_id else value for value in items]
        else:
            updates = {}
            if payload.action == "edit":
                updates = payload.model_dump(
                    include=payload.model_fields_set - {"action", "expected_revision"}
                )
                if set(updates) != {"priority"}:
                    updates["user_override"] = True
                if "title" in updates and not updates["title"].strip():
                    raise ScheduleError("schedule_empty_title")
            elif payload.action == "accept":
                if item.status != "suggested":
                    raise ScheduleError("schedule_invalid_transition")
                updates["status"] = "accepted"
            else:
                target = {"complete": "completed", "skip": "skipped", "reopen": "accepted"}[
                    payload.action
                ]
                if (payload.action == "reopen") != (item.status in {"completed", "skipped"}):
                    raise ScheduleError("schedule_invalid_transition")
                updates.update(
                    status=target,
                    completed_at=now if target == "completed" else None,
                    completion_note=payload.completion_note if target == "completed" else "",
                )
            updated = StoredItem.model_validate({**item.model_dump(), **updates})
            items = [updated if value.id == item_id else value for value in items]
        row = _save(session, identity, row, items, _availability(row))
        return _view(row, now)


def _preview(row, identity, availability, now):
    today = local_day(now, availability.timezone)
    items = _items(row)
    preview = preview_schedule(availability, items, today=today)
    result = {
        "revision": row.revision if row else 0,
        "today": today.isoformat(),
        "availability": availability.model_dump(mode="json"),
        **preview.model_dump(mode="json"),
    }
    # Preserve StoredItem metadata: Pydantic intentionally narrows nested subclass dumps.
    result["items"] = [item.model_dump(mode="json") for item in preview.items]
    binding = {**result, "workspace": str(identity.workspace_id), "owner": str(identity.actor_id)}
    result["preview_digest"] = hashlib.sha256(
        json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result


def preview_plan(engine: Engine, identity: WorkspaceContext, payload: PreviewRequest, *, now=None):
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.get(PreparationSchedule, (identity.workspace_id, identity.actor_id))
        if (row.revision if row else 0) != payload.expected_revision:
            raise ScheduleError("schedule_revision_conflict")
        return _preview(row, identity, payload.availability, now or datetime.now(timezone.utc))


def apply_plan_preview(
    engine: Engine, identity: WorkspaceContext, payload: ApplyPreview, *, now=None
):
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        # A contended owner lock can cross midnight; bind to the day at write time.
        now = now or datetime.now(timezone.utc)
        preview = _preview(row, identity, payload.availability, now)
        if preview["preview_digest"] != payload.preview_digest:
            raise ScheduleError("schedule_preview_expired")
        items = TypeAdapter(list[StoredItem]).validate_json(json.dumps(preview["items"]))
        row = _save(session, identity, row, items, payload.availability)
        return _view(row, now)


def import_report_actions(
    engine: Engine, identity: WorkspaceContext, payload: ImportReport
) -> dict:
    try:
        report = load_task_report(engine, identity, payload.task_id)
    except ReportError as exc:
        raise ScheduleError("schedule_report_not_found") from exc
    raw = report["body_json"].get("preparation")
    if raw is None:
        raise ScheduleError("schedule_report_unsupported")
    preparation = PreparationReport.model_validate_json(json.dumps(raw))
    report_id = UUID(str(report.get("report_id", report.get("id"))))
    labels = {
        "gap_report": "差距自查",
        "skill_recommendations": "学习实践",
        "interview_checklist": "面试练习",
    }
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        items = _items(row)
        existing = {item.id for item in items}
        prior_report_items = [item for item in items if item.source_task_id == payload.task_id]
        additions = []
        for section in preparation.sections:
            for focus in section.items:
                key = f"{section.kind}:{focus.requirement_line}"
                item_id = uuid5(payload.task_id, key)
                # The frozen task owns the recommendation across report revisions.
                # Recognize old report-based IDs too, including removal tombstones.
                if item_id in existing or any(
                    item.source_report_id is not None
                    and item.id == uuid5(item.source_report_id, key)
                    for item in prior_report_items
                ):
                    continue
                additions.append(
                    StoredItem(
                        id=item_id,
                        title=f"{labels[section.kind]} · {focus.requirement}"[:240],
                        instructions="\n".join(focus.actions),
                        estimated_minutes=30,
                        priority=2,
                        origin="report",
                        status="suggested",
                        source_task_id=payload.task_id,
                        source_report_id=report_id,
                    )
                )
        if not additions:
            return {**_view(row, datetime.now(timezone.utc)), "imported_count": 0}
        row = _save(session, identity, row, [*items, *additions], _availability(row))
        return {**_view(row, datetime.now(timezone.utc)), "imported_count": len(additions)}
