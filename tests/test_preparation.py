from contextlib import contextmanager
from uuid import UUID

import cr_core.preparation as preparation
from cr_core.preparation import (
    compare_role_to_profile,
    focus_requirement_sha256s,
    requirement_sha256,
)


def test_comparison_is_deterministic_and_does_not_infer_missing_skills():
    profile = {
        "revision": 3,
        "content_sha256": "a" * 64,
        "content": {
            "basics": {"summary": "熟悉 Python 服务端开发"},
            "work": [
                {
                    "id": "work-1",
                    "title": "平台工程师",
                    "description": "使用 Python 开发服务，维护 PostgreSQL 数据库",
                }
            ],
            "projects": [],
            "learning": [],
        },
    }
    role = {
        "id": "role-1",
        "revision": 2,
        "content_sha256": "b" * 64,
        "description": "熟悉 Python 服务端开发\n具备 Kubernetes 集群运维经验",
    }

    result = compare_role_to_profile(profile, role)

    assert result == compare_role_to_profile(profile, role)
    assert result["profile_revision"] == 3
    assert result["role_revision"] == 2
    assert result["requirements"][0]["status"] == "related_background"
    assert result["requirements"][0]["profile_entries"] == [
        {"id": "basics.summary", "title": "职业概况"},
        {"id": "work-1", "title": "平台工程师"},
    ]
    assert result["requirements"][1]["status"] == "not_mentioned"
    assert result["interpretation"] == "not_mentioned_means_unknown"


def test_comparison_digest_changes_with_either_saved_version():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {"id": "role-1", "revision": 1, "content_sha256": "b" * 64, "description": "Python"}
    original = compare_role_to_profile(profile, role)
    changed_profile = {**profile, "revision": 2, "content_sha256": "c" * 64}
    changed_role = {**role, "revision": 2, "content_sha256": "d" * 64}

    assert (
        compare_role_to_profile(changed_profile, role)["comparison_sha256"]
        != original["comparison_sha256"]
    )
    assert (
        compare_role_to_profile(profile, changed_role)["comparison_sha256"]
        != original["comparison_sha256"]
    )


def test_comparison_skips_explicit_company_and_benefit_sections():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": (
            "公司介绍\n我们为全球企业提供物流服务\n福利待遇\n提供免费午餐和健身房\n"
            "岗位职责\n- 设计可靠的 API\n任职要求\n- 熟悉 Python 后端开发"
        ),
    }

    result = compare_role_to_profile(profile, role)

    assert [item["text"] for item in result["requirements"]] == [
        "设计可靠的 API",
        "熟悉 Python 后端开发",
    ]


def test_comparison_keeps_unstructured_role_text_compatible():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": "负责 Python 服务开发\n支持团队代码评审",
    }

    result = compare_role_to_profile(profile, role)

    assert [item["text"] for item in result["requirements"]] == [
        "负责 Python 服务开发",
        "支持团队代码评审",
    ]


def test_comparison_skips_english_company_and_benefit_sections():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": (
            "About the Company\nWe build logistics software for global teams.\n"
            "Responsibilities\n- Design reliable APIs.\nBenefits\n- Free lunch and gym.\n"
            "Requirements\n- Python backend experience."
        ),
    }

    result = compare_role_to_profile(profile, role)

    assert [item["text"] for item in result["requirements"]] == [
        "Design reliable APIs.",
        "Python backend experience.",
    ]


def test_comparison_matches_explicit_common_skill_aliases():
    profile = {
        "revision": 1,
        "content_sha256": "a" * 64,
        "content": {
            "work": [
                {
                    "id": "work-1",
                    "title": "平台工程师",
                    "description": "使用 K8s 部署 Postgres 服务，并编写 JS 工具。",
                }
            ],
        },
    }
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": "负责 Kubernetes 集群管理\n熟悉 PostgreSQL 数据库\n使用 JavaScript",
    }

    result = compare_role_to_profile(profile, role)

    assert [item["status"] for item in result["requirements"]] == [
        "related_background",
        "related_background",
        "related_background",
    ]
    assert all(
        item["profile_entries"] == [{"id": "work-1", "title": "平台工程师"}]
        for item in result["requirements"]
    )


def test_comparison_does_not_match_javascript_as_java():
    profile = {
        "revision": 1,
        "content_sha256": "a" * 64,
        "content": {
            "work": [{"id": "work-1", "title": "前端工程师", "description": "熟悉 JavaScript"}]
        },
    }
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": "熟悉 Java 开发",
    }

    result = compare_role_to_profile(profile, role)

    assert result["requirements"][0]["status"] == "not_mentioned"


def test_comparison_distinguishes_skills_within_one_requirement():
    profile = {
        "revision": 1,
        "content_sha256": "a" * 64,
        "content": {
            "work": [{"id": "work-1", "title": "平台工程师", "description": "使用 K8s 部署服务"}],
        },
    }
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": "熟悉 Kubernetes 和 Redis，以及 K8s 集群部署",
    }

    requirement = compare_role_to_profile(profile, role)["requirements"][0]

    assert requirement["skill_coverage"] == [
        {"name": "Kubernetes", "mentioned": True},
        {"name": "Redis", "mentioned": False},
    ]
    assert requirement["profile_entries"] == [{"id": "work-1", "title": "平台工程师"}]


def test_focus_requirement_hashes_use_current_comparison_without_claiming_ability():
    profile = {
        "revision": 2,
        "content_sha256": "a" * 64,
        "content": {
            "basics": {"summary": "Python"},
            "work": [],
            "projects": [],
            "learning": [],
        },
    }
    role = {
        "id": UUID(int=1),
        "revision": 3,
        "content_sha256": "b" * 64,
        "description": "Python 开发\nKubernetes 运维",
        "title": "Platform Engineer",
    }
    comparison = compare_role_to_profile(profile, role)

    assert focus_requirement_sha256s(comparison) == (requirement_sha256("Kubernetes 运维"),)


def test_detailed_comparison_maps_deduped_requirements_to_first_original_line():
    profile = {
        "revision": 2,
        "content_sha256": "a" * 64,
        "content": {
            "work": [
                {
                    "id": "work-1",
                    "title": "平台工程师",
                    "description": "使用 Python 和 FastAPI 维护平台服务，并负责自动化测试。",
                }
            ]
        },
    }
    role = {
        "id": "role-1",
        "revision": 3,
        "content_sha256": "b" * 64,
        "description": (
            "公司介绍\n"
            "我们为企业和开发者提供基础软件服务\n"
            "任职要求\n"
            "  - 必须熟悉 Python\n"
            "- 熟悉 FastAPI 优先\n"
            "  具备 Kubernetes 运维经验\n"
            "必须熟悉 Python\n"
        ),
    }

    legacy = compare_role_to_profile(profile, role)
    detailed = compare_role_to_profile(profile, role, include_details=True)

    assert "source_line" not in legacy["requirements"][0]
    assert "excerpt" not in legacy["requirements"][0]["profile_entries"][0]
    assert [item["line"] for item in detailed["requirements"]] == [1, 2, 3]
    assert [item["source_line"] for item in detailed["requirements"]] == [4, 5, 6]
    assert [item["source_text"] for item in detailed["requirements"]] == [
        "  - 必须熟悉 Python",
        "- 熟悉 FastAPI 优先",
        "  具备 Kubernetes 运维经验",
    ]
    assert [item["priority"] for item in detailed["requirements"]] == [
        "required",
        "preferred",
        "unspecified",
    ]
    assert detailed["requirements"][0]["profile_entries"] == [
        {
            "id": "work-1",
            "title": "平台工程师",
            "excerpt": "使用 Python 和 FastAPI 维护平台服务，并负责自动化测试。",
        }
    ]
    assert detailed["comparison_sha256"] == legacy["comparison_sha256"]


def test_detailed_source_lines_match_python_splitlines_for_cr_only_text():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": "Must Have\rPython\rPreferred\rGo",
    }

    requirements = compare_role_to_profile(profile, role, include_details=True)["requirements"]

    assert [item["source_line"] for item in requirements] == [1, 2, 3, 4]
    assert [item["source_text"] for item in requirements] == [
        "Must Have",
        "Python",
        "Preferred",
        "Go",
    ]
    assert [item["priority"] for item in requirements] == [
        "required",
        "required",
        "preferred",
        "preferred",
    ]


def test_detailed_priority_only_uses_explicit_section_or_language():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    structured = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": ("任职要求\n- 维护技术文档\n- Kubernetes 经验优先\n- 必须了解 PostgreSQL\n"),
    }
    unstructured = {
        "id": "role-2",
        "revision": 1,
        "content_sha256": "c" * 64,
        "description": "支持团队文档建设",
    }

    assert [
        item["priority"]
        for item in compare_role_to_profile(profile, structured, include_details=True)[
            "requirements"
        ]
    ] == ["unspecified", "preferred", "required"]
    assert (
        compare_role_to_profile(profile, unstructured, include_details=True)["requirements"][0][
            "priority"
        ]
        == "unspecified"
    )


def test_detailed_profile_excerpt_is_short_verbatim_saved_data():
    profile_text = "使用 Python 开发服务。" + "负责稳定性和可观测性建设。" * 30
    profile = {
        "revision": 1,
        "content_sha256": "a" * 64,
        "content": {"work": [{"id": "work-1", "title": "平台工程师", "description": profile_text}]},
    }
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": "必须熟悉 Python",
    }

    entry = compare_role_to_profile(profile, role, include_details=True)["requirements"][0][
        "profile_entries"
    ][0]

    assert entry["excerpt"] in profile_text
    assert len(entry["excerpt"]) <= 160


def test_responsibility_and_generic_requirement_headings_do_not_imply_priority():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    roles = [
        {
            "id": "role-1",
            "revision": 1,
            "content_sha256": "b" * 64,
            "description": "岗位职责\n负责平台服务稳定性\n参与代码评审",
        },
        {
            "id": "role-2",
            "revision": 1,
            "content_sha256": "c" * 64,
            "description": "岗位要求\n熟悉 Python\nRequirements\n维护技术文档",
        },
    ]

    for role in roles:
        requirements = compare_role_to_profile(profile, role, include_details=True)["requirements"]
        assert [item["priority"] for item in requirements] == [
            "unspecified",
            "unspecified",
        ]


def test_explicit_priority_handles_negation_and_mixed_clauses_conservatively():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": (
            "岗位要求\n"
            "- 必须熟悉 Python\n"
            "- Kubernetes 经验优先\n"
            "- Rust is not required\n"
            "- 不要求掌握 Scala\n"
            "- Go 为非必须项\n"
            "- Python is required and Go is preferred\n"
            "- Java is preferred but not required\n"
        ),
    }

    requirements = compare_role_to_profile(profile, role, include_details=True)["requirements"]

    assert [item["priority"] for item in requirements] == [
        "required",
        "preferred",
        "unspecified",
        "unspecified",
        "unspecified",
        "unspecified",
        "unspecified",
    ]


def test_explicit_priority_headings_preserve_legacy_rows_and_digest():
    profile = {"revision": 1, "content_sha256": "a" * 64, "content": {}}
    role = {
        "id": "role-1",
        "revision": 1,
        "content_sha256": "b" * 64,
        "description": (
            "Must Have\n"
            "- Python\n"
            "Preferred Qualifications\n"
            "- Go\n"
            "Minimum Requirements\n"
            "- PostgreSQL\n"
        ),
    }

    legacy = compare_role_to_profile(profile, role)
    detailed = compare_role_to_profile(profile, role, include_details=True)

    assert [item["line"] for item in detailed["requirements"]] == [1, 2, 3, 4, 5, 6]
    assert [item["text"] for item in detailed["requirements"]] == [
        "Must Have",
        "Python",
        "Preferred Qualifications",
        "Go",
        "Minimum Requirements",
        "PostgreSQL",
    ]
    assert [item["priority"] for item in detailed["requirements"]] == [
        "required",
        "required",
        "preferred",
        "preferred",
        "required",
        "required",
    ]
    assert detailed["comparison_sha256"] == legacy["comparison_sha256"]


def test_preparation_context_is_the_only_entrypoint_that_enables_details(monkeypatch):
    profile = {
        "revision": 2,
        "content_sha256": "a" * 64,
        "content": {
            "work": [
                {
                    "id": "work-1",
                    "title": "平台工程师",
                    "description": "使用 Python 维护平台服务。",
                }
            ]
        },
    }
    role = {
        "id": "role-1",
        "revision": 3,
        "content_sha256": "b" * 64,
        "description": "Must Have\nPython",
    }

    @contextmanager
    def session(*args, **kwargs):
        yield object()

    from cr_core import requirement_decisions

    monkeypatch.setattr(preparation, "workspace_session", session)
    monkeypatch.setattr(
        requirement_decisions,
        "decision_overlay",
        lambda _session, _identity, _comparison: {"items": [], "sha256": "a" * 64},
    )
    monkeypatch.setattr(
        preparation,
        "load_current_role_profile",
        lambda _session, _identity, _role_id: (
            role,
            profile,
        ),
    )

    context = preparation.get_role_preparation_context(object(), object(), UUID(int=1))

    assert context["comparison"]["requirements"][1]["source_line"] == 2
    assert context["comparison"]["requirements"][1]["profile_entries"][0]["excerpt"] == (
        "使用 Python 维护平台服务。"
    )
