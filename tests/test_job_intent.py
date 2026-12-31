"""Conservative role-intent suggestions from saved profile text only."""

import pytest
from cr_core.job_intent import derive_job_intent


def profile(**changes):
    return {
        "revision": 7,
        "content": {
            "basics": {"city": "", "target": "", "summary": ""},
            "work": [],
            "projects": [],
            "learning": [],
        },
        **changes,
    }


def test_explicit_target_is_authoritative_and_never_rewritten_as_a_suggestion():
    value = profile(
        content={
            "basics": {"city": "杭州", "target": "资深平台工程师", "summary": "后端开发"},
            "work": [],
            "projects": [],
            "learning": [],
        }
    )

    assert derive_job_intent(value) == {
        "schema_version": "job-intent-suggestion-v1",
        "profile_revision": 7,
        "status": "confirmed",
        "target": "资深平台工程师",
        "candidates": [],
    }


def test_missing_target_suggests_only_directions_with_traceable_saved_evidence():
    value = profile(
        content={
            "basics": {"city": "杭州", "target": "", "summary": "负责后端服务开发"},
            "work": [
                {
                    "id": "work-1",
                    "title": "后端工程师",
                    "organization": "Example",
                    "period": "2024 至今",
                    "description": "使用 Python、FastAPI 和 PostgreSQL 开发后端服务。",
                }
            ],
            "projects": [],
            "learning": [],
        }
    )

    result = derive_job_intent(value)

    assert result["status"] == "suggested"
    assert result["target"] is None
    assert result["profile_revision"] == 7
    assert result["candidates"][0]["target"] == "后端工程师"
    assert any(
        evidence["section"] == "work"
        and evidence["title"] == "后端工程师"
        and {"Python", "FastAPI", "PostgreSQL"}.intersection(evidence["matched_terms"])
        for evidence in result["candidates"][0]["evidence"]
    )


def test_ambiguous_background_returns_multiple_candidates_without_claiming_confirmation():
    value = profile(
        content={
            "basics": {"city": "", "target": "", "summary": ""},
            "work": [
                {
                    "id": "work-1",
                    "title": "软件工程师",
                    "organization": "Example",
                    "period": "2024 至今",
                    "description": "负责后端服务和 React 管理控制台。",
                }
            ],
            "projects": [],
            "learning": [],
        }
    )

    result = derive_job_intent(value)

    assert result["status"] == "suggested"
    assert result["target"] is None
    assert {item["target"] for item in result["candidates"]} >= {
        "后端工程师",
        "前端工程师",
    }


def test_insufficient_or_malformed_profile_never_guesses_a_role():
    for value in (
        profile(content={"basics": {"city": "", "target": "", "summary": ""}}),
        profile(content={"basics": {"city": "", "target": "", "summary": "热爱挑战"}}),
        {"revision": 1, "content": None},
        {"revision": 1, "content": {"basics": {"target": ""}, "work": "bad"}},
    ):
        result = derive_job_intent(value)
        assert result["status"] == "insufficient"
        assert result["target"] is None
        assert result["candidates"] == []


@pytest.mark.parametrize(
    "target",
    ["AI 产品经理", "<script>后端</script>", "后端\x00工程师", "x" * 161],
)
def test_explicit_target_is_safely_normalized_or_rejected(target):
    value = profile(
        content={
            "basics": {"city": "", "target": target, "summary": ""},
            "work": [],
            "projects": [],
            "learning": [],
        }
    )
    result = derive_job_intent(value)
    assert result["profile_revision"] == 7
    if target == "AI 产品经理":
        assert result["status"] == "confirmed"
        assert result["target"] == target
        assert not result["candidates"]
    else:
        assert result["status"] == "insufficient"
        assert result["target"] is None
        assert result["candidates"] == []
