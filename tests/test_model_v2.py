"""Pure v2 graph and adapter contract tests; no provider or database access."""

import asyncio
import hashlib
import json
from uuid import uuid4

import pytest
from cr_core.research import model_v2_runtime
from cr_core.research.generation import GenerationBudget, GenerationConfig
from cr_core.research.model_v2 import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    PROFILE_SYSTEM_PROMPT,
    build_model_v2_graph,
    build_profile_report_payload,
    checkpoint_state,
    decode_profile_report,
    prepare_profile_report,
    profile_report_draft,
    validate_checkpoint_state,
    validate_profile_adapter_config,
)
from cr_core.research.model_v2_runtime import _checkpoint, _usage
from cr_core.research.tasks import RunLease
from cr_core.tenancy import WorkspaceContext
from test_model_planning import synthetic_config, synthetic_snapshot
from test_report_generation import encoded, envelope, output
from test_research_graph import reference


def confirmed_snapshot():
    value = synthetic_snapshot().model_dump(mode="json")
    value["plan"]["status"] = "confirmed"
    return value


def test_checkpoint_is_closed_and_id_only():
    state = checkpoint_state(
        workspace_id=str(uuid4()),
        task_id=str(uuid4()),
        run_id=str(uuid4()),
        plan_revision=1,
        plan_digest="a" * 64,
        source_version_ids=[],
        evidence_chunk_ids=[],
        step_id="prepare_run",
    )
    assert state["state_schema"] == "model-checkpoint-v2"
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        validate_checkpoint_state({**state, "payload": "must not cross checkpoint"})
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        validate_checkpoint_state(
            {**state, "model_operation_id": str(uuid4()), "result_operation_id": None}
        )
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        validate_checkpoint_state({**state, "workspace_id": state["workspace_id"].upper()})


def test_v2_graph_exposes_adr_nodes_and_conditional_routes():
    visited = []

    def run_node(name, state):
        visited.append(name)
        return {**state, "step_id": name}

    def route(source, state):
        assert state["step_id"] == source
        return {
            "prepare_run": "read_authorization",
            "collect_retrieve": "seal_evidence",
            "seal_evidence": "prepare_operation",
            "invoke_model": "finalize",
        }[source]

    graph = build_model_v2_graph(run_node, route).compile()
    assert {
        "prepare_run",
        "read_authorization",
        "collect_retrieve",
        "seal_evidence",
        "prepare_operation",
        "invoke_model",
        "reuse",
        "finalize",
        "return_published",
        "classify_unknown",
        "checkpoint_finalize",
    } <= set(graph.get_graph().nodes)
    result = asyncio.run(graph.ainvoke(checkpoint()))
    assert result["step_id"] == "return_published"
    assert visited == [
        "prepare_run",
        "read_authorization",
        "collect_retrieve",
        "seal_evidence",
        "prepare_operation",
        "invoke_model",
        "finalize",
        "return_published",
    ]


def test_run_v2_once_uses_named_graph_for_existing_unknown(monkeypatch):
    snapshot = synthetic_snapshot()
    lease = RunLease(
        uuid4(),
        uuid4(),
        1,
        1,
        snapshot.request.goal,
        snapshot.model_dump(mode="json"),
        {"max_results": 10},
        "synthetic-v2-graph-worker",
    )
    operation_id = uuid4()
    ref = reference()
    monkeypatch.setattr(model_v2_runtime, "published_v2_result", lambda *args: None)
    monkeypatch.setattr(model_v2_runtime, "existing_unknown_operation", lambda *args: None)
    monkeypatch.setattr(model_v2_runtime, "sealed_evidence_id", lambda *args: uuid4())
    monkeypatch.setattr(model_v2_runtime, "restore_from_seal", lambda *args: (ref,))
    monkeypatch.setattr(
        model_v2_runtime,
        "_operation",
        lambda *args: {"id": operation_id, "status": "UNKNOWN", "error_code": None},
    )

    result = asyncio.run(
        model_v2_runtime.run_v2_once(
            object(),
            WorkspaceContext(uuid4(), uuid4()),
            lease,
            transport=object(),
        )
    )
    assert result.status == "reconciling"
    assert result.operation_id == operation_id


def test_runtime_checkpoint_callback_writes_ids_only():
    workspace_id, actor_id = uuid4(), uuid4()
    task_id, run_id = uuid4(), uuid4()
    snapshot = synthetic_snapshot()
    lease = RunLease(
        task_id,
        run_id,
        1,
        1,
        snapshot.request.goal,
        snapshot.model_dump(mode="json"),
        {"max_results": 10},
        "synthetic-checkpoint-worker",
    )
    captured = []
    _checkpoint(
        lambda step, state: captured.append((step, state)),
        WorkspaceContext(workspace_id, actor_id),
        lease,
        snapshot,
        "prepare_run",
    )
    assert captured[0][0] == "prepare_run"
    assert set(captured[0][1]) == {
        "state_schema",
        "graph_version",
        "workspace_id",
        "task_id",
        "run_id",
        "plan_revision",
        "plan_digest",
        "source_version_ids",
        "evidence_set_id",
        "evidence_chunk_ids",
        "model_operation_id",
        "result_operation_id",
        "report_id",
        "step_id",
        "error_code",
    }
    assert snapshot.request.goal not in json.dumps(captured[0][1], ensure_ascii=False)


def test_v2_payload_exposes_only_confirmed_business_text():
    ref = reference("固定提交来源证据😀")
    document = build_profile_report_payload(confirmed_snapshot(), (ref,))
    assert set(document) == {"goal", "profile", "job", "questions", "evidence"}
    encoded = json.dumps(document, ensure_ascii=False)
    assert str(ref.source_id) not in encoded
    assert str(ref.source_version_id) not in encoded
    assert str(ref.chunk_id) not in encoded
    assert "e1" in encoded and ref.text in encoded


def test_v2_adapter_hash_decode_and_draft():
    ref = reference("v2严格证据")
    config = GenerationConfig(max_tokens=100, max_request_bytes=65536)
    budget = GenerationBudget(max_requests=1, max_input_bytes=65536, max_output_tokens=100)
    prepared = prepare_profile_report(confirmed_snapshot(), (ref,), config, budget)
    assert prepared.payload_sha256 == hashlib.sha256(prepared.payload).hexdigest()
    result = decode_profile_report(encoded(envelope(output(ref))), config)
    draft = profile_report_draft(prepared, result, lambda item: item.text)
    assert draft.body["adapter"] == ADAPTER_VERSION
    assert draft.body["schema_version"] == "research-report-v1"
    assert draft.claims[0].citations == (ref,)


def test_v2_requires_confirmed_plan_and_v3_adapter_identity():
    with pytest.raises(Exception, match="model_plan_required"):
        build_profile_report_payload(synthetic_snapshot(), (reference(),))
    valid = synthetic_config().model_dump(mode="json")
    assert validate_profile_adapter_config(valid)["payload_version"] == PAYLOAD_VERSION
    for key, value in (
        ("config_version", "model-config-v2"),
        ("adapter_version", "deepseek-strict-report-v1"),
    ):
        config = dict(valid)
        config[key] = value
        with pytest.raises(ValueError, match="model_schema_unsupported"):
            validate_profile_adapter_config(config)


def test_profile_prompt_states_extract_cardinality_and_unknown_exclusion():
    """The v2 prompt must state the cardinality the decoder actually enforces."""

    text = " ".join(PROFILE_SYSTEM_PROMPT.split())
    assert "kind extract must carry exactly one evidence_id and no more" in text
    assert "Only kind unknown may omit evidence_id, and it must omit all of them" in text


def test_profile_prompt_requires_unique_evidence_ids_within_one_claim():
    """The duplicate rejection is unreachable unless the prompt states uniqueness."""

    text = " ".join(PROFILE_SYSTEM_PROMPT.split())
    assert "Within one claim every evidence_id must be unique" in text
    assert "never list the same evidence_id twice in the same claim" in text


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b"not json",
        b'{"usage": null}',
        b'{"usage": {}}',
        b'{"usage": {"prompt_tokens": 10, "completion_tokens": 5}}',
        b'{"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 99}}',
        b'{"usage": {"prompt_tokens": true, "completion_tokens": 5, "total_tokens": 6}}',
        b'{"usage": {"prompt_tokens": 10.5, "completion_tokens": 5, "total_tokens": 15.5}}',
        b'{"usage": {"prompt_tokens": -1, "completion_tokens": 6, "total_tokens": 5}}',
        b'{"usage": {"prompt_tokens": "10", "completion_tokens": "5", "total_tokens": "15"}}',
    ],
)
def test_missing_or_malformed_usage_is_omitted_and_never_zero_filled(body):
    """ADR-0015: unusable usage metadata must only make cost UNKNOWN, never 0."""

    assert _usage(body) == {}


def test_provider_usage_is_split_into_reported_input_and_output_tokens():
    body = json.dumps(
        {"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
    ).encode()
    assert _usage(body) == {"input_tokens": 10, "output_tokens": 5}


FORMAL_ERROR_CODES = (
    # generation.py
    "model_input_invalid",
    "model_input_too_large",
    "model_budget_exceeded",
    "model_response_too_large",
    "model_output_rejected",
    "model_evidence_unavailable",
    "model_quote_mismatch",
    "model_claim_invalid",
    "model_reference_rejected",
    "model_extract_mismatch",
    "model_call_consumed",
    "model_result_unknown",
    # model_http.py
    "model_network_disabled",
    "model_key_required",
    "model_key_invalid",
    "model_connect_timeout",
    "model_http_error",
    "model_response_encoding",
    "model_response_type",
    "model_response_framing",
    "model_timeout_unknown",
    # ledger_coordinator.py
    "model_permit_consumed",
    "model_permit_expired",
    "model_lease_binding_mismatch",
    "model_timeout_precision",
    "model_evidence_binding_mismatch",
    "model_payload_mismatch",
    "model_result_invalid",
    "model_config_mismatch",
    "model_binding_mismatch",
    "model_state_write_failed",
    # v2 / ADR-0015
    "model_plan_required",
    "model_schema_unsupported",
    "model_evidence_missing",
    "model_evidence_seal_conflict",
    "model_checkpoint_incompatible",
    "model_publication_conflict",
    # existing workflow gate
    "model_workflow_not_enabled",
)


def checkpoint(**changes):
    values = dict(
        workspace_id=str(uuid4()),
        task_id=str(uuid4()),
        run_id=str(uuid4()),
        plan_revision=1,
        plan_digest="a" * 64,
        source_version_ids=[],
        evidence_chunk_ids=[],
        step_id="prepare_run",
    )
    values.update(changes)
    return checkpoint_state(**values)


@pytest.mark.parametrize("code", FORMAL_ERROR_CODES)
def test_checkpoint_accepts_formal_error_codes(code):
    assert checkpoint(error_code=code)["error_code"] == code


@pytest.mark.parametrize("code", ["model_unknown_injected", "model_", "model_usage_exceeds_bound"])
def test_checkpoint_rejects_unknown_error_codes(code):
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        checkpoint(error_code=code)


def test_checkpoint_rejects_unknown_step_id():
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        checkpoint(step_id="unknown_step")


@pytest.mark.parametrize("field", ["request", "response", "payload", "evidence_text"])
def test_checkpoint_rejects_extra_content_fields(field):
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        validate_checkpoint_state({**checkpoint(), field: "must not cross checkpoint"})


@pytest.mark.parametrize(
    "value",
    [
        str(uuid4()).upper(),
        str(uuid4()).replace("-", ""),
        "{" + str(uuid4()) + "}",
    ],
)
def test_checkpoint_rejects_noncanonical_uuid(value):
    with pytest.raises(ValueError, match="model_checkpoint_incompatible"):
        checkpoint(workspace_id=value)
