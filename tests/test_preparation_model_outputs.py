"""Preparation publication/recovery with optional live model and private S3."""

import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from cr_core.config import Settings
from cr_core.preparation_budget import PRICE as REVIEWED_PRICE
from cr_core.preparation_budget import PRICING_VERSION, preparation_defaults
from cr_core.preparation_model_policy import PreparationModelPolicy
from cr_core.preparation_plans import CreatePreparationPlan, create_preparation_plan
from cr_core.preparation_schedule_service import ImportReport, get_schedule, import_report_actions
from cr_core.research import workflow
from cr_core.research.generation import GenerationError
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.research.model_planning import ConsentConfig, ModelQuota
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_providers import active_route, configured_route
from cr_core.research.planning import PreparationBinding, ProfileInput
from cr_core.research.preparation_adapter import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    preparation_artifact_hashes,
)
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION as V5_ADAPTER_VERSION,
)
from cr_core.research.preparation_batch_adapter import (
    PAYLOAD_VERSION as V5_PAYLOAD_VERSION,
)
from cr_core.research.preparation_batch_adapter import answer_batch_artifact_hashes
from cr_core.research.report import load_report, read_citation_source
from cr_core.research.tasks import claim_run, get_task
from cr_core.research.user_interaction import get_task_interaction, save_task_answers
from cr_core.research.user_questions import UserAnswer
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.snapshot import load_snapshot
from cr_core.storage import storage_client
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_preparation_execution import convert, preparation, source
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_report_generation import encoded, envelope
from test_source_publication import artifact as artifact
from test_task_user_interaction import request

ACTIVE_ROUTE = active_route(None)

pytestmark = pytest.mark.integration


class PreparationTransport:
    def __init__(self, followups=False):
        self.posts = 0
        self.document = None
        self.followups = followups

    async def send(self, payload, config):
        self.posts += 1
        wire = json.loads(payload)
        self.document = json.loads(wire["messages"][1]["content"])
        preparation = self.document["preparation"]
        lines = [item["requirement_line"] for item in preparation["requirements"]]
        sections = [
            {
                "kind": kind,
                "items": [
                    {
                        "requirement_line": item["requirement_line"],
                        "actions": [
                            f"{kind}: 用 LangGraph 复现中断恢复，对比恢复前后节点执行记录。"
                        ]
                        + (
                            ["经历追问：你如何判断恢复成功？"]
                            if self.followups
                            and item.get("background_supplement", {}).get("answer_status")
                            == "has_experience"
                            else []
                        ),
                        "evidence_ids": [self.document["evidence"][0]["evidence_id"]],
                        "short_title": "LangGraph 中断恢复",
                        "category": "持久执行",
                        "answer_outline": (
                            [
                                "先说清恢复后如何核对状态与事件日志是否一致。",
                                "再说明幂等键如何阻止恢复路径重复提交副作用。",
                            ]
                            if kind == "interview_checklist"
                            else []
                        ),
                    }
                    for item in preparation["requirements"]
                ],
            }
            for kind in preparation["deliverables"]
        ]
        report = {
            "claims": [],
            "unknowns": ["尚未验证个人掌握程度。"],
            "overview": {
                "verdict": "基础不错，重点守住中断恢复与状态重放",
                "summary": "你的项目经历与岗位重合，把恢复边界和节点重放取舍这两块讲顺，一面会很稳。",
                "strengths": ["用真实项目讲清节点状态恢复"],
                "risks": ["中断恢复幂等边界容易被连续追问"],
            },
            "focus_points": [
                {
                    "key": "langgraph-recovery",
                    "category": "持久执行",
                    "short_title": "LangGraph 中断恢复与续跑",
                    "requirement_lines": lines,
                    "action_steps": [
                        "用 LangGraph 复现中断恢复，对比恢复前后节点执行记录。",
                        "整理恢复前后状态对照表，标注哪些节点可安全重放。",
                    ],
                    "follow_ups": [
                        {
                            "question": "节点恢复后如何避免重复执行副作用？",
                            "answer_outline": [
                                "先答用幂等键和检查点定位已提交步骤。",
                                "再讲检查点写入与副作用提交的先后取舍。",
                                "结合订单创建场景说明如何回放验证。",
                            ],
                            "rubric": "能说清幂等控制与检查点提交顺序。",
                        },
                        {
                            "question": "你如何判断恢复确实成功？",
                            "answer_outline": [
                                "先答对比恢复前后状态与事件记录。",
                                "再讲幂等结果与人工核验的边界。",
                                "结合真实任务说明一次恢复验证过程。",
                            ],
                            "rubric": "给出可验证的恢复成功判据。",
                        },
                    ],
                    "evidence_ids": [self.document["evidence"][0]["evidence_id"]],
                }
            ],
            "suggested_actions": [
                {
                    "focus_key": "langgraph-recovery",
                    "title": "复现 LangGraph 中断恢复",
                    "kind": "interview_practice",
                    "estimated_minutes": 20,
                }
            ],
            "sections": sections,
        }
        if wire.get("response_format") == {"type": "json_object"}:
            payload = {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(report, ensure_ascii=False),
                        },
                    }
                ]
            }
        else:
            payload = envelope(report)
        payload["model"] = config.model
        if config.model == ACTIVE_ROUTE.model:
            payload["usage"] = {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140}
        return encoded(payload)


class LiveProviderTransport:
    def __init__(self):
        self.posts = 0
        self._http = DeepSeekHTTPTransport()

    async def send(self, payload, config):
        self.posts += 1
        return await self._http.send(payload, config)


@pytest.mark.parametrize(
    "recover",
    [
        False,
        True,
        "provider",
        "v5-followup",
        pytest.param(
            "provider-live",
            marks=pytest.mark.skipif(
                os.getenv("RUN_CHAT_MODEL_LIVE") != "1",
                reason="requires an explicit one-request chat model provider authorization",
            ),
        ),
        "requirement",
        "extra",
        "citation",
        "method",
        "background",
        "section_order",
    ],
)
def test_preparation_model_outputs_publish_and_recover_without_second_call(
    db, artifact, monkeypatch, recover
):
    live_provider = recover == "provider-live"
    model_followup = recover == "v5-followup"
    real_storage = live_provider and os.getenv("RUN_PREPARATION_REAL_STORAGE") == "1"
    identity, original = preparation(
        db,
        identity=db.a.context,
        deliverables=["gap_report", "skill_recommendations", "interview_checklist"]
        if live_provider
        else None,
    )
    storage_settings = {
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
    }
    if real_storage:
        storage_settings = {
            key: os.environ[f"PREPARATION_TEST_{key.upper()}"] for key in storage_settings
        }
        bucket = os.environ["PREPARATION_TEST_S3_BUCKET"]
        assert bucket.startswith("cr-preparation-qa-")
        snapshot_dir = Path(os.environ["PREPARATION_TEST_SNAPSHOT"])
        snapshot = load_snapshot(snapshot_dir)
        real_source = snapshot.verify()
        client = storage_client(
            Settings(
                _env_file=None,
                database_url=db.app.url.render_as_string(hide_password=False),
                redis_url="redis://127.0.0.1:1",
                minio_bucket=bucket,
                **storage_settings,
            )
        )
        try:
            store = SnapshotObjects(client, bucket)
            published = publish_bundle(snapshot_dir, db.app, identity, store)
        finally:
            client.close()
    else:
        published, _, store = source(
            db, identity, artifact, path="synthetic-personalized-" + uuid4().hex + ".md"
        )
    reviewed = convert(db, identity, original)["snapshot"]
    config_value = synthetic_config().model_dump(mode="json")
    config_value.update(
        adapter_version=ADAPTER_VERSION,
        payload_version=PAYLOAD_VERSION,
        **preparation_artifact_hashes(),
    )
    provider_case = recover in {"provider", "provider-live"}
    route = (
        configured_route(
            os.environ.get("chat_provider") or "qiniu", os.environ.get("chat_model") or None
        )
        if live_provider
        else ACTIVE_ROUTE
    )
    if provider_case:
        config_value.update(
            provider=route.provider,
            model=route.model,
            thinking=route.thinking,
        )
    account_values = {}
    trusted_quota = quota()
    if model_followup:
        config_value.update(
            adapter_version=V5_ADAPTER_VERSION,
            payload_version=V5_PAYLOAD_VERSION,
            **answer_batch_artifact_hashes(),
        )
    if live_provider and route.model == "deepseek/deepseek-v4.1-flash-1214":
        from cr_core.config import get_settings

        assert os.environ.get("chat_api_key")
        reviewed_config, trusted_quota = preparation_defaults(get_settings())
        config_value = reviewed_config.model_dump()
        account_values = {
            "authorization_version": "test-v5-confirmed-once",
            "authorization_evidence_sha256": canonical_sha256(config_value),
            "pricing_version": PRICING_VERSION,
            "pricing_json": REVIEWED_PRICE,
            "pricing_sha256": canonical_sha256(REVIEWED_PRICE),
            **trusted_quota.model_dump(),
        }
    elif live_provider:
        assert os.environ.get("chat_api_key")
        config_value.update(
            adapter_version=V5_ADAPTER_VERSION,
            payload_version=V5_PAYLOAD_VERSION,
            **answer_batch_artifact_hashes(),
            allow_network=True,
            max_tokens=8192,
            max_output_tokens=8192,
            total_timeout_ms=300000,
            io_timeout_ms=240000,
        )
        price = {
            "input_ceiling": 65536,
            "output_ceiling": 8192,
            "input_rate_micro": 2_000_000,
            "output_rate_micro": 8_000_000,
            "fixed_micro": 0,
            "rounding": "ceil_total_v1",
            "bounds_evidence_sha256": hashlib.sha256(
                f"{route.provider}|{route.model}|UNVERIFIED upper bound CNY input=2 output=8".encode()
            ).hexdigest(),
        }
        account_values = {
            "authorization_version": f"user-authorized-{route.provider}-live-v1",
            "authorization_evidence_sha256": hashlib.sha256(
                b"User authorized real chat model calls for project validation."
            ).hexdigest(),
            "pricing_version": f"{route.provider}-pricing-unverified-upper-bound",
            "pricing_json": price,
            "pricing_sha256": canonical_sha256(price),
            "input_token_limit": 65536,
            "output_token_limit": 8192,
            "cost_limit_micro": 250000,
        }
        trusted_quota = ModelQuota(
            request_limit=1,
            input_token_limit=65536,
            output_token_limit=8192,
            cost_limit_micro=250000,
        )
    config = ConsentConfig.model_validate(config_value)
    task_id = uuid4()
    draft = create_model_plan(
        db.app,
        identity,
        task_id,
        ProfileInput.model_validate(reviewed["request"]),
        add_account(db, provider=config.provider, model=config.model, **account_values),
        config,
        trusted_quota,
        preparation=PreparationBinding.model_validate(reviewed["preparation"]),
    )
    revision, digest = 1, draft["digest"]
    if live_provider or model_followup:
        policy = PreparationModelPolicy(
            account_id=UUID(
                draft["snapshot"]["plan"]["model_consent"]["authorization"]["account_id"]
            ),
            config=config,
            quota=trusted_quota,
        )
        view = get_task_interaction(db.app, identity, task_id)
        if view["available"]:
            first = save_task_answers(
                db.app,
                identity,
                task_id,
                request(view, final=True),
                submit=True,
                model_policy=policy,
            )
            assert first["continuation"] == "answer_questions"
            follow_up = get_task_interaction(db.app, identity, task_id)
            last = save_task_answers(
                db.app,
                identity,
                task_id,
                request(
                    follow_up,
                    final=True,
                    answers=[
                        UserAnswer(question_id=q["id"], status="unsure")
                        for q in follow_up["interaction"]["questions"]
                    ],
                ),
                submit=True,
                model_policy=policy,
            )
            assert last["continuation"] == "review_plan"
            revision, digest = last["plan_revision"], last["plan_digest"]
    decide_model_plan(db.app, identity, task_id, revision, digest, "confirmed", config)
    lease = claim_run(db.app, identity, UUID(draft["run_id"]), "synthetic-personalized-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_bucket=store.bucket,
        **storage_settings,
    )
    transport = LiveProviderTransport() if live_provider else PreparationTransport(model_followup)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    if not real_storage:
        monkeypatch.setattr(workflow, "storage_client", lambda _: store.client)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", lambda: transport)
    monkeypatch.delenv("research_model_dir", raising=False)
    from cr_core.research import model_v2_runtime

    original_publish = model_v2_runtime._publish
    tamper = type(recover) is str and not provider_case and not model_followup
    if tamper:
        original_finish = model_v2_runtime.finish_operation

        def changed_finish(engine, identity, lease, permit, result, *args, **kwargs):
            body = result["draft"]["preparation"]
            first = body["sections"][0]["items"][0]
            if recover == "requirement":
                first["requirement"] = "invented role requirement"
            elif recover == "extra":
                result["draft"]["unreviewed"] = True
            elif recover == "citation":
                first["citation_ids"] = [str(uuid4())]
            elif recover == "method":
                body["method"] = "local-requirement-outline-v1"
            elif recover == "background":
                first["related_background"] = []
                first["background_status"] = "not_mentioned"
            else:
                body["sections"].reverse()
            return original_finish(engine, identity, lease, permit, result, *args, **kwargs)

        monkeypatch.setattr(model_v2_runtime, "finish_operation", changed_finish)
        with pytest.raises(DBAPIError):
            workflow._execute_model_v2_claimed_run(db.app, identity, lease, settings)
        with db.owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM model_report_publications WHERE run_id=:r"),
                    {"r": lease.run_id},
                )
                == 0
            )
        assert get_task(db.app, identity, task_id)["status"] != "succeeded"
        assert transport.posts == 1
        return
    if recover:

        def interrupted(*args, **kwargs):
            raise RuntimeError("synthetic interruption after durable model result")

        monkeypatch.setattr(model_v2_runtime, "_publish", interrupted)
        try:
            with pytest.raises(RuntimeError, match="synthetic interruption"):
                workflow._execute_model_v2_claimed_run(db.app, identity, lease, settings)
        except GenerationError as exc:
            if not live_provider:
                raise
            stage, value = workflow._safe_failure_detail(
                exc.safe_failure_stage, exc.safe_failure_value
            )
            pytest.fail(
                f"{route.provider} report failed: {exc.code}; stage={stage}; detail={value}",
                pytrace=False,
            )
        monkeypatch.setattr(model_v2_runtime, "_publish", original_publish)
    outcome = workflow.execute_claimed_run(db.app, identity, lease)
    assert outcome.get("report_id"), outcome
    report = load_report(db.app, identity, task_id)
    assert report["role_id"] == original["snapshot"]["role"]["id"]
    preparation_body = report["body_json"]["preparation"]
    assert report["body_json"]["adapter"] == config.adapter_version
    assert preparation_body["method"] == "model-requirement-actions-v1"
    assert preparation_body["draft_id"] == reviewed["preparation"]["draft_id"]
    assert [section["kind"] for section in preparation_body["sections"]] == reviewed["preparation"][
        "deliverables"
    ]
    assert report["citations"]
    assert all(c["source_version_id"] == published.source_version_id for c in report["citations"])
    if real_storage:
        with closing(storage_client(settings)) as reader:
            objects = SnapshotObjects(reader, store.bucket)
            for citation in report["citations"]:
                retained = read_citation_source(
                    db.app, identity, objects, task_id, citation["chunk_id"]
                )
                assert retained.text == real_source
                assert citation["quote"] in retained.text
    else:
        assert store.client.gets
    items = [item for section in preparation_body["sections"] for item in section["items"]]
    assert all(any(action.strip() for action in item["actions"]) for item in items)
    # Labels, overview and focus points are authored by the model, not rebuilt
    # from requirement text by the server.
    assert all(item["short_title"] and item["category"] for item in items)
    for section in preparation_body["sections"]:
        for item in section["items"]:
            if section["kind"] == "interview_checklist":
                if live_provider:
                    assert 2 <= len(item["answer_outline"]) <= 3
                else:
                    assert len(item["answer_outline"]) == 2
            else:
                assert "answer_outline" not in item
    if live_provider:
        assert preparation_body["overview"]["verdict"].strip()
        assert preparation_body["focus_points"][0]["follow_ups"][0]["answer_outline"][0].strip()
        assert preparation_body["suggested_actions"][0]["estimated_minutes"] in {15, 20, 30}
    else:
        assert preparation_body["overview"]["verdict"] == "基础不错，重点守住中断恢复与状态重放"
        assert preparation_body["focus_points"][0]["follow_ups"][0]["answer_outline"][0].startswith(
            "先答用幂等键"
        )
        assert preparation_body["suggested_actions"][0]["estimated_minutes"] == 20
        assert all("复现中断恢复" in item["actions"][0] for item in items)
        assert all(item["material_status"] == "model_referenced" for item in items)
    assert transport.posts == 1
    assert get_task(db.app, identity, task_id)["status"] == "succeeded"
    if model_followup:
        question = next(
            item for item in items if "经历追问：你如何判断恢复成功？" in item["actions"]
        )
        role, profile = original["snapshot"]["role"], original["snapshot"]["profile"]
        followup = create_preparation_plan(
            db.app,
            identity,
            CreatePreparationPlan(
                request_id=uuid4(),
                role_id=UUID(role["id"]),
                role_revision=role["revision"],
                role_sha256=role["sha256"],
                profile_revision=profile["revision"],
                profile_sha256=profile["sha256"],
                deliverables=reviewed["preparation"]["deliverables"],
                time_budget_seconds=600,
                followup_task_id=task_id,
                followup_answers=[
                    {"line": question["requirement_line"], "answer": "检查恢复后的事件日志。"}
                ],
            ),
        )
        assert followup["snapshot"]["followup_questions"][0]["prompt"] == "你如何判断恢复成功？"
        followup_review = convert(db, identity, followup)
        assert (
            "检查恢复后的事件日志"
            in followup_review["snapshot"]["request"]["profile"][0]["statement"]
        )
        assert followup_review["snapshot"]["plan"]["status"] == "pending_confirmation"
        assert load_report(db.app, identity, task_id) == report
    schedule = get_schedule(db.app, identity)
    imported = import_report_actions(
        db.app, identity, ImportReport(task_id=task_id, expected_revision=schedule["revision"])
    )
    assert imported["imported_count"] == len(items)
    actual = {item["instructions"] for item in imported["items"]}
    assert all(any(item["actions"][0] in instructions for instructions in actual) for item in items)
    assert (
        workflow.execute_claimed_run(db.app, identity, lease)["report_id"] == outcome["report_id"]
    )
    assert transport.posts == 1
    with db.owner.connect() as conn:
        operation = conn.execute(
            text(
                "SELECT provider,model,binding_json->>'endpoint' FROM tool_operations WHERE run_id=:r"
            ),
            {"r": lease.run_id},
        ).one()
        assert tuple(operation) == (config.provider, config.model, config.endpoint_id)
        if provider_case:
            usage = conn.execute(
                text("""SELECT cost_status,reported_input_tokens,reported_output_tokens,
                    reported_estimate_micro FROM usage_ledger WHERE operation_id=:o"""),
                {"o": UUID(outcome["operation_id"])},
            ).one()
            assert usage.cost_status == "REPORTED"
            assert usage.reported_input_tokens > 0 and usage.reported_output_tokens > 0
            assert 0 < usage.reported_estimate_micro <= trusted_quota.cost_limit_micro
            if live_provider:
                print(
                    f"{route.provider} v5:",
                    len(preparation_body["sections"]),
                    "sections;",
                    len(items),
                    "items;",
                    len(report["citations"]),
                    "citations;",
                    usage.reported_input_tokens,
                    "input tokens;",
                    usage.reported_output_tokens,
                    "output tokens",
                )
        assert (
            conn.scalar(
                text("SELECT count(*) FROM model_report_publications WHERE run_id=:r"),
                {"r": lease.run_id},
            )
            == 1
        )
        assert (
            conn.scalar(
                text("SELECT count(*) FROM tool_attempts WHERE run_id=:r"), {"r": lease.run_id}
            )
            == 1
        )
