"""Owner-scoped long-term plans; previews never write and old previews cannot apply."""

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, TypeAdapter, model_validator
from sqlalchemy import Engine, func, select, text

from cr_core.models import PreparationSchedule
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
    ScheduleItem,
    local_day,
    preview_schedule,
)
from cr_core.research.preparation_report import (
    DeliverableKind,
    PreparationReport,
    outline_actions,
)
from cr_core.research.report import ReportError, load_task_report
from cr_core.tenancy import WorkspaceContext, workspace_session


class ScheduleError(ValueError):
    pass


class FocusReference(ScheduleContract):
    role_id: UUID
    requirement_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class StoredItem(ScheduleItem):
    instructions: str = Field(default="", max_length=16000)
    completion_note: str = Field(default="", max_length=1000)
    source_task_id: UUID | None = None
    source_report_id: UUID | None = None
    focus: FocusReference | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def consistent_source_and_completion(self):
        if (self.status == "completed") != (self.completed_at is not None):
            raise ValueError("completion requires an explicit user timestamp")
        if self.completed_at is not None and self.completed_at.tzinfo is None:
            raise ValueError("completion timestamp must be timezone aware")
        if self.origin == "report" and (not self.source_task_id or not self.source_report_id):
            raise ValueError("report suggestions require a saved report binding")
        if self.origin == "requirement" and (
            self.source_task_id or self.source_report_id or self.focus is None
        ):
            raise ValueError("requirement actions require role focus only")
        if self.origin == "manual" and (self.source_task_id or self.source_report_id):
            raise ValueError("manual actions cannot claim a report origin")
        if self.origin == "manual" and self.focus is not None:
            raise ValueError("manual actions cannot claim role focus")
        return self


class RoleFocus(ScheduleContract):
    role_id: UUID
    role_revision: int = Field(ge=1, le=100000)
    role_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_revision: int = Field(ge=1, le=100000)
    profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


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


class ImportReportItem(Versioned):
    task_id: UUID
    section_kind: DeliverableKind
    requirement_line: int = Field(ge=1)


class RequirementItem(Versioned):
    role_id: UUID
    requirement_line: int = Field(ge=1)
    kind: DeliverableKind = "gap_report"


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


def _user_touched(item: StoredItem) -> bool:
    # `scheduled_date` alone is not a user decision: planning writes it onto
    # untouched suggestions, so only explicit overrides and closed states count.
    return item.status in {"accepted", "completed", "skipped"} or item.user_override


def _collapse_duplicate_focus_items(items: list[StoredItem]) -> tuple[list[StoredItem], int]:
    """Keep one row per role requirement, tombstoning only untouched copies.

    Suggestions used to be keyed by report, so an older schedule can hold
    several copies of the same requirement. Rows the user acted on are never
    dropped; only plain suggestions lose their duplicate.
    """
    groups: dict[tuple, list[int]] = {}
    for index, item in enumerate(items):
        if item.status == "removed" or item.focus is None:
            continue
        key = (item.focus.role_id, item.focus.requirement_sha256, item.title.split(" · ")[0])
        groups.setdefault(key, []).append(index)
    collapsed: list[StoredItem] = []
    dropped = 0
    for index, item in enumerate(items):
        duplicates = (
            groups.get(
                (item.focus.role_id, item.focus.requirement_sha256, item.title.split(" · ")[0])
            )
            if item.focus is not None and item.status != "removed"
            else None
        )
        if duplicates and len(duplicates) > 1 and not _user_touched(item):
            keeper = min(
                duplicates, key=lambda position: (not _user_touched(items[position]), position)
            )
            if keeper != index:
                collapsed.append(item.model_copy(update={"status": "removed"}))
                dropped += 1
                continue
        collapsed.append(item)
    return collapsed, dropped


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
            # Retain identity, source binding and focus so the report that owns this
            # row can bring it back on a later import; a different report of the same
            # frozen task still recognises the tombstone and leaves the removal alone.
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
                if payload.action == "reopen" and item.status not in {"completed", "skipped"}:
                    raise ScheduleError("schedule_invalid_transition")
                if payload.action == "skip" and item.status == target:
                    raise ScheduleError("schedule_invalid_transition")
                if payload.action == "complete" and item.status == "completed":
                    updates.update(completion_note=payload.completion_note)
                else:
                    updates.update(
                        status=target,
                        completed_at=now if target == "completed" else None,
                        completion_note=payload.completion_note if target == "completed" else "",
                    )
            updated = StoredItem.model_validate({**item.model_dump(), **updates})
            items = [updated if value.id == item_id else value for value in items]
        row = _save(session, identity, row, items, _availability(row))
        return _view(row, now)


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
        return _preview(
            session,
            row,
            identity,
            payload.availability,
            now or datetime.now(timezone.utc),
            payload.role_focus,
        )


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
        return _view(row, now)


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


_SECTION_LABELS: dict[str, str] = {
    "gap_report": "差距自查",
    "skill_recommendations": "学习实践",
    "interview_checklist": "面试练习",
}


def _new_focus_item(
    *,
    item_id: UUID,
    focus: FocusReference,
    kind: str,
    requirement: str,
    actions: list[str],
    origin: Literal["report", "requirement"],
    task_id: UUID | None = None,
    report_id: UUID | None = None,
) -> StoredItem:
    return StoredItem(
        id=item_id,
        title=f"{_SECTION_LABELS[kind]} · {requirement}"[:240],
        instructions="\n".join(actions)[:16000],
        estimated_minutes=30,
        priority=2,
        origin=origin,
        status="suggested",
        source_task_id=task_id,
        source_report_id=report_id,
        focus=focus,
    )


def _owned_report_item(items: list[StoredItem], spec: dict) -> tuple[StoredItem | None, bool]:
    """Find the row this report already owns, tombstones included.

    The frozen task owns the recommendation across report revisions, so an old
    report-based ID is recognised as well as the current task-based one. The
    second value reports whether the row is bound to the report being imported:
    only that report may revive a removal, a newer revision of the same task must
    not undo a decision the reader already made.
    """
    legacy_key = spec.get("legacy_key")
    report_id = spec.get("report_id")
    for item in items:
        if item.id != spec["item_id"] and not (
            legacy_key is not None
            and item.source_report_id is not None
            and item.id == uuid5(item.source_report_id, legacy_key)
        ):
            continue
        if report_id is not None and item.source_report_id != report_id:
            return item, False
        return item, True
    return None, False


def _merge_focus_items(session, identity: WorkspaceContext, row, specs: list[dict]) -> dict:
    """Merge focus-bound suggestions idempotently, keeping user decisions.

    A role requirement is one piece of practice, no matter how many reports
    restate it. Only the section kind separates the actions. A removed report
    suggestion stays a tombstone that the report owning it can bring back, so
    the add/remove/re-add loop closes without writing a second copy.
    """
    items = _items(row)
    additions: list[StoredItem] = []
    backfilled = 0
    restored = 0
    for spec in specs:
        focus: FocusReference = spec["focus"]
        existing, owned_by_report = _owned_report_item(items, spec)
        if existing is None:
            existing = next(
                (
                    item
                    for item in [*items, *additions]
                    if item.focus is not None
                    and item.focus.role_id == focus.role_id
                    and item.focus.requirement_sha256 == focus.requirement_sha256
                    and item.title.split(" · ")[0] == _SECTION_LABELS[spec["kind"]]
                ),
                None,
            )
        if existing is not None:
            # An explicit click on a role requirement is a new add decision, so it
            # revives its own tombstone. Report batches only revive the row owned by
            # the report being imported; they must not undo a removal made elsewhere.
            restore_explicit = existing.status == "removed" and spec["origin"] == "requirement"
            restore_report = (
                existing.status == "removed"
                and existing.origin == "report"
                and owned_by_report
            )
            if restore_explicit or restore_report:
                updates: dict = {
                    "status": "suggested",
                    "completed_at": None,
                    "completion_note": "",
                }
                if existing.focus is None:
                    updates["focus"] = focus
                revived = existing.model_copy(update=updates)
                items = [revived if item.id == revived.id else item for item in items]
                existing = revived
                restored += 1
            if existing.focus is None:
                upgraded = existing.model_copy(update={"focus": focus})
                items = [upgraded if item.id == upgraded.id else item for item in items]
                backfilled += 1
            continue
        additions.append(
            _new_focus_item(
                item_id=spec["item_id"],
                focus=focus,
                kind=spec["kind"],
                requirement=spec["requirement"],
                actions=spec["actions"],
                origin=spec["origin"],
                task_id=spec.get("task_id"),
                report_id=spec.get("report_id"),
            )
        )
    saved_items = [*items, *additions]
    saved_items, collapsed = _collapse_duplicate_focus_items(saved_items)
    if not additions and not backfilled and not collapsed and not restored:
        return {
            "view": _view(row, datetime.now(timezone.utc)),
            "imported_count": 0,
            "restored_count": 0,
            "collapsed_count": 0,
            "saved": False,
        }
    row = _save(session, identity, row, saved_items, _availability(row))
    return {
        "view": _view(row, datetime.now(timezone.utc)),
        "imported_count": len(additions) + restored,
        "restored_count": restored,
        "collapsed_count": collapsed,
        "saved": True,
    }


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


def import_report_actions(
    engine: Engine, identity: WorkspaceContext, payload: ImportReport
) -> dict:
    _, preparation, report_id = _load_preparation_report(engine, identity, payload.task_id)
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        role_id = _report_role_id(session, identity, preparation)
        specs = []
        for section in preparation.sections:
            for focus in section.items:
                key = f"{section.kind}:{focus.requirement_line}"
                specs.append(
                    {
                        "item_id": uuid5(payload.task_id, key),
                        "legacy_key": key,
                        "focus": FocusReference(
                            role_id=role_id,
                            requirement_sha256=requirement_sha256(focus.requirement),
                        ),
                        "kind": section.kind,
                        "requirement": focus.requirement,
                        "actions": focus.actions,
                        "origin": "report",
                        "task_id": payload.task_id,
                        "report_id": report_id,
                    }
                )
        merged = _merge_focus_items(session, identity, row, specs)
        return {
            **merged["view"],
            "imported_count": merged["imported_count"],
            "restored_count": merged["restored_count"],
            "collapsed_count": merged["collapsed_count"],
        }


def import_report_item(
    engine: Engine, identity: WorkspaceContext, payload: ImportReportItem
) -> dict:
    """Import exactly one requirement of one section; other suggestions stay put."""
    _, preparation, report_id = _load_preparation_report(engine, identity, payload.task_id)
    section = next(
        (value for value in preparation.sections if value.kind == payload.section_kind), None
    )
    item = (
        next(
            (
                value
                for value in section.items
                if value.requirement_line == payload.requirement_line
            ),
            None,
        )
        if section is not None
        else None
    )
    if item is None:
        raise ScheduleError("schedule_report_item_not_found")
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        role_id = _report_role_id(session, identity, preparation)
        key = f"{payload.section_kind}:{payload.requirement_line}"
        spec = {
            "item_id": uuid5(payload.task_id, key),
            "legacy_key": key,
            "focus": FocusReference(
                role_id=role_id,
                requirement_sha256=requirement_sha256(item.requirement),
            ),
            "kind": payload.section_kind,
            "requirement": item.requirement,
            "actions": item.actions,
            "origin": "report",
            "task_id": payload.task_id,
            "report_id": report_id,
        }
        merged = _merge_focus_items(session, identity, row, [spec])
        return {
            **merged["view"],
            "imported_count": merged["imported_count"],
            "restored_count": merged["restored_count"],
            "item_id": str(spec["item_id"]),
        }


def add_requirement_item(
    engine: Engine, identity: WorkspaceContext, payload: RequirementItem
) -> dict:
    """Add one role requirement as a focus-bound schedule item (diagnostics page)."""
    with workspace_session(engine, identity) as session:
        row = _locked(session, identity, payload.expected_revision)
        try:
            role, profile = load_current_role_profile(session, identity, payload.role_id)
        except PreparationError as exc:
            if str(exc) == "role_not_found":
                raise ScheduleError("schedule_role_not_found") from exc
            if str(exc) == "profile_not_found":
                raise ScheduleError("schedule_profile_not_found") from exc
            raise
        comparison, _ = compare_profile_requirements(profile, str(role["description"]))
        requirement = next(
            (item for item in comparison if item["line"] == payload.requirement_line), None
        )
        if requirement is None:
            raise ScheduleError("schedule_requirement_not_found")
        text_value = str(requirement["text"])
        sha = requirement_sha256(text_value)
        item_id = uuid5(payload.role_id, f"{payload.kind}:{sha}")
        spec = {
            "item_id": item_id,
            "focus": FocusReference(role_id=payload.role_id, requirement_sha256=sha),
            "kind": payload.kind,
            "requirement": text_value,
            "actions": outline_actions(
                payload.kind,
                text_value,
                related=requirement["status"] == "related_background",
            ),
            "origin": "requirement",
        }
        merged = _merge_focus_items(session, identity, row, [spec])
        return {
            **merged["view"],
            "imported_count": merged["imported_count"],
            "restored_count": merged["restored_count"],
            "item_id": str(item_id),
        }
