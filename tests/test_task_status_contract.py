import json
from pathlib import Path

from cr_core.research.status import task_lifecycle


def test_task_status_contract_matches_shared_fixture():
    cases = json.loads(
        (Path(__file__).parent / "fixtures" / "task-status-contract.json").read_text(
            encoding="utf-8"
        )
    )
    for case in cases:
        actual = task_lifecycle(
            case["status"],
            retry_available=case["retry_available"],
            resume_available=case.get("resume_available", True),
            can_control=case.get("can_control", True),
            cancel_requested=case.get("cancel_requested", False),
            pause_requested=case.get("pause_requested", False),
        )
        expected = {
            key: case[key]
            for key in (
                "is_terminal",
                "requires_user_action",
                "available_actions",
                "poll_after_ms",
            )
        }
        assert actual == expected, case["status"]
