"""Offline preparation output contracts; no database or paid provider calls."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest
from cr_core.research.generation import (
    GenerationConfig,
    GenerationError,
    PreparedReport,
    decode_report,
    report_tool_schema,
)
from cr_core.research.model_preparation import (
    ModelPreparationReport,
    preparation_input,
    preparation_report_draft,
    text_supports_requirement,
)
from cr_core.research.planning import PreparationBinding
from cr_core.research.preparation_context import PreparationContext
from cr_core.research.preparation_report import PreparationFocus, PreparationReport
from pydantic import ValidationError
from test_report_generation import encoded, envelope
from test_research_graph import reference


def setup():
    ref = reference("Redis transactions have no rollback.")
    context = PreparationContext(
        PreparationBinding(
            retrieval_strategy="published-keyword-v1",
            draft_id=uuid4(),
            draft_digest="a" * 64,
            role_id=uuid4(),
            role_revision=1,
            profile_version_id=uuid4(),
            profile_revision=1,
            deliverables=["gap_report", "skill_recommendations", "interview_checklist"],
            time_budget_seconds=1200,
            source_version_ids=[ref.source_version_id],
        ),
        (
            PreparationFocus(
                line=1,
                role_requirement="Redis transactions",
                status="related_background",
                related_background=[
                    {
                        "id": "private-profile-id",
                        "title": "Cache project",
                        "excerpt": "优化缓存事务失败补偿，接口 P99 从 680ms 降到 210ms。",
                    }
                ],
            ),
            PreparationFocus(
                line=2,
                role_requirement="PostgreSQL locks",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    result = {
        "claims": [],
        "unknowns": ["Personal mastery cannot be determined."],
        "overview": {
            "verdict": "工程底子够硬，重点守住缓存一致性与事务边界",
            "summary": "你的缓存项目与数据库经历和岗位高度重合，把事务回滚边界和锁等待取舍讲顺，一面会很稳。",
            "strengths": ["用真实缓存项目讲清事务失败场景"],
            "risks": ["Redis 事务回滚边界容易被连续追问"],
        },
        "focus_points": [
            {
                "key": "cache-tx",
                "category": "事务边界",
                "short_title": "Redis 事务回滚与锁等待",
                "requirement_lines": [item.line for item in context.focus],
                "action_steps": [
                    "整理 Redis 事务失败场景，写出一页对照表说明回滚边界。",
                    "复现一个失败命令，记录 MULTI/EXEC 的实际返回与存储变化。",
                ],
                "follow_ups": [
                    {
                        "question": "Redis 事务里一条命令失败会整体回滚吗？",
                        "answer_outline": [
                            "先答不会整体回滚。",
                            "再讲 MULTI/EXEC 只保证排队执行，运行时错误不会撤销已执行命令。",
                            "结合扣减库存失败场景说明补偿或 Lua 方案。",
                        ],
                        "rubric": "说清排队与回滚边界，并给出失败后的补偿思路。",
                    },
                    {
                        "question": "什么场景会选 Lua 脚本而不是 WATCH？",
                        "answer_outline": [
                            "先答需要原子读改写时选 Lua。",
                            "再比较 WATCH 冲突重试成本与 Lua 阻塞风险。",
                            "结合库存扣减说明脚本要保持短小。",
                        ],
                        "rubric": "能比较原子性、重试成本与阻塞风险。",
                    },
                ],
                "evidence_ids": [],
            }
        ],
        "suggested_actions": [
            {
                "focus_key": "cache-tx",
                "title": "复现 Redis 事务部分失败场景",
                "kind": "interview_practice",
                "estimated_minutes": 20,
            }
        ],
        "sections": [
            {
                "kind": kind,
                "items": [
                    {"requirement_line": 1, "actions": [action], "evidence_ids": ["e1"]},
                    {
                        "requirement_line": 2,
                        "actions": [
                            "Reproduce a two-session lock wait; explain how to inspect it."
                        ],
                        "evidence_ids": [],
                    },
                ],
            }
            for kind, action in zip(
                context.binding.deliverables,
                [
                    "Use your cache project to explain why a failed Redis transaction does not roll back.",
                    "Run MULTI/EXEC with a failing command; compare expected and actual stored values.",
                    "Rehearse: when would you choose a Lua script over MULTI/EXEC? Explain failure behavior.",
                ],
                strict=True,
            )
        ],
    }
    for section in result["sections"]:
        for item in section["items"]:
            item["short_title"] = "Redis 事务回滚边界"
            item["category"] = "事务边界"
        if section["kind"] == "interview_checklist":
            for item in section["items"]:
                item["answer_outline"] = [
                    "先明确这条要求对应的实际处理目标。",
                    "再结合真实经历或练习说明技术选择与结果。",
                    "最后补充适用边界和验证方式。",
                ]
    return context, PreparedReport("Interview preparation", (ref,), b""), result


def draft(context, prepared, result, restore=None):
    points = result.get("focus_points", [])
    if len(points) == 1 and points[0].get("key") == "cache-tx":
        points[0]["requirement_lines"] = [item.line for item in context.focus]
    for section in result["sections"]:
        for item in section["items"]:
            item.setdefault("short_title", "Redis 事务回滚边界")
            item.setdefault("category", "事务边界")
            if section["kind"] == "interview_checklist" and not item.get("answer_outline"):
                item["answer_outline"] = [
                    "先明确这条要求对应的实际处理目标。",
                    "再结合真实经历或练习说明技术选择与结果。",
                    "最后补充适用边界和验证方式。",
                ]
    model = decode_report(
        encoded(envelope(result)), GenerationConfig(), report_type=ModelPreparationReport
    )
    return preparation_report_draft(
        prepared,
        model,
        context,
        restore or (lambda ref: ref.text),
        adapter="deepseek-strict-profile-report-v2",
    )


def test_input_has_choices_and_background_without_private_identifiers():
    context, _, _ = setup()
    value = preparation_input(context)
    assert value["deliverables"] == context.binding.deliverables
    assert value["requirements"][0]["related_background"] == ["Cache project"]
    assert value["requirements"][0]["background_excerpts"] == [
        {
            "title": "Cache project",
            "excerpt": "优化缓存事务失败补偿，接口 P99 从 680ms 降到 210ms。",
        }
    ]
    assert value["time_budget_seconds"] == 1200
    serialized = json.dumps(value)
    assert "private-profile-id" not in serialized
    assert str(context.binding.draft_id) not in serialized
    schema = report_tool_schema(report_type=ModelPreparationReport)
    assert set(schema["required"]) == {
        "claims",
        "unknowns",
        "overview",
        "focus_points",
        "suggested_actions",
        "sections",
    }
    assert "$ref" not in json.dumps(schema)
    assert schema["additionalProperties"] is False


def test_preparation_sections_are_valid_output_without_claims_or_unknowns():
    context, prepared, result = setup()
    result["unknowns"] = []

    report = draft(context, prepared, result)

    assert len(report.claims) == 1
    assert report.claims[0].text == prepared.references[0].text
    assert report.body["unknowns"] == []
    assert len(report.body["preparation"]["sections"]) == len(context.binding.deliverables)


def test_model_preparation_persists_overview_focus_points_and_followups():
    context, prepared, result = setup()
    result["overview"] = {
        "verdict": "工程底子够硬，重点守住缓存与事务边界",
        "summary": "你的缓存项目与数据库经历和岗位高度重合，把事务回滚边界和锁等待取舍讲顺，一面会很稳。",
        "strengths": ["用真实缓存项目讲清事务失败场景"],
        "risks": ["Redis 事务回滚边界容易被连续追问"],
    }
    for section in result["sections"]:
        for item in section["items"]:
            item["short_title"] = "Redis 事务回滚边界"
            item["category"] = "事务边界"
    result["focus_points"] = [
        {
            "key": "cache-tx",
            "category": "事务边界",
            "short_title": "Redis 事务回滚与锁等待",
            "requirement_lines": [1, 2],
            "action_steps": [
                "整理 Redis 事务失败场景，写出一页对照表说明回滚边界。",
                "复现一个失败命令，记录 MULTI/EXEC 的实际返回与存储变化。",
            ],
            "follow_ups": [
                {
                    "question": "Redis 事务里一条命令失败会整体回滚吗？",
                    "answer_outline": [
                        "先答不会整体回滚。",
                        "再讲 MULTI/EXEC 只保证排队执行，运行时错误不会撤销已执行命令。",
                        "结合扣减库存失败场景说明补偿或 Lua 方案。",
                    ],
                    "rubric": "说清排队与回滚边界，并给出失败后的补偿思路。",
                },
                {
                    "question": "什么场景会选 Lua 脚本而不是 WATCH？",
                    "answer_outline": [
                        "先答需要原子读改写时选 Lua。",
                        "再比较 WATCH 冲突重试成本与 Lua 阻塞风险。",
                        "结合库存扣减说明脚本要保持短小。",
                    ],
                    "rubric": "能比较原子性、重试成本与阻塞风险。",
                },
            ],
            "evidence_ids": ["e1"],
        }
    ]
    result["suggested_actions"] = [
        {
            "focus_key": "cache-tx",
            "title": "复现 Redis 事务部分失败场景",
            "kind": "interview_practice",
            "estimated_minutes": 20,
        }
    ]

    report = draft(context, prepared, result)
    preparation = report.body["preparation"]

    assert preparation["overview"]["verdict"] == "工程底子够硬，重点守住缓存与事务边界"
    point = preparation["focus_points"][0]
    assert point["category"] == "事务边界"
    assert point["short_title"] == "Redis 事务回滚与锁等待"
    assert point["requirement_lines"] == [1, 2]
    assert point["follow_ups"][0]["answer_outline"][0] == "先答不会整体回滚。"
    assert point["follow_ups"][0]["rubric"] == "说清排队与回滚边界，并给出失败后的补偿思路。"
    assert preparation["suggested_actions"][0] == {
        "focus_key": "cache-tx",
        "title": "复现 Redis 事务部分失败场景",
        "kind": "interview_practice",
        "estimated_minutes": 20,
    }
    assert preparation["sections"][0]["items"][0]["short_title"] == "Redis 事务回滚边界"
    assert preparation["sections"][0]["items"][0]["category"] == "事务边界"
    assert "answer_outline" not in preparation["sections"][0]["items"][0]
    assert len(preparation["sections"][-1]["items"][0]["answer_outline"]) == 3


def test_focus_points_may_aggregate_without_covering_generic_requirements():
    context, prepared, result = setup()
    result["focus_points"][0]["requirement_lines"] = [1]
    model = decode_report(
        encoded(envelope(result)), GenerationConfig(), report_type=ModelPreparationReport
    )

    report = preparation_report_draft(
        prepared,
        model,
        context,
        lambda ref: ref.text,
        adapter="deepseek-strict-profile-report-v2",
    )

    assert report.body["preparation"]["focus_points"][0]["requirement_lines"] == [1]
    assert all(
        [item["requirement_line"] for item in section["items"]] == [1, 2]
        for section in report.body["preparation"]["sections"]
    )


def test_focus_point_citations_only_reference_published_claims():
    context, prepared, result = setup()
    unrelated = reference("Cooking recipes use fresh basil.").model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    prepared = PreparedReport(prepared.goal, (prepared.references[0], unrelated), b"")
    for section in result["sections"]:
        for item in section["items"]:
            item["evidence_ids"] = ["e2"]
    result["focus_points"][0]["evidence_ids"] = ["e1"]

    report = draft(context, prepared, result)

    assert report.body["claims"] == []
    point = report.body["preparation"]["focus_points"][0]
    assert point["citation_ids"] == []
    assert point["material_status"] == "not_found"


def test_empty_preparation_output_is_still_rejected():
    context, prepared, result = setup()
    result["unknowns"] = []
    result["sections"] = []

    with pytest.raises(GenerationError, match="model_output_rejected") as error:
        draft(context, prepared, result)
    assert error.value.safe_failure_stage == "report_schema"


def decode_with_evidence_ids(value):
    context, prepared, result = setup()
    extra = reference("PostgreSQL lock waits need a two-session reproduction to observe.")
    extra = extra.model_copy(update={"source_version_id": prepared.references[0].source_version_id})
    prepared = PreparedReport(prepared.goal, (prepared.references[0], extra), prepared.payload)
    result["sections"][0]["items"][0]["evidence_ids"] = value
    model = decode_report(
        encoded(envelope(result)), GenerationConfig(), report_type=ModelPreparationReport
    )
    return draft(context, prepared, result), model


def test_integer_evidence_references_are_normalized_before_validation():
    report, model = decode_with_evidence_ids([1, 2])
    assert model.sections[0].items[0].evidence_ids == ["e1", "e2"]
    assert report.body["preparation"]["sections"][0]["items"][0]["material_status"] == (
        "model_referenced"
    )


def test_numeric_string_and_object_evidence_references_are_normalized():
    for value, expected in (
        (["1"], ["e1"]),
        ([1.0], ["e1"]),
        ([{"evidence_id": "e1"}], ["e1"]),
        ([{"evidence_id": 1}], ["e1"]),
        (["[e1]"], ["e1"]),
        (["{e1}"], ["e1"]),
        ([{"evidence_ids": ["e1"]}], ["e1"]),
    ):
        _, model = decode_with_evidence_ids(value)
        assert model.sections[0].items[0].evidence_ids == expected


@pytest.mark.parametrize("value", [[0], [100], [-1], [1.5], [True], [None], [[1]], [{"e": "e1"}]])
def test_non_conforming_evidence_references_are_still_rejected(value):
    with pytest.raises(GenerationError, match="model_output_rejected") as error:
        decode_with_evidence_ids(value)
    assert error.value.safe_failure_stage == "report_schema"


def test_normalized_evidence_reference_must_still_exist():
    with pytest.raises(GenerationError, match="model_output_rejected") as error:
        decode_with_evidence_ids([3])
    assert error.value.safe_failure_stage == "unknown_evidence_id"


def test_omitted_evidence_ids_is_defaulted_to_an_empty_list():
    """An omitted citation list still means "no material applies".

    The system prompt tells the model to return an empty list when no provided
    evidence applies, so dropping the key is the same shape deviation, not a
    contract violation, and must not reject the whole report.
    """

    context, prepared, result = setup()
    for section in result["sections"]:
        for item in section["items"]:
            item.pop("evidence_ids")

    model = decode_report(
        encoded(envelope(result)),
        GenerationConfig(),
        report_type=ModelPreparationReport,
        shape_tolerance=True,
    )
    assert all(item.evidence_ids == [] for section in model.sections for item in section.items)

    report = preparation_report_draft(
        prepared, model, context, lambda ref: ref.text, adapter="test"
    )
    assert report.body["preparation"]["sections"]


def test_omitted_actions_is_still_rejected():
    """``actions`` requires at least one entry, so an omitted list is not an empty one."""

    context, _, result = setup()
    result["sections"][0]["items"][0].pop("actions")

    with pytest.raises(GenerationError, match="model_output_rejected") as error:
        decode_report(
            encoded(envelope(result)),
            GenerationConfig(),
            report_type=ModelPreparationReport,
            shape_tolerance=True,
        )
    assert error.value.safe_failure_stage == "report_schema"


def test_unrelated_excerpt_is_not_published_as_requirement_evidence():
    context, prepared, result = setup()
    unrelated = reference(
        "| Spring JDBC: simplify usage of NamedParameterJdbcTemplate | SPR-10256 |"
    )
    unrelated = unrelated.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    prepared = PreparedReport(prepared.goal, (prepared.references[0], unrelated), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"][0]["evidence_ids"] = ["e2"]
    report = draft(context, prepared, result)
    body = report.body["preparation"]
    assert not report.claims
    for section in body["sections"]:
        item = section["items"][0]
        assert item["citation_ids"] == []
        assert item["material_status"] == "not_found"


def test_a_document_mentioning_only_its_own_technology_does_not_support_a_requirement():
    context, prepared, result = setup()
    # A Spring sample-app README shares "spring" with this requirement and nothing
    # else; that alone used to be enough to publish it as support.
    readme = reference("Spring PetClinic sample application. Run with Spring Boot.")
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="Explain Spring IoC container and AOP proxy behavior",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": []}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


def test_a_sample_app_readme_does_not_support_a_spring_boot_requirement():
    context, prepared, result = setup()
    # "Spring Boot" tokenizes to "spring" + "boot"; before the technology-name
    # gate, "boot" counted as an independent term and this README was published
    # as evidence for a requirement that asks for actual Spring Cloud governance.
    readme = reference("Spring PetClinic sample application. Run with Spring Boot.")
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="熟练使用 Spring Boot、MyBatis，了解 Spring Cloud 微服务治理。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


def test_sample_app_readme_does_not_support_a_technology_only_requirement():
    readme = "Spring PetClinic sample application. Run with Spring Boot and PostgreSQL."

    assert not text_supports_requirement(readme, "熟悉 Java、Spring Boot 与 PostgreSQL。")
    assert text_supports_requirement(
        "Spring Boot auto-configuration binds environment properties to typed objects.",
        "熟悉 Java、Spring Boot 与 PostgreSQL。",
    )


def test_a_document_on_the_named_technology_still_supports_a_pure_name_requirement():
    context, prepared, result = setup()
    # "熟悉 Redis" names only the technology; a Redis document is the best
    # available support, so the stricter gate must not reject it.
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="熟悉 Redis",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == [str(prepared.references[0].chunk_id)]
        assert section["items"][0]["material_status"] == "model_referenced"


@pytest.mark.parametrize(
    "requirement",
    [
        "熟练使用 Spring Boot、MyBatis，了解 Spring Cloud 微服务治理。",
        "熟悉 PostgreSQL 或 MySQL，具备索引优化与慢查询治理经验。",
    ],
)
def test_real_sample_readme_excerpt_never_supports_skill_requirements(requirement):
    context, prepared, result = setup()
    # Verbatim spring-petclinic README excerpt: it names MySQL/PostgreSQL and
    # links the Spring Boot docs, but says nothing about governance or tuning.
    readme = reference(
        "A similar setup is provided for MySQL and PostgreSQL if a persistent database "
        "configuration is needed. Note that whenever the database type changes, the app "
        "needs to run with a different profile: `spring.profiles.active=mysql` for MySQL "
        "or `spring.profiles.active=postgres` for PostgreSQL. See the [Spring Boot "
        "documentation](https://docs.spring.io/spring-boot/how-to/properties-and-"
        "configuration.html#howto.properties-and-configuration.set-active-spring-profiles) "
        "for more detail on how to set the active profile."
    )
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement=requirement,
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


def test_empty_selection_fallback_also_rejects_sample_readme_excerpts():
    context, prepared, result = setup()
    # The deterministic fallback must apply the same technology-name gate as a
    # provider selection; shared technology names alone are not two real terms.
    readme = reference(
        "A similar setup is provided for MySQL and PostgreSQL if a persistent database "
        "configuration is needed. See the Spring Boot documentation for more detail."
    )
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="熟悉 PostgreSQL 或 MySQL，具备索引优化与慢查询治理经验。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": []}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


@pytest.mark.parametrize(
    "requirement",
    [
        "负责接口性能监控与优化，保障核心链路 P99 稳定。",
        "熟悉 Kafka 或 RocketMQ，理解消息可靠投递与幂等消费。",
    ],
)
def test_a_readme_directory_table_does_not_support_a_capability_requirement(requirement):
    context, prepared, result = setup()
    # Verbatim excerpt of the spring-boot-demo README index table that was
    # published for the real synthetic role: it shares only generic nouns such
    # as "接口"/"消息" with the requirement and explains no capability at all.
    readme = reference(
        "| [demo-swagger-beauty](./demo-swagger-beauty) | spring-boot 集成第三方 `swagger` "
        "美化API文档样式，用于统一管理、测试 API 接口 |\n"
        "| [demo-rbac-security](./demo-rbac-security) | spring-boot 集成 spring security "
        "完成基于RBAC权限模型的权限管理，支持自定义过滤请求 |\n"
        "| [demo-mq-rabbitmq](./demo-mq-rabbitmq) | spring-boot 集成 RabbitMQ 实现基于直接"
        "队列模式、分列模式、主题模式、延迟队列的消息发送和接收 |\n"
        "| [demo-mq-rocketmq](./demo-mq-rocketmq) | spring-boot 集成 RocketMQ，实现消息的"
        "发送和接收 |\n"
        "| [demo-mq-kafka](./demo-mq-kafka) | spring-boot 集成 kafka，实现消息的发送和接收 |"
    )
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement=requirement,
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert not report.claims


def test_a_directory_excerpt_with_sponsorship_and_license_noise_is_rejected():
    context, prepared, result = setup()
    readme = reference(
        "| [demo-dynamic-datasource](./demo-dynamic-datasource) | spring-boot 动态添加数据源、动态切换数据源 |\n"
        "| [demo-ratelimit-redis](./demo-ratelimit-redis) | spring-boot 使用 Redis + Lua 脚本实现分布式限流 |\n"
        "\n"
        "### 特别感谢\n"
        "- 感谢七牛云提供的免费云存储和 CDN 加速支持\n"
        "\n"
        "### License\n"
        "[MIT](http://opensource.org/licenses/MIT)\n"
        "Copyright (c) 2018 Yangkai.Shen"
    )
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="熟悉 Redis 或 Kafka，理解分布式限流与消息可靠投递。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


@pytest.mark.parametrize("selection", [["e1"], []])
def test_a_readme_integration_roster_does_not_support_a_capability_requirement(selection):
    context, prepared, result = setup()
    readme = reference(
        '  <a href="https://github.com/xkcoding/spring-boot-demo/network/members">'
        '<img alt="star" src="https://img.shields.io/github/forks/xkcoding/spring-boot-demo.svg'
        '?label=Fork&style=social"/></a>\n'
        "\n"
        "## 项目简介\n"
        "\n"
        "`spring boot demo` 是一个用来深度学习并实战 `spring boot` 的项目。\n"
        "\n"
        "该项目已成功集成 actuator(`监控`)、admin(`可视化监控`)、logback(`日志`)、"
        "aopLog(`通过AOP记录web请求日志`)、统一异常处理(`json级别和页面级别`)、"
        "freemarker(`模板引擎`)、thymeleaf(`模板引擎`)、JdbcTemplate(`通用JDBC操作数据库`)、"
        "JPA(`强大的ORM框架`)、mybatis(`强大的ORM框架`)、redis(`缓存`)、"
        "email(`发送各种类型邮件`)、swagger(`API接口管理测试`)、RabbitMQ(`消息队列`)、"
        "Kafka(`消息队列`)、websocket(`服务端推送监控服务器运行信息`)、"
        "MongoDB(`文档数据库`)、docker(`容器化`)。"
    )
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="建设接口性能监控与容量评估，持续优化 P99 延迟。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": selection}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


@pytest.mark.parametrize("selection", [["e1"], []])
def test_a_mixed_readme_module_listing_does_not_support_a_capability_requirement(selection):
    context, prepared, result = setup()
    readme = reference(
        "- `JustAuth`：史上最全的整合第三方登录的开源库，https://github.com/justauth/JustAuth\n"
        "- `Mica`：SpringBoot 微服务高效开发工具集，https://github.com/lets-mica/mica\n"
        "- `awesome-collector`：https://github.com/P-P-X/awesome-collector\n"
        "- `SpringBlade`：完整的线上解决方案(企业开发必备)，https://github.com/chillzhuang/SpringBlade\n"
        "- `Pig`：宇宙最强微服务认证授权脚手架(架构师必备)，https://github.com/pigxcloud/pig\n"
        "\n"
        "### 各 Module 介绍\n"
        "\n"
        "| Module 名称 | Module 介绍 |\n"
        "| --- | --- |\n"
        "| [demo-helloworld](./demo-helloworld) | spring-boot 的一个 helloworld |\n"
        "| [demo-properties](./demo-properties) | spring-boot 读取配置文件中的内容 |\n"
        "| [demo-actuator](./demo-actuator) | spring-boot 集成 actuator 用于监控启动和运行状态 |\n"
        "| [demo-admin-client](./demo-admin/admin-client) | spring-boot 集成 admin 可视化监控 |\n"
        "| [demo-logback](./demo-logback) | spring-boot 集成 logback 日志 |\n"
        "| [demo-log-aop](./demo-log-aop) | spring-boot 使用 AOP 切面记录 web 请求日志 |"
    )
    readme = readme.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="建设接口性能监控与容量评估，持续优化 P99 延迟。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (readme,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": selection}
        ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


def test_capability_prose_still_supports_a_requirement_after_the_roster_gate():
    context, prepared, result = setup()
    prose = reference(
        "接口性能监控通过 Micrometer 暴露 P99 直方图，压测后按容量评估结果调整线程池与"
        "连接池上限，优化前后 P99 从 750ms 降到 210ms。"
    )
    prose = prose.model_copy(update={"source_version_id": prepared.references[0].source_version_id})
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="建设接口性能监控与容量评估，持续优化 P99 延迟。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (prose,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert [claim.text for claim in report.claims] == [prose.text]
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == [str(prose.chunk_id)]
        assert section["items"][0]["material_status"] == "model_referenced"


def test_a_code_sample_is_not_mistaken_for_a_feature_roster():
    context, prepared, result = setup()
    sample = reference(
        "React 组件通过 createRoot 挂载，接口性能监控与容量评估可复用同一套渲染管线。\n"
        "\n"
        "```jsx\n"
        "import { createRoot } from 'react-dom/client';\n"
        "\n"
        "function HelloMessage({ name }) {\n"
        "  return <div>Hello {name}</div>;\n"
        "}\n"
        "\n"
        "const root = createRoot(document.getElementById('container'));\n"
        'root.render(<HelloMessage name="Taylor" />);\n'
        "```"
    )
    sample = sample.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    context = PreparationContext(
        context.binding,
        (
            PreparationFocus(
                line=1,
                role_requirement="建设接口性能监控与容量评估，持续优化 P99 延迟。",
                status="not_mentioned",
                related_background=[],
            ),
        ),
    )
    prepared = PreparedReport(prepared.goal, (sample,), prepared.payload)
    result["claims"] = []
    for section in result["sections"]:
        section["items"] = [
            {"requirement_line": 1, "actions": ["Rehearse it."], "evidence_ids": ["e1"]}
        ]

    report = draft(context, prepared, result)

    assert [claim.text for claim in report.claims] == [sample.text]


def test_empty_provider_selection_is_filled_with_relevant_sealed_evidence():
    context, prepared, result = setup()
    for section in result["sections"]:
        for item in section["items"]:
            item["evidence_ids"] = []

    report = draft(context, prepared, result)

    body = report.body["preparation"]
    for section in body["sections"]:
        item = section["items"][0]
        assert item["citation_ids"] == [str(prepared.references[0].chunk_id)]
        assert item["material_status"] == "model_referenced"
        assert section["items"][1]["citation_ids"] == []
        assert section["items"][1]["material_status"] == "not_found"
    assert [claim.text for claim in report.claims] == [prepared.references[0].text]


def test_empty_provider_selection_stays_empty_without_a_matching_excerpt():
    context, prepared, result = setup()
    unrelated = reference("Deployment pipeline badges and coverage reports.")
    unrelated = unrelated.model_copy(
        update={"source_version_id": prepared.references[0].source_version_id}
    )
    prepared = PreparedReport(prepared.goal, (unrelated,), prepared.payload)
    context = PreparationContext(context.binding, (context.focus[1],))
    result["sections"] = [
        {
            "kind": section["kind"],
            "items": [
                {"requirement_line": 2, "actions": ["Reproduce the lock wait."], "evidence_ids": []}
            ],
        }
        for section in result["sections"]
    ]

    report = draft(context, prepared, result)

    assert not report.claims
    for section in report.body["preparation"]["sections"]:
        assert section["items"][0]["citation_ids"] == []
        assert section["items"][0]["material_status"] == "not_found"


def test_ungrounded_preparation_claim_is_dropped_instead_of_failing_report():
    context, prepared, result = setup()
    result["claims"] = [{"kind": "extract", "text": "unverified", "citations": []}]
    report = draft(context, prepared, result)
    assert all(claim.text != "unverified" for claim in report.claims)
    assert report.body["preparation"]["sections"]


def test_suggestions_keep_original_background_and_restored_materials():
    context, prepared, result = setup()
    restored = []
    report = draft(context, prepared, result, lambda ref: restored.append(ref.chunk_id) or ref.text)
    body = report.body["preparation"]
    assert body["method"] == "model-requirement-actions-v1"
    assert body["draft_id"] == str(context.binding.draft_id)
    assert [s["kind"] for s in body["sections"]] == context.binding.deliverables
    assert len(report.claims) == 1
    assert report.claims[0].text == prepared.references[0].text
    assert report.claims[0].review_status == "verified"
    assert restored == [prepared.references[0].chunk_id]
    for section, generated in zip(body["sections"], result["sections"], strict=True):
        item = section["items"][0]
        assert item["actions"] == generated["items"][0]["actions"]
        assert item["requirement"] == context.focus[0].role_requirement
        assert item["related_background"][0]["id"] == "private-profile-id"
        assert item["material_status"] == "model_referenced"
        assert item["citation_ids"] == [str(prepared.references[0].chunk_id)]
        assert section["items"][1]["background_status"] == "not_mentioned"
        assert section["items"][1]["material_status"] == "not_found"
    PreparationReport.model_validate_json(json.dumps(body))


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["sections"].pop(),
        lambda r: r["sections"].reverse(),
        lambda r: r["sections"].__setitem__(1, deepcopy(r["sections"][0])),
        lambda r: r["sections"][0]["items"].pop(),
        lambda r: r["sections"][0]["items"][0].update(requirement_line=99),
        lambda r: r["sections"][0]["items"][0].update(actions=["  "]),
        lambda r: r["sections"][0]["items"][0].update(evidence_ids=["e99"]),
        lambda r: r["sections"][0]["items"][0].update(evidence_ids=["e1", "e1"]),
        lambda r: r["sections"][0]["items"][0].update(requirement="invented"),
        lambda r: r["sections"][0]["items"][0].update(evidence_ids=["https://example.org"]),
    ],
)
def test_incomplete_or_unbound_output_is_rejected(change):
    context, prepared, result = setup()
    change(result)
    with pytest.raises(GenerationError, match="model_output_rejected"):
        draft(context, prepared, result)


def test_out_of_order_section_items_are_restored_to_requirement_order():
    context, prepared, result = setup()
    result["sections"][0]["items"].reverse()

    report = draft(context, prepared, result)

    assert [
        item["requirement_line"] for item in report.body["preparation"]["sections"][0]["items"]
    ] == [1, 2]


def test_changed_source_or_quote_rejected_before_publication():
    context, prepared, result = setup()
    with pytest.raises(GenerationError, match="model_quote_mismatch"):
        draft(context, prepared, result, lambda ref: "changed")
    context.binding.source_version_ids[:] = [uuid4()]
    with pytest.raises(GenerationError, match="model_output_rejected"):
        draft(context, prepared, result)


def test_method_cannot_mislabel_model_references_as_keyword_matching():
    context, prepared, result = setup()
    body = draft(context, prepared, result).body["preparation"]
    body["method"] = "local-requirement-outline-v1"
    with pytest.raises(ValidationError, match="inconsistent preparation method"):
        PreparationReport.model_validate_json(json.dumps(body))


def test_model_report_adds_local_self_report_guidance_without_sharing_it_with_provider():
    context, prepared, result = setup()
    first, second = context.focus
    second = second.model_copy(update={"self_report_status": "no_experience"})
    context = PreparationContext(context.binding, (first, second))
    assert "self_report_status" not in preparation_input(context)["requirements"][1]
    report = draft(context, prepared, result)
    for section in report.body["preparation"]["sections"]:
        assert "先做一次小练习" in section["items"][1]["actions"][0]
        assert section["items"][1]["background_status"] == "not_mentioned"


def test_background_analysis_never_publishes_as_source_evidence():
    context, prepared, result = setup()
    result["claims"] = [
        {
            "kind": "inference",
            "text": "个人自述覆盖了缓存项目与 Redis 事务。",
            "citations": [{"evidence_id": "e1"}],
        }
    ]

    report = draft(context, prepared, result)

    assert [claim.text for claim in report.claims] == [prepared.references[0].text]
    assert [claim.claim_type for claim in report.claims] == ["fact"]
    assert "个人自述覆盖了缓存项目与 Redis 事务。" not in json.dumps(
        report.body["claims"], ensure_ascii=False
    )
    assert any(
        "资料结论只收录与原文一致的摘录" in item
        for item in report.body["preparation"]["limitations"]
    )


def test_model_preparation_binds_section_order_with_safe_diagnostics():
    from cr_core.research.workflow import _safe_failure_detail

    context, prepared, result = setup()
    result["sections"].reverse()
    with pytest.raises(GenerationError) as error:
        draft(context, prepared, result)
    assert _safe_failure_detail(error.value.safe_failure_stage, error.value.safe_failure_value) == (
        "preparation_section_order",
        None,
    )
