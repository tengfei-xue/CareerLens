"""Consent-bound preparation payload tests; all inputs are synthetic and offline."""

import json

import pytest
from cr_core.research.generation import TOOL_NAME, GenerationConfig, GenerationError
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import ConsentConfig, ModelPlanSnapshot, assemble_consent
from cr_core.research.model_providers import route_for_provider
from cr_core.research.model_v2 import prepare_profile_report
from cr_core.research.preparation_adapter import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    SYSTEM_PROMPT,
    decode_preparation_report,
    draft_preparation_report,
    preparation_artifact_hashes,
    prepare_preparation_report,
)
from cr_core.research.preparation_batch_adapter import (
    _batch_envelope,
    decode_batched_preparation_report,
)
from pydantic import ValidationError
from test_model_planning import synthetic_account, synthetic_config, synthetic_snapshot
from test_model_preparation import setup
from test_report_generation import budget, encoded, envelope

ZHIPU_MODEL = route_for_provider("zhipu").model


def inputs():
    context, prepared, output = setup()
    config = synthetic_config().model_dump(mode="json")
    config.update(
        adapter_version=ADAPTER_VERSION,
        payload_version=PAYLOAD_VERSION,
        **preparation_artifact_hashes(),
    )
    original = synthetic_snapshot()
    consent = assemble_consent(
        synthetic_account(), ConsentConfig.model_validate(config), original.plan.model_consent.quota
    )
    document = original.model_dump(mode="json")
    document["preparation"] = context.binding.model_dump(mode="json")
    document["plan"]["model_consent"] = consent.model_dump(mode="json")
    document["plan"]["status"] = "confirmed"
    return ModelPlanSnapshot.model_validate(document), context, prepared.references, output, config


def test_preparation_payload_and_schema_are_bound_to_reviewed_choices():
    snapshot, context, refs, result, authorization = inputs()
    prepared = prepare_preparation_report(
        snapshot, refs, GenerationConfig(), budget(), context, authorization_config=authorization
    )
    wire = json.loads(prepared.payload)
    assert wire["messages"][0]["content"] == SYSTEM_PROMPT
    document = json.loads(wire["messages"][1]["content"])
    assert document["preparation"]["deliverables"] == context.binding.deliverables
    assert "private-profile-id" not in wire["messages"][1]["content"]
    assert str(context.binding.draft_id) not in wire["messages"][1]["content"]
    assert "sections" in wire["tools"][0]["function"]["parameters"]["properties"]
    assert snapshot.plan.model_consent.config_digest == canonical_sha256(authorization)
    decoded = decode_preparation_report(encoded(envelope(result)), GenerationConfig())
    report = draft_preparation_report(prepared, decoded, lambda ref: ref.text)
    assert report.body["adapter"] == ADAPTER_VERSION
    assert (
        report.body["preparation"]["sections"][0]["items"][0]["actions"]
        == result["sections"][0]["items"][0]["actions"]
    )


def test_preparation_decode_tolerates_shape_noise_but_not_bad_values():
    """Real providers wrap the payload and add keys; bad citations still fail."""

    _, _, _, result, _ = inputs()
    noisy = {
        "report": {
            **result,
            "reasoning": "provider-only text",
            "sections": [
                {
                    **section,
                    "items": [{**item, "note": "provider-only note"} for item in section["items"]],
                }
                for section in result["sections"]
            ],
        }
    }
    decoded = decode_preparation_report(encoded(envelope(noisy)), GenerationConfig())
    assert (
        decoded.sections[0].items[0].evidence_ids
        == result["sections"][0]["items"][0]["evidence_ids"]
    )
    assert "provider-only" not in decoded.model_dump_json()

    bad = {**result, "sections": [dict(result["sections"][0])]}
    bad["sections"][0] = {
        **bad["sections"][0],
        "items": [
            {**bad["sections"][0]["items"][0], "evidence_ids": [{"id": "e1", "quote": "x"}]},
            *bad["sections"][0]["items"][1:],
        ],
    }
    with pytest.raises(GenerationError, match="model_output_rejected") as error:
        decode_preparation_report(encoded(envelope(bad)), GenerationConfig())
    assert error.value.safe_failure_stage == "report_schema"


def test_preparation_decode_restores_missing_section_kind_by_position():
    _, context, _, result, _ = inputs()
    missing_kind = {
        **result,
        "sections": [
            {key: value for key, value in section.items() if key != "kind"}
            for section in result["sections"]
        ],
    }
    with pytest.raises(GenerationError, match="model_output_rejected") as error:
        decode_preparation_report(encoded(envelope(missing_kind)), GenerationConfig())
    assert error.value.safe_failure_stage == "report_schema"

    decoded = decode_preparation_report(
        encoded(envelope(missing_kind)),
        GenerationConfig(),
        section_kinds=tuple(context.binding.deliverables),
    )
    assert [section.kind for section in decoded.sections] == list(context.binding.deliverables)


@pytest.mark.parametrize("key", ["prompt_version", "schema_sha256", "payload_builder_sha256"])
def test_changed_artifact_rejected_even_with_rebuilt_consent_digest(key):
    snapshot, context, refs, _, authorization = inputs()
    authorization[key] = "0" * 64
    snapshot.plan.model_consent.config_digest = canonical_sha256(authorization)
    with pytest.raises(GenerationError, match="model_config_mismatch"):
        prepare_preparation_report(
            snapshot,
            refs,
            GenerationConfig(),
            budget(),
            context,
            authorization_config=authorization,
        )


def test_adapter_pairs_and_preparation_binding_are_required():
    snapshot, _, _, _, authorization = inputs()
    authorization["payload_version"] = "profile-report-payload-v2"
    with pytest.raises(ValidationError, match="model_config_invalid"):
        ConsentConfig.model_validate(authorization)
    document = snapshot.model_dump(mode="json")
    del document["preparation"]
    with pytest.raises(ValidationError, match="requires a reviewed preparation binding"):
        ModelPlanSnapshot.model_validate(document)
    document = snapshot.model_dump(mode="json")
    document["plan"]["model_consent"]["processing"]["payload_version"] = "profile-report-payload-v2"
    with pytest.raises(ValidationError, match="model_config_invalid"):
        ModelPlanSnapshot.model_validate(document)


def test_zhipu_preparation_forces_the_strict_data_tool():
    config = GenerationConfig(model=ZHIPU_MODEL)
    wire = json.loads(_batch_envelope({}, config))
    assert wire["thinking"] == {"type": "enabled"}
    assert wire["tool_choice"]["function"]["name"] == TOOL_NAME
    assert "response_format" not in wire
    assert wire["tools"][0]["function"]["strict"] is True
    schema = wire["tools"][0]["function"]["parameters"]
    assert "sections" in schema["properties"]
    assert wire["messages"][0]["content"].startswith(
        "Return one submit_research_report data tool only."
    )


@pytest.mark.parametrize(
    ("variant", "stage"),
    [
        ("valid", None),
        ("wrong_model", "response_envelope"),
        ("truncated", "finish_reason"),
        ("duplicate_keys", "tool_arguments_json"),
        ("invalid_arguments", "tool_arguments_json"),
        ("bad_citation", "report_schema"),
    ],
)
def test_zhipu_tool_output_keeps_strict_report_validation(variant, stage):
    _, _, result = setup()
    for section in result["sections"]:
        for item in section["items"]:
            item.setdefault("answer_outline", [])
    config = GenerationConfig(model=ZHIPU_MODEL)
    if variant == "bad_citation":
        result["sections"][0]["items"][0]["evidence_ids"] = ["invalid"]
    content = json.dumps(result)
    if variant == "duplicate_keys":
        content = '{"claims":[],' + content[1:]
    if variant == "invalid_arguments":
        content = content[:-1]
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "type": "function",
                "function": {"name": TOOL_NAME, "arguments": content},
            }
        ],
    }
    response = encoded(
        {
            "model": "deepseek-flash" if variant == "wrong_model" else config.model,
            "choices": [
                {
                    "finish_reason": "length" if variant == "truncated" else "tool_calls",
                    "message": message,
                }
            ],
        }
    )
    if stage is None:
        assert decode_batched_preparation_report(response, config).model_dump(mode="json") == result
    else:
        with pytest.raises(GenerationError, match="model_output_rejected") as caught:
            decode_batched_preparation_report(response, config)
        assert caught.value.safe_failure_stage == stage
        if variant == "duplicate_keys":
            assert caught.value.safe_failure_value == "duplicate_key:body:medium"
        if variant == "invalid_arguments":
            assert caught.value.safe_failure_value == "invalid_json:eof:medium"


def test_new_payload_enforces_final_request_size_and_confirmation():
    snapshot, context, refs, _, authorization = inputs()
    base = prepare_profile_report(snapshot, refs, GenerationConfig(), budget())
    with pytest.raises(GenerationError, match="model_input_too_large"):
        prepare_preparation_report(
            snapshot,
            refs,
            GenerationConfig(max_request_bytes=len(base.payload)),
            budget(),
            context,
            authorization_config=authorization,
        )
    snapshot.plan.status = "pending_confirmation"
    with pytest.raises(GenerationError, match="model_plan_required"):
        prepare_preparation_report(
            snapshot,
            refs,
            GenerationConfig(),
            budget(),
            context,
            authorization_config=authorization,
        )
