from datetime import UTC, datetime
from uuid import uuid4

import pytest
from cr_core.preparation_plans import (
    CreatePreparationPlan,
    PreparationPlanError,
    _digest,
    _snapshot,
    _view,
    preparation_focus,
)
from pydantic import ValidationError


def request(**changes):
    value = {
        "request_id": uuid4(),
        "role_id": uuid4(),
        "role_revision": 2,
        "role_sha256": "a" * 64,
        "profile_revision": 4,
        "profile_sha256": "b" * 64,
        "deliverables": ["gap_report", "interview_checklist"],
        "time_budget_seconds": 600,
    }
    value.update(changes)
    return value


def test_preparation_plan_accepts_only_user_choices_and_exact_supported_durations():
    parsed = CreatePreparationPlan.validate_request(request(time_budget_seconds=1200))
    assert parsed.time_budget_seconds == 1200
    assert parsed.deliverables == ["gap_report", "interview_checklist"]


def test_preparation_plan_normalizes_optional_focus_and_interview_date():
    parsed = CreatePreparationPlan.validate_request(
        request(focus="  重点准备缓存一致性  ", interview_date="2026-12-30")
    )
    assert parsed.focus == "重点准备缓存一致性"
    assert parsed.interview_date.isoformat() == "2026-12-30"
    blank = CreatePreparationPlan.validate_request(request(focus="   ", interview_date=""))
    assert blank.focus is None and blank.interview_date is None
    for changes in ({"focus": "x" * 1001}, {"interview_date": "2026-13-40"}):
        with pytest.raises(ValidationError):
            CreatePreparationPlan.validate_request(request(**changes))


def test_preparation_snapshot_keeps_focus_text_and_requirement_items_apart():
    snapshot = _snapshot(
        {
            "id": uuid4(),
            "revision": 1,
            "content_sha256": "a" * 64,
            "title": "后端工程师",
            "company": "示例公司",
            "description": "熟悉缓存",
        },
        {"id": uuid4(), "revision": 1, "content_sha256": "b" * 64},
        ["gap_report"],
        600,
        comparison={
            "requirements": [
                {"line": 1, "text": "熟悉缓存", "status": "not_mentioned", "profile_entries": []}
            ],
            "interpretation": "not_mentioned_means_unknown",
        },
        decisions=None,
        focus="重点准备高并发",
    )
    assert snapshot["focus"] == "重点准备高并发"
    assert isinstance(snapshot["preparation_focus"], list)
    assert snapshot["preparation_focus"][0]["role_requirement"] == "熟悉缓存"


def test_preparation_plan_accepts_versioned_memory_references_only():
    ref = {"id": str(uuid4()), "revision": 1}
    parsed = CreatePreparationPlan.validate_request(request(memory_references=[ref]))
    assert parsed.memory_references[0].model_dump(mode="json") == ref
    for value in (
        [ref, {**ref, "revision": 2}],
        [{**ref, "statement": "untrusted"}],
        [{**ref, "revision": 0}],
    ):
        with pytest.raises(ValidationError):
            CreatePreparationPlan.validate_request(request(memory_references=value))


@pytest.mark.parametrize(
    "changes",
    [
        {"time_budget_seconds": 601},
        {"time_budget_seconds": 2400},
        {"deliverables": []},
        {"deliverables": ["gap_report", "gap_report"]},
        {"deliverables": ["invented"]},
        {"profile_sha256": "not-a-digest"},
        {"extra": "client generated goal"},
    ],
)
def test_preparation_plan_rejects_unsupported_or_client_generated_fields(changes):
    with pytest.raises((ValidationError, ValueError)):
        CreatePreparationPlan.validate_request(request(**changes))


def test_preparation_plan_view_rejects_snapshot_digest_mismatch():
    snapshot = {"schema_version": "interview-preparation-plan-v1"}
    row = {
        "id": uuid4(),
        "created_at": datetime.now(UTC),
        "snapshot_sha256": _digest(snapshot),
    }
    assert _view(row, snapshot)["digest"] == _digest(snapshot)
    row["snapshot_sha256"] = "0" * 64
    with pytest.raises(PreparationPlanError, match="preparation_snapshot_corrupt"):
        _view(row, snapshot)


def test_preparation_plan_accepts_a_bound_self_report_digest():
    payload = {
        "request_id": str(uuid4()),
        "role_id": str(uuid4()),
        "role_revision": 1,
        "role_sha256": "a" * 64,
        "profile_revision": 1,
        "profile_sha256": "b" * 64,
        "decisions_sha256": "c" * 64,
        "deliverables": ["gap_report"],
        "time_budget_seconds": 600,
    }
    assert CreatePreparationPlan.model_validate(payload).decisions_sha256 == "c" * 64
    with pytest.raises(ValidationError):
        CreatePreparationPlan.model_validate({**payload, "decisions_sha256": "bad"})


def test_private_v2_draft_only_reuses_explicit_followup_answers():
    from cr_core.research.preparation_report import PreparationFocus
    from cr_core.research.user_questions import questions_for_focus

    snapshot = {
        "schema_version": "interview-preparation-plan-v2",
        "privacy": {"use_personal_background": False},
        "preparation_focus": [
            {
                "line": line,
                "role_requirement": f"技术要求 {line}",
                "status": "related_background",
                "related_background": [],
                "self_report_status": "no_experience",
                "skip_background_question": True,
            }
            for line in (1, 2)
        ],
        "followup_answers": [{"line": 2, "answer": "本次明确提供的经历"}],
    }
    digest = _digest(snapshot)
    focus = [PreparationFocus.model_validate(item) for item in preparation_focus(snapshot)]
    assert focus[0].self_report_action() is None
    assert [q.requirement_line for q in questions_for_focus(focus)] == [1]
    assert focus[1].self_report_status == "has_experience"
    assert _digest(snapshot) == digest
