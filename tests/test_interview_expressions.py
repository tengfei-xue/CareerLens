"""Interview practice outlines use only confirmed context and original text."""

import pytest
from cr_core.research.interview_expressions import build_interview_expressions
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.user_questions import UserAnswer


def focus():
    return (
        PreparationFocus(
            line=2,
            role_requirement="Python 数据管道",
            status="related_background",
            related_background=[{"id": "p2", "title": "数据管道"}],
        ),
        PreparationFocus(
            line=4,
            role_requirement="跨团队协作",
            status="not_mentioned",
            related_background=[],
        ),
    )


def test_outlines_prefer_linked_project_and_keep_answers_as_user_text():
    result = build_interview_expressions(
        "数据工程师",
        focus(),
        {
            "basics": {"summary": "从事 Python 数据开发", "email": "excluded@example.test"},
            "projects": [
                {"id": "p1", "title": "无关项目", "description": "图形库"},
                {"id": "p2", "title": "数据管道", "description": "搭建清洗任务\n增加数据校验"},
            ],
        },
        {4: UserAnswer(question_id="a" * 24, status="has_experience", detail="与数据组商定接口")},
    )
    assert result["role_title"] == "数据工程师"
    intro, project, answer = result["outlines"]
    assert [item["kind"] for item in result["outlines"]] == [
        "self_introduction",
        "project_story",
        "behavioral_answer",
    ]
    assert intro["source"]["excerpt"] == "从事 Python 数据开发"
    assert project["source"] == {
        "origin": "profile",
        "label": "数据管道",
        "excerpt": "搭建清洗任务\n增加数据校验",
    }
    assert answer["requirement"] == {"line": 4, "text": "跨团队协作"}
    assert answer["source"]["origin"] == "answer"
    assert answer["source"]["excerpt"] == "与数据组商定接口"
    assert "excluded@example.test" not in str(result)


@pytest.mark.parametrize("status", ["no_experience", "unsure", "skipped"])
def test_no_confirmed_example_leaves_project_and_behavioral_source_empty(status):
    result = build_interview_expressions(
        "数据工程师",
        focus(),
        {"learning": [{"title": "课程", "description": "学习数据建模"}]},
        {
            4: UserAnswer(
                question_id="a" * 24,
                status=status,
                detail="" if status == "skipped" else "尚未确认",
            )
        },
    )
    intro, project, answer = result["outlines"]
    assert intro["source"]["excerpt"] == "学习数据建模"
    assert "source" not in project and "source" not in answer
    assert answer["requirement"] == {"line": 2, "text": "Python 数据管道"}
    assert all(item["prompts"] for item in result["outlines"])


def test_excerpts_are_bounded_without_rewriting_personal_details():
    original = "用户原文" * 200
    result = build_interview_expressions(
        "数据工程师", focus(), {"basics": {"summary": original}}, {}
    )
    assert result["outlines"][0]["source"]["excerpt"] == original[:500]
