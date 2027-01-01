"""Canonical task lifecycle policy shared by task APIs and clients."""

from __future__ import annotations

TERMINAL_STATUSES = frozenset({"succeeded", "partial", "failed", "cancelled"})
POLL_INTERVALS_MS = {
    "queued": 2500,
    "running": 2500,
    "waiting_user": 2500,
    "reconciling": 10000,
    "paused": 15000,
    "retry_wait": 30000,
}


def task_lifecycle(
    status: str,
    *,
    retry_available: bool,
    resume_available: bool,
    can_control: bool = True,
    pause_requested: bool = False,
    cancel_requested: bool = False,
) -> dict[str, object]:
    """Return additive presentation and interaction capabilities for a task."""
    actions: list[str] = []
    requires_user_action = False
    if status in {"succeeded", "partial"}:
        actions.append("view_report")
    elif not can_control:
        # Shared legacy tasks are readable by members, but web mutations require ownership.
        actions = []
    elif status == "waiting_user":
        actions.append("answer_questions")
        requires_user_action = True
    elif status in {"queued", "running"}:
        if not cancel_requested:
            if not pause_requested:
                actions.append("pause")
            actions.append("cancel")
    elif status == "paused":
        if resume_available:
            actions.append("resume")
            requires_user_action = True
        actions.append("cancel")
    elif status == "retry_wait":
        actions.append("open_recovery")
        requires_user_action = True
    elif status == "reconciling":
        actions.extend(("close", "open_recovery"))
    elif status == "failed":
        actions.append("open_recovery")
        if retry_available:
            actions.insert(0, "retry")
            requires_user_action = True

    return {
        "is_terminal": status in TERMINAL_STATUSES,
        "requires_user_action": requires_user_action,
        "available_actions": actions,
        "poll_after_ms": POLL_INTERVALS_MS.get(status),
    }
