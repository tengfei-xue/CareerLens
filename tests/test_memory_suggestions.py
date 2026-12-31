from uuid import UUID

from cr_core.memory.suggestions import profile_suggestions, task_answer_suggestions
from cr_core.tenancy import WorkspaceContext

OWNER = WorkspaceContext(UUID(int=1), UUID(int=2))


def test_task_suggestions_include_only_bounded_affirmative_self_reports():
    batch = {
        "task_id": UUID(int=3),
        "run_id": UUID(int=4),
        "batch_no": 1,
        "answers_json": [
            {"question_id": "a" * 24, "status": "has_experience", "detail": " 搭建过任务恢复流程 "},
            {"question_id": "b" * 24, "status": "unsure", "detail": "不确定"},
            {"question_id": "c" * 24, "status": "has_experience", "detail": "x" * 501},
            {"question_id": "d" * 24, "status": "has_experience", "detail": "password: synthetic"},
            {"question_id": "e" * 24, "status": "has_experience", "detail": " "},
        ],
    }
    rows = list(task_answer_suggestions(OWNER, [batch]))
    assert len(rows) == 1
    assert rows[0]["statement"] == "搭建过任务恢复流程"
    assert rows[0]["source"] == "task_answer"
    assert rows[0]["task_id"] == batch["task_id"]
    assert list(task_answer_suggestions(OWNER, [batch])) == rows
    changed = {**batch, "run_id": UUID(int=5)}
    assert list(task_answer_suggestions(OWNER, [changed]))[0]["id"] != rows[0]["id"]


def test_suggestions_keep_bounded_self_reported_profile_content():
    content = {
        "basics": {"target": " 后端工程师 ", "city": "杭州", "summary": "其他个人信息"},
        "work": [{"title": "服务开发", "description": "维护任务队列"}],
        "projects": [
            {"title": "恢复验证", "description": "验证检查点恢复"},
            {"title": "恢复验证", "description": "验证检查点恢复"},
            {"title": "超长经历", "description": "x" * 501},
        ],
        "learning": ["旧格式", {"title": "数据库", "description": 42}],
    }
    rows = profile_suggestions(OWNER, content)
    assert [(row["source"], row["statement"]) for row in rows] == [
        ("profile_target", "求职方向：后端工程师"),
        ("profile_work", "工作经历：服务开发。维护任务队列"),
        ("profile_project", "项目经历：恢复验证。验证检查点恢复"),
    ]
    assert profile_suggestions(OWNER, content) == rows
    other = WorkspaceContext(OWNER.workspace_id, UUID(int=3))
    assert {row["id"] for row in profile_suggestions(other, content)}.isdisjoint(
        row["id"] for row in rows
    )


def test_suggestions_bound_count_and_handle_missing_profile():
    assert profile_suggestions(OWNER, None) == []
    assert profile_suggestions(OWNER, {"basics": {"target": False}, "work": {}}) == []
    rows = profile_suggestions(
        OWNER,
        {"work": [{"title": str(index), "description": "完成项目复盘"} for index in range(30)]},
    )
    assert len(rows) == 8
    assert rows[-1]["statement"] == "工作经历：7。完成项目复盘"


def test_learning_suggestion_does_not_repeat_the_header_line():
    content = {
        "learning": [
            {
                "title": "河南科技学院-数据科学与大数据技术",
                "organization": "",
                "period": "2024.09 - 2028.07",
                "description": "河南科技学院-数据科学与大数据技术 2024.09 - 2028.07\n专业前 5%。",
            }
        ]
    }
    rows = profile_suggestions(OWNER, content)
    assert [row["statement"] for row in rows] == [
        "学习经历：数据科学与大数据技术（河南科技学院）。专业前 5%。"
    ]


def test_learning_suggestion_splits_a_legacy_cjk_school_and_major():
    content = {
        "learning": [
            {
                "title": "河南科技学院-数据科学与大数据技术",
                "organization": "",
                "description": "专业前 5%。",
            }
        ]
    }
    assert [row["statement"] for row in profile_suggestions(OWNER, content)] == [
        "学习经历：数据科学与大数据技术（河南科技学院）。专业前 5%。"
    ]


def test_description_repeat_is_removed_for_any_entry_kind():
    content = {
        "work": [
            {"title": "后端工程师", "description": "后端工程师 2021-03 至 2024-08\n维护订单服务。"}
        ]
    }
    assert profile_suggestions(OWNER, content)[0]["statement"] == (
        "工作经历：后端工程师。维护订单服务。"
    )


def test_learning_suggestion_drops_header_written_with_structured_fields():
    content = {
        "learning": [
            {
                "title": "软件工程 本科",
                "organization": "杭州电子科技大学",
                "period": "2016.09-2020.06",
                "description": "杭州电子科技大学-软件工程 2016.09-2020.06 本科",
            }
        ]
    }
    assert [row["statement"] for row in profile_suggestions(OWNER, content)] == [
        "学习经历：软件工程 本科（杭州电子科技大学）"
    ]


def test_learning_suggestion_keeps_extra_description_lines():
    content = {
        "learning": [
            {
                "title": "软件工程 本科",
                "organization": "杭州电子科技大学",
                "period": "2016.09-2020.06",
                "description": "杭州电子科技大学-软件工程 2016.09-2020.06 本科\n专业前 5%。",
            }
        ]
    }
    assert [row["statement"] for row in profile_suggestions(OWNER, content)] == [
        "学习经历：软件工程 本科（杭州电子科技大学）。专业前 5%。"
    ]
