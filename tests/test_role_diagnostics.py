"""Standard dimensions, evidence snippets and cross-role aggregation."""

from uuid import uuid4

import pytest
from cr_core.preparation import requirement_sha256
from cr_core.requirement_dimensions import (
    classify_dimension,
    is_constraint_requirement,
    is_soft_skill_requirement,
)
from cr_core.role_diagnostics import aggregate_comparisons
from test_api import local_headers as local_headers
from test_database import db as db


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("熟悉 LangGraph 与 RAG 检索增强", "ai"),
        ("使用 Kafka 做异步削峰", "mq"),
        ("熟悉 PostgreSQL 索引优化", "db"),
        ("具备分布式高可用经验", "dist"),
        ("熟悉 Linux 性能排查与压测", "sys"),
        ("精通 Python 后端开发", "backend"),
        ("2027届本科及以上学历", "other"),
        ("具备良好的沟通能力和团队协作精神", "other"),
    ],
)
def test_requirement_dimensions_are_standard_and_never_guess_ability(text, expected):
    assert classify_dimension(text) == expected


def test_soft_skill_boilerplate_is_flagged_and_technical_requirements_are_not():
    assert is_soft_skill_requirement("具备良好的沟通能力和团队协作精神")
    assert is_soft_skill_requirement("责任心强")
    assert not is_soft_skill_requirement("熟悉 Java 并具备良好的沟通能力")
    assert not is_soft_skill_requirement("2027届本科及以上学历")
    assert is_constraint_requirement("2027届本科及以上学历", "other")
    assert not is_constraint_requirement("熟悉 Python 后端开发", "backend")


def _requirement(
    text, *, status, dimension, soft=False, constraint=False, line=1, suggestion=None, snippet=None
):
    return {
        "line": line,
        "text": text,
        "status": status,
        "dimension": dimension,
        "dimension_label": dimension,
        "soft_skill": soft,
        "constraint": constraint,
        "evidence_snippet": snippet,
        "prep_suggestion": suggestion,
    }


def test_cross_role_aggregate_counts_dimensions_and_dedupes_gaps():
    role_a = {"id": uuid4(), "title": "后端工程师", "company": "甲公司"}
    role_b = {"id": uuid4(), "title": "AI 工程师", "company": "乙公司"}
    rows = [
        (
            role_a,
            [
                _requirement(
                    "熟悉 Python 后端开发", status="related_background", dimension="backend"
                ),
                _requirement(
                    "熟悉 Kafka 异步削峰",
                    status="not_mentioned",
                    dimension="mq",
                    suggestion="补齐 Kafka",
                ),
                _requirement(
                    "具备良好的沟通能力", status="not_mentioned", dimension="other", soft=True
                ),
            ],
        ),
        (
            role_b,
            [
                _requirement(
                    "熟悉 Kafka 异步削峰", status="related_background", dimension="mq", line=2
                ),
                _requirement(
                    "熟悉 LangGraph",
                    status="not_mentioned",
                    dimension="ai",
                    suggestion="学 LangGraph",
                ),
            ],
        ),
    ]
    result = aggregate_comparisons(rows)
    by_id = {item["id"]: item for item in result["dimensions"]}
    assert by_id["backend"]["requirement_count"] == 1
    assert by_id["backend"]["my_score"] == 100
    assert by_id["mq"]["requirement_count"] == 2
    assert by_id["mq"]["my_score"] == 50
    assert by_id["mq"]["role_count"] == 2
    assert by_id["mq"]["avg_requirement"] == 100
    # Soft-skill boilerplate never enters any bucket or the gap list.
    assert by_id["other"]["requirement_count"] == 0
    assert [gap["text"] for gap in result["gaps"]] == ["熟悉 Kafka 异步削峰", "熟悉 LangGraph"]
    kafka = result["gaps"][0]
    assert kafka["role_ids"] == [str(role_a["id"])]  # role_b has it covered
    assert kafka["prep_suggestion"] == "补齐 Kafka"
    assert result["kpis"]["hits"] == 2 and result["kpis"]["total"] == 4
    assert result["kpis"]["coverage"] == 50
    assert len(result["roles"]) == 2


def test_aggregate_endpoint_reads_saved_profile_and_roles(db, local_headers, authenticate_as):
    from cr_api.main import create_app
    from fastapi.testclient import TestClient
    from test_api import research_settings
    from test_profile import new_identity, profile_request

    owner = new_identity(db)
    authenticate_as(owner)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    role_id = uuid4()
    profile_body = profile_request(
        0,
        content={
            "basics": {"summary": "使用 Python 构建后端服务，负责 PostgreSQL 索引优化"},
            "work": [],
            "projects": [],
            "learning": [],
        },
    ).model_dump(mode="json")
    role_body = {
        "role_id": str(role_id),
        "request_id": str(uuid4()),
        "expected_revision": 0,
        "title": "Python 工程师",
        "description": "熟悉 Python 后端开发\n熟悉 Kafka 异步削峰\n2027届本科及以上学历",
        "source_kind": "manual",
    }
    with TestClient(create_app(settings)) as client:
        assert (
            client.put("/v1/profile", json=profile_body, headers=local_headers).status_code == 200
        )
        assert (
            client.put(f"/v1/roles/{role_id}", json=role_body, headers=local_headers).status_code
            == 200
        )
        comparison = client.get(
            f"/v1/roles/{role_id}/profile-comparison", headers=local_headers
        ).json()
        first = comparison["requirements"][0]
        assert first["dimension"] == "backend"
        assert first["evidence_snippet"].startswith("使用 Python")
        assert first["prep_suggestion"].startswith("整理关联经历")
        gap = comparison["requirements"][1]
        assert gap["dimension"] == "mq" and gap["soft_skill"] is False
        assert gap["evidence_snippet"] is None
        assert gap["prep_suggestion"].startswith("个人背景尚未提到此项")
        degree = comparison["requirements"][2]
        assert degree["dimension"] == "other"
        assert degree["constraint"] is True
        aggregate = client.get("/v1/diagnostics/aggregate", headers=local_headers)
        assert aggregate.status_code == 200
        data = aggregate.json()
        assert data["schema_version"] == "role-diagnostic-aggregate-v1"
        assert data["role_count"] == 1
        by_id = {item["id"]: item for item in data["dimensions"]}
        assert by_id["backend"]["requirement_count"] == 1
        assert [gap["text"] for gap in data["gaps"]] == ["熟悉 Kafka 异步削峰"]
        assert data["profile_revision"] == 1
        assert "requirements" not in data["roles"][0]
        detailed = client.get(
            "/v1/diagnostics/aggregate?include_requirements=true", headers=local_headers
        ).json()
        assert detailed["kpis"] == data["kpis"]
        assert detailed["roles"][0]["role_revision"] == comparison["role_revision"]
        assert detailed["roles"][0]["requirements"] == [
            {**row, "requirement_sha256": requirement_sha256(row["text"])}
            for row in comparison["requirements"]
        ]
