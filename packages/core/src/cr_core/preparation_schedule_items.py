"""Schedule item identities and pure merging of diagnostic and report suggestions."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from cr_core.preparation_schedule import ScheduleContract, ScheduleItem
from cr_core.research.preparation_report import DeliverableKind

_SECTION_LABELS: dict[DeliverableKind, str] = {
    "gap_report": "差距自查",
    "skill_recommendations": "学习实践",
    "interview_checklist": "面试练习",
}


class FocusReference(ScheduleContract):
    role_id: UUID
    requirement_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class StoredItem(ScheduleItem):
    section_kind: DeliverableKind | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    manual_role_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    removed_status: Literal["suggested", "accepted", "completed", "skipped"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    instructions: str = Field(default="", max_length=16000)
    completion_note: str = Field(default="", max_length=1000)
    source_task_id: UUID | None = None
    source_report_id: UUID | None = None
    focus: FocusReference | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def consistent_source_and_completion(self):
        if self.removed_status and self.status != "removed":
            raise ValueError("only removed practice can have undo metadata")
        if self.section_kind and self.origin == "manual":
            raise ValueError("manual actions cannot claim a report section")
        if self.manual_role_id and self.origin != "manual":
            raise ValueError("only manual practice can select a role")
        if ((self.removed_status or self.status) == "completed") != (self.completed_at is not None):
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

    @property
    def kind(self) -> DeliverableKind | None:
        if self.section_kind:
            return self.section_kind
        # Schedules saved before section_kind used a prefix on the editable title.
        prefix = self.title.partition(" · ")[0]
        return next((kind for kind, label in _SECTION_LABELS.items() if label == prefix), None)

    @property
    def touched(self) -> bool:
        # Planning can set dates on untouched suggestions. Only explicit edits count.
        return (
            self.status in {"accepted", "completed", "skipped"}
            or self.user_override
            or self.priority != 2
        )


@dataclass(frozen=True)
class PracticeSuggestion:
    item_id: UUID
    focus: FocusReference
    kind: DeliverableKind
    requirement: str
    actions: list[str]
    origin: Literal["report", "requirement"]
    task_id: UUID | None = None
    report_id: UUID | None = None
    legacy_key: str | None = None

    def new_item(self) -> StoredItem:
        return StoredItem(
            id=self.item_id,
            section_kind=self.kind,
            title=f"{_SECTION_LABELS[self.kind]} · {self.requirement}"[:240],
            instructions="\n".join(self.actions)[:16000],
            estimated_minutes=30,
            priority=2,
            origin=self.origin,
            status="suggested",
            source_task_id=self.task_id,
            source_report_id=self.report_id,
            focus=self.focus,
        )


@dataclass(frozen=True)
class PracticeMerge:
    items: list[StoredItem]
    imported: int
    restored: int
    collapsed: int
    item_id: UUID | None


def collapse_duplicate_focus_items(items: list[StoredItem]) -> tuple[list[StoredItem], int]:
    """Keep user decisions, otherwise keep the first suggestion for each requirement and kind."""
    keepers = {}
    for item in items:
        if item.status == "removed" or item.focus is None or item.kind is None:
            continue
        key = (item.focus, item.kind)
        if key not in keepers or item.touched:
            keepers[key] = item.id
    result = []
    dropped = 0
    for item in items:
        keeper = keepers.get((item.focus, item.kind))
        if keeper and keeper != item.id and item.status != "removed" and not item.touched:
            item = item.model_copy(update={"status": "removed"})
            dropped += 1
        result.append(item)
    return result, dropped


def merge_practices(
    items: list[StoredItem], suggestions: list[PracticeSuggestion]
) -> PracticeMerge:
    """Resolve IDs within a single owner's schedule. Prefer visible rows over tombstones."""
    by_id = {item.id: item for item in items}
    by_focus = {}
    legacy = []
    for item in items:
        if item.source_report_id:
            legacy.append(item)
        if item.focus and item.kind:
            key = (item.focus, item.kind)
            if key not in by_focus or by_id[by_focus[key]].status == "removed":
                by_focus[key] = item.id

    restored = 0
    matched = None
    for suggestion in suggestions:
        key = (suggestion.focus, suggestion.kind)
        existing = by_id.get(suggestion.item_id)
        if existing is None and suggestion.legacy_key:
            # Older imports used the report revision as UUID namespace.
            existing = next(
                (
                    by_id[item.id]
                    for item in legacy
                    if item.id == uuid5(item.source_report_id, suggestion.legacy_key)
                ),
                None,
            )
        shared = by_id.get(by_focus.get(key))
        if existing is None or (
            existing.status == "removed" and shared and shared.status != "removed"
        ):
            existing = shared
        if existing is None:
            current = suggestion.new_item()
        else:
            updates = {}
            if existing.status == "removed":
                updates.update(status=existing.removed_status or "suggested", removed_status=None)
                restored += 1
            if not existing.focus:
                updates["focus"] = suggestion.focus
            if not existing.kind:
                updates["section_kind"] = suggestion.kind
            current = existing.model_copy(update=updates) if updates else existing
        by_id[current.id] = current
        by_focus[key] = current.id
        matched = current.id

    saved, collapsed = collapse_duplicate_focus_items(list(by_id.values()))
    item_id = None
    if len(suggestions) == 1:
        spec = suggestions[0]
        item_id = next(
            (
                item.id
                for item in saved
                if item.status != "removed"
                and (item.id == matched or (item.focus == spec.focus and item.kind == spec.kind))
            ),
            None,
        )
    return PracticeMerge(saved, len(saved) - len(items) + restored, restored, collapsed, item_id)
