"""Owner-scoped long-term plans; previews never write and old previews cannot apply."""

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import Field, TypeAdapter, model_validator
from sqlalchemy import Engine, func, select, text

from cr_core.models import PreparationSchedule, RoleVersion
from cr_core.preferences import schedule_preferences
from cr_core.preparation import (
    PreparationError,
    compare_profile_requirements,
    compare_role_to_profile,
    focus_requirement_sha256s,
    load_current_role_profile,
    requirement_sha256,
)
from cr_core.preparation_schedule import (
    Availability,
    ScheduleContract,
    local_day,
    preview_schedule,
)
from cr_core.preparation_schedule_items import (
    FocusReference,
    PracticeSuggestion,
    StoredItem,
    merge_practices,
)
from cr_core.research.preparation_report import (
    DeliverableKind,
    PreparationItem,
    PreparationReport,
    outline_actions,
)
from cr_core.research.report import ReportError, load_task_report
from cr_core.tenancy import WorkspaceContext, workspace_session


class ScheduleError(ValueError):
    pass


class RoleFocus(ScheduleContract):
    role_id: UUID
    role_revision: int = Field(ge=1, le=100000)
    role_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_revision: int = Field(ge=1, le=100000)
    profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Versioned(ScheduleContract):
    expected_revision: int = Field(ge=0, lt=1000000000)


class RemoveItems(Versioned):
    item_ids: list[Annotated[UUID, Field(strict=False)]] = Field(min_length=1, max_length=500)


class AddManual(Versioned):
    role_id: UUID | None = None
    id: UUID
    title: str = Field(min_length=1, max_length=240)
    estimated_minutes: int = Field(ge=15, le=480)
    priority: int = Field(ge=1, le=3)
    scheduled_date: date | None = None


class ImportReport(Versioned):
    task_id: UUID


class ImportReportItem(Versioned):
    task_id: UUID
    section_kind: DeliverableKind
    requirement_line: int = Field(ge=1)


class RequirementItem(Versioned):
    role_id: UUID
    requirement_line: int = Field(ge=1)
    kind: DeliverableKind = "gap_report"


class GapSelection(ScheduleContract):
    role_id: UUID
    requirement_line: int = Field(ge=1)
    requirement_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class AddGaps(Versioned):
    requirements: list[GapSelection] = Field(min_length=1, max_length=500)


class ChangeItem(Versioned):
    role_id: UUID | None = None
    target_status: Literal["pending", "completed", "skipped"] | None = None
    action: Literal["edit", "accept", "complete", "skip", "reopen", "remove", "restore"]
    title: str | None = Field(default=None, min_length=1, max_length=240)
    estimated_minutes: int | None = Field(default=None, ge=15, le=480)
    priority: int | None = Field(default=None, ge=1, le=3)
    scheduled_date: date | None = None
    completion_note: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_action_fields(self):
        edits = {
            "title",
            "estimated_minutes",
            "priority",
            "scheduled_date",
            "role_id",
            "target_status",
        }
        if self.action == "edit":
            if not self.model_fields_set & edits or self.completion_note:
                raise ValueError("edit requires editable fields only")
            if any(
                getattr(self, key) is None
                for key in self.model_fields_set & (edits - {"scheduled_date", "role_id"})
            ):
                raise ValueError("editable fields cannot be null")
        elif self.model_fields_set & edits or (self.completion_note and self.action != "complete"):
            raise ValueError("unexpected fields for schedule action")
        return self


class PreviewRequest(Versioned):
    availability: Availability
    role_focus: RoleFocus | None = Field(default=None, exclude_if=lambda value: value is None)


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


def _view(
    session, identity: WorkspaceContext, row: PreparationSchedule | None, now: datetime
) -> dict:
    defaults = schedule_preferences(session, identity)
    available = _availability(row)
    items = _items(row)
    return {
        "revision": row.revision if row else 0,
        "planning_defaults": defaults,
        "availability": available.model_dump(mode="json") if available else None,
        "items": [item.model_dump(mode="json") for item in items if item.status != "removed"],
        "capacity": {
            "limit": 500,
            "used": len(items),
            "removed": sum(item.status == "removed" for item in items),
        },
        "today": local_day(
            now, available.timezone if available else defaults["timezone"]
        ).isoformat(),
        "timezone": available.timezone if available else defaults["timezone"],
        "updated_at": row.updated_at if row else None,
    }


def _lock_schedule(session, identity):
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
    return row


def _locked(session, identity, expected_revision):
    row = _lock_schedule(session, identity)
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
        view = _view(session, identity, row, now or datetime.now(timezone.utc))
        # Resolve only the report versions referenced by this bounded schedule.
        task_ids = {
            UUID(item["source_task_id"]) for item in view["items"] if item["source_task_id"]
        }
        if task_ids:
            links = session.execute(
                text("""
                SELECT t.id, rv.role_id, rv.title, rv.company
                FROM research_tasks t JOIN research_runs r ON r.workspace_id=t.workspace_id
                  AND r.id=t.current_run_id AND r.task_id=t.id
                JOIN role_versions rv ON rv.workspace_id=t.workspace_id AND rv.owner_id=t.owner_id
                  AND rv.role_id::text=r.input_snapshot->'preparation'->>'role_id'
                  AND rv.revision::text=r.input_snapshot->'preparation'->>'role_revision'
                WHERE t.workspace_id=:workspace AND t.owner_id=:actor AND t.id=ANY(:ids)
            """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "ids": list(task_ids),
                },
            )
            view["report_roles"] = {
                str(link.id): {
                    "role_id": str(link.role_id),
                    "title": link.title,
                    "company": link.company,
                }
                for link in links
            }
        return view


def _validate_manual_role(session, identity: WorkspaceContext, role_id: UUID | None) -> None:
    if role_id is None:
        return
    archived = session.scalar(
        select(RoleVersion.archived)
        .where(
            RoleVersion.workspace_id == identity.workspace_id,
            RoleVersion.owner_id == identity.actor_id,
            RoleVersion.role_id == role_id,
        )
        .order_by(RoleVersion.revision.desc())
        .limit(1)
    )
    if archived is not False:
        raise ScheduleError("schedule_role_not_found")


def add_manual_item(engine: Engine, identity: WorkspaceContext, payload: AddManual) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        items = _items(row)
        if any(item.id == payload.id for item in items):
            raise ScheduleError("schedule_item_exists")
        _validate_manual_role(session, identity, payload.role_id)
        new_item = StoredItem(
            **payload.model_dump(exclude={"expected_revision", "role_id"}),
            manual_role_id=payload.role_id,
            origin="manual",
            status="accepted",
            user_override=True,
        )
        if not new_item.title.strip():
            raise ScheduleError("schedule_empty_title")
        row = _save(session, identity, row, [*items, new_item], _availability(row))
        return _view(session, identity, row, datetime.now(timezone.utc))


def active_manual_practice_ids(session, identity: WorkspaceContext, role_id: UUID) -> set[str]:
    """Resolve links without transferring the entire schedule and completion notes."""
    return set(
        session.scalars(
            text("""
        SELECT item->>'id'
        FROM preparation_schedules s CROSS JOIN LATERAL jsonb_array_elements(s.items_json) item
        WHERE s.workspace_id=:workspace AND s.owner_id=:actor
          AND item->>'manual_role_id'=:role AND item->>'status' <> 'removed'
    """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id, "role": str(role_id)},
        )
    )


def ensure_manual_practice(
    session, identity: WorkspaceContext, item_id: UUID, role_id: UUID, title: str
) -> None:
    """Append or restore under the schedule lock, preserving all user edits."""
    row = _lock_schedule(session, identity)
    items = _items(row)
    for index, item in enumerate(items):
        if item.id != item_id:
            continue
        if item.origin != "manual" or item.manual_role_id != role_id:
            raise ScheduleError("schedule_item_exists")
        if item.status != "removed":
            return
        updates = _progress_change(item, "restore", "", datetime.now(timezone.utc))
        items[index] = item.model_copy(update=updates)
        break
    else:
        items.append(
            StoredItem(
                id=item_id,
                title=title,
                estimated_minutes=30,
                priority=2,
                manual_role_id=role_id,
                origin="manual",
                status="accepted",
                user_override=True,
            )
        )
    _save(session, identity, row, items, _availability(row))


def remove_schedule_items(
    engine: Engine, identity: WorkspaceContext, payload: RemoveItems, *, now=None
) -> dict:
    ids = set(payload.item_ids)
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        items = _items(row)
        if not ids.issubset(item.id for item in items if item.status != "removed"):
            raise ScheduleError("schedule_item_not_found")
        for index, item in enumerate(items):
            if item.id not in ids:
                continue
            items[index] = item.model_copy(
                update={"status": "removed", "removed_status": item.status}
            )
        row = _save(session, identity, row, items, _availability(row))
        return _view(session, identity, row, now or datetime.now(timezone.utc))


def _progress_change(item: StoredItem, action: str, note: str, now: datetime) -> dict:
    if action == "restore":
        if not item.removed_status:
            raise ScheduleError("schedule_invalid_transition")
        return {"status": item.removed_status, "removed_status": None}
    if action == "accept":
        if item.status != "suggested":
            raise ScheduleError("schedule_invalid_transition")
        return {"status": "accepted"}
    if action == "reopen" and item.status not in {"completed", "skipped"}:
        raise ScheduleError("schedule_invalid_transition")
    if action == "skip" and item.status == "skipped":
        raise ScheduleError("schedule_invalid_transition")
    if action == "complete" and item.status == "completed":
        return {"completion_note": note}
    status = {"complete": "completed", "skip": "skipped", "reopen": "accepted"}[action]
    return {
        "status": status,
        "completed_at": now if status == "completed" else None,
        "completion_note": note if status == "completed" else "",
    }


def change_schedule_item(
    engine: Engine, identity: WorkspaceContext, item_id: UUID, payload: ChangeItem, *, now=None
) -> dict:
    if payload.action == "remove":
        return remove_schedule_items(
            engine,
            identity,
            RemoveItems(expected_revision=payload.expected_revision, item_ids=[item_id]),
            now=now,
        )
    now = now or datetime.now(timezone.utc)
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        items = _items(row)
        item = next((item for item in items if item.id == item_id), None)
        if item is None or (item.status == "removed" and payload.action != "restore"):
            raise ScheduleError("schedule_item_not_found")
        if payload.action == "edit":
            updates = payload.model_dump(
                include=payload.model_fields_set
                & {"title", "estimated_minutes", "priority", "scheduled_date"}
            )
            if "role_id" in payload.model_fields_set:
                if item.origin != "manual":
                    raise ScheduleError("schedule_invalid_transition")
                _validate_manual_role(session, identity, payload.role_id)
                updates["manual_role_id"] = payload.role_id
            if updates and set(updates) != {"priority"}:
                updates["user_override"] = True
            if "title" in updates and item.focus and not item.section_kind:
                # Preserve legacy section identity before a rename loses the prefix.
                updates["section_kind"] = item.kind
            if "title" in updates and not updates["title"].strip():
                raise ScheduleError("schedule_empty_title")
            current_status = "pending" if item.status in {"accepted", "suggested"} else item.status
            if payload.target_status and payload.target_status != current_status:
                action = {"pending": "reopen", "skipped": "skip", "completed": "complete"}[
                    payload.target_status
                ]
                updates.update(_progress_change(item, action, "", now))
        else:
            updates = _progress_change(item, payload.action, payload.completion_note, now)
        updated = StoredItem.model_validate({**item.model_dump(), **updates})
        items = [updated if value.id == item_id else value for value in items]
        row = _save(session, identity, row, items, _availability(row))
        return _view(session, identity, row, now)


def _role_focus_hashes(session, identity, role_focus: RoleFocus) -> set[str]:
    try:
        role, profile = load_current_role_profile(session, identity, role_focus.role_id)
    except PreparationError as exc:
        if str(exc) == "role_not_found":
            raise ScheduleError("schedule_role_not_found") from exc
        if str(exc) == "profile_not_found":
            raise ScheduleError("schedule_profile_not_found") from exc
        raise
    if (
        role["revision"] != role_focus.role_revision
        or role["content_sha256"] != role_focus.role_sha256
        or profile["revision"] != role_focus.profile_revision
        or profile["content_sha256"] != role_focus.profile_sha256
    ):
        raise ScheduleError("schedule_role_focus_stale")
    return set(focus_requirement_sha256s(compare_role_to_profile(profile, role)))


def _preview(session, row, identity, availability, now, role_focus: RoleFocus | None = None):
    today = local_day(now, availability.timezone)
    items = _items(row)
    focused_item_ids = None
    if role_focus is not None:
        focus_hashes = _role_focus_hashes(
            session,
            identity,
            role_focus,
        )
        focused_item_ids = [
            item.id
            for item in items
            if not item.protected
            and item.focus is not None
            and item.focus.role_id == role_focus.role_id
            and item.focus.requirement_sha256 in focus_hashes
        ]
    preview = preview_schedule(
        availability,
        items,
        today=today,
        focused_item_ids=focused_item_ids,
    )
    result = {
        "revision": row.revision if row else 0,
        "today": today.isoformat(),
        "availability": availability.model_dump(mode="json"),
        **preview.model_dump(mode="json"),
    }
    if role_focus is not None:
        result["role_focus"] = role_focus.model_dump(mode="json")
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
        preview = _preview(
            session,
            row,
            identity,
            payload.availability,
            now or datetime.now(timezone.utc),
            payload.role_focus,
        )
        # Keep tombstones in the signed preview and apply operation, outside the public list.
        preview["items"] = [item for item in preview["items"] if item["status"] != "removed"]
        return preview


def apply_plan_preview(
    engine: Engine, identity: WorkspaceContext, payload: ApplyPreview, *, now=None
):
    with workspace_session(engine, identity) as session:
        if payload.role_focus is not None:
            # Role and profile writers share this lock. Keep both revisions stable through save.
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"{identity.workspace_id}:{identity.actor_id}"},
            )
        row = _locked(session, identity, payload.expected_revision)
        # A contended owner lock can cross midnight; bind to the day at write time.
        now = now or datetime.now(timezone.utc)
        preview = _preview(session, row, identity, payload.availability, now, payload.role_focus)
        if preview["preview_digest"] != payload.preview_digest:
            raise ScheduleError("schedule_preview_expired")
        items = TypeAdapter(list[StoredItem]).validate_json(json.dumps(preview["items"]))
        row = _save(session, identity, row, items, payload.availability)
        return _view(session, identity, row, now)


def _report_role_id(session, identity, preparation: PreparationReport) -> UUID:
    row = (
        session.execute(
            text("""
            SELECT role_id,snapshot_json,snapshot_sha256
            FROM interview_preparation_plans
            WHERE workspace_id=:workspace AND owner_id=:actor AND id=:plan
            """),
            {
                "workspace": identity.workspace_id,
                "actor": identity.actor_id,
                "plan": preparation.draft_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if (
        row is None
        or row["snapshot_sha256"] != preparation.draft_digest
        or not isinstance(row["snapshot_json"], dict)
        or not isinstance(row["snapshot_json"].get("role"), dict)
        or row["snapshot_json"]["role"].get("id") != str(row["role_id"])
    ):
        raise ScheduleError("schedule_report_not_found")
    return row["role_id"]


def _load_preparation_report(
    engine, identity, task_id: UUID
) -> tuple[dict, PreparationReport, UUID]:
    try:
        report = load_task_report(engine, identity, task_id)
    except ReportError as exc:
        raise ScheduleError("schedule_report_not_found") from exc
    raw = report["body_json"].get("preparation")
    if raw is None:
        raise ScheduleError("schedule_report_unsupported")
    preparation = PreparationReport.model_validate_json(json.dumps(raw))
    report_id = UUID(str(report.get("report_id", report.get("id"))))
    return report, preparation, report_id


def _merge_focus_items(
    session,
    identity: WorkspaceContext,
    row,
    specs: list[PracticeSuggestion],
    *,
    single: bool = False,
) -> dict:
    items = _items(row)
    merged = merge_practices(items, specs)
    if merged.items != items:
        row = _save(session, identity, row, merged.items, _availability(row))
    result = _view(session, identity, row, datetime.now(timezone.utc))
    result.update(imported_count=merged.imported, restored_count=merged.restored)
    if single:
        result["item_id"] = str(merged.item_id) if merged.item_id else None
    else:
        result["collapsed_count"] = merged.collapsed
    return result


def _report_suggestion(
    task_id: UUID, report_id: UUID, role_id: UUID, kind: DeliverableKind, item: PreparationItem
) -> PracticeSuggestion:
    key = f"{kind}:{item.requirement_line}"
    return PracticeSuggestion(
        item_id=uuid5(task_id, key),
        legacy_key=key,
        focus=FocusReference(
            role_id=role_id, requirement_sha256=requirement_sha256(item.requirement)
        ),
        kind=kind,
        requirement=item.requirement,
        actions=item.actions,
        origin="report",
        task_id=task_id,
        report_id=report_id,
    )


def import_report_actions(
    engine: Engine, identity: WorkspaceContext, payload: ImportReport | ImportReportItem
) -> dict:
    _, preparation, report_id = _load_preparation_report(engine, identity, payload.task_id)
    selected = [(section.kind, item) for section in preparation.sections for item in section.items]
    single = isinstance(payload, ImportReportItem)
    if single:
        selected = [
            (kind, item)
            for kind, item in selected
            if kind == payload.section_kind and item.requirement_line == payload.requirement_line
        ]
        if not selected:
            raise ScheduleError("schedule_report_item_not_found")
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        role_id = _report_role_id(session, identity, preparation)
        specs = [
            _report_suggestion(payload.task_id, report_id, role_id, kind, item)
            for kind, item in selected
        ]
        return _merge_focus_items(session, identity, row, specs, single=single)


def import_report_item(
    engine: Engine, identity: WorkspaceContext, payload: ImportReportItem
) -> dict:
    return import_report_actions(engine, identity, payload)


def _role_requirements(session, identity: WorkspaceContext, role_id: UUID) -> dict[int, dict]:
    try:
        role, profile = load_current_role_profile(session, identity, role_id)
    except PreparationError as exc:
        if str(exc) in {"role_not_found", "profile_not_found"}:
            raise ScheduleError(f"schedule_{exc}") from exc
        raise
    comparison, _ = compare_profile_requirements(profile, str(role["description"]))
    return {item["line"]: item for item in comparison}


def _requirement_spec(
    role_id: UUID, kind: DeliverableKind, requirement: dict
) -> PracticeSuggestion:
    value = str(requirement["text"])
    sha = requirement_sha256(value)
    return PracticeSuggestion(
        item_id=uuid5(role_id, f"{kind}:{sha}"),
        focus=FocusReference(role_id=role_id, requirement_sha256=sha),
        kind=kind,
        requirement=value,
        actions=outline_actions(kind, value, related=requirement["status"] == "related_background"),
        origin="requirement",
    )


def add_requirement_item(
    engine: Engine, identity: WorkspaceContext, payload: RequirementItem
) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        requirement = _role_requirements(session, identity, payload.role_id).get(
            payload.requirement_line
        )
        if requirement is None:
            raise ScheduleError("schedule_requirement_not_found")
        spec = _requirement_spec(payload.role_id, payload.kind, requirement)
        return _merge_focus_items(session, identity, row, [spec], single=True)


def add_diagnostic_gaps(engine: Engine, identity: WorkspaceContext, payload: AddGaps) -> dict:
    """Validate all selected lines against the current roles before writing one revision."""
    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        row = _locked(session, identity, payload.expected_revision)
        comparisons = {}
        specs = []
        for entry in payload.requirements:
            if entry.role_id not in comparisons:
                comparisons[entry.role_id] = _role_requirements(session, identity, entry.role_id)
            requirement = comparisons[entry.role_id].get(entry.requirement_line)
            if (
                not requirement
                or requirement["status"] != "not_mentioned"
                or requirement.get("soft_skill")
                or requirement.get("constraint")
                or requirement_sha256(requirement["text"]) != entry.requirement_sha256
            ):
                raise ScheduleError("schedule_role_focus_stale")
            specs.append(_requirement_spec(entry.role_id, "gap_report", requirement))
        return _merge_focus_items(session, identity, row, specs)
