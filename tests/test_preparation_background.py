"""Long profiles remain saved in full while executor input stays bounded."""

import pytest
from cr_core.preparation_execution import _profile_facts
from cr_core.preparation_plans import PreparationPlanError


def test_short_profile_is_lossless_and_keeps_existing_order():
    text = "背景" * 501
    facts, total = _profile_facts({"basics": {"summary": text}}, "Python")
    assert total == 3
    assert "".join(f["statement"] for f in facts) == text


def test_long_profile_prioritizes_role_relevance_and_diverse_requirements():
    content = {
        "work": [
            {"id": str(i), "title": f"经历{i}", "description": "海报排版和活动筹备" + str(i)}
            for i in range(15)
        ]
    }
    content["work"].extend(
        [
            {
                "id": "python",
                "title": "Python",
                "description": "Python FastAPI service reliability",
            },
            {"id": "sql", "title": "数据库", "description": "PostgreSQL query tuning"},
        ]
    )
    role = "Python FastAPI\nPostgreSQL query"
    facts, total = _profile_facts(content, role)
    assert total == 17 and len(facts) == 12
    assert {f["statement"] for f in facts[:2]} == {
        "Python FastAPI service reliability",
        "PostgreSQL query tuning",
    }
    assert facts == _profile_facts(content, role)[0]
    assert len(content["work"]) == 17
    assert all(f["evidence_status"] == "self_reported" for f in facts)


def test_empty_profile_is_not_manufactured_into_an_experience():
    with pytest.raises(PreparationPlanError, match="preparation_background_unsupported"):
        _profile_facts({})
