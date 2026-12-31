"""Rejected decodes must not expose provider content through traceback locals.

Sentinel strings stand in for the three values that must never surface: the raw
response body, prompt text echoed back by the provider, and the API key.
Assertions inspect str/repr, the formatted traceback, and the locals captured
for every ``cr_core`` frame in the traceback.
"""

import asyncio
import json
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.research.generation import (
    GenerationConfig,
    GenerationError,
    decode_report,
)
from cr_core.research.model_providers import route_for_provider
from cr_core.research.model_v2 import decode_profile_report
from cr_core.research.preparation_adapter import PreparedPreparationReport
from pydantic import SecretStr
from test_model_preparation import setup

ZHIPU_MODEL = route_for_provider("zhipu").model

BODY = "SENTINEL-BODY-7f3a1c9d"
PROMPT = "SENTINEL-PROMPT-2b8e4a71"
KEY = "sk-sentinel-key-4d5c0e88"
SENTINELS = (BODY, PROMPT, KEY)
REJECTED = "model_output_rejected"


def config():
    return GenerationConfig(api_key=SecretStr(KEY))


def dump(value):
    return json.dumps(value, ensure_ascii=False).encode()


def envelope(arguments="{}", model="deepseek-flash"):
    return {
        "id": BODY,
        "model": model,
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "synthetic",
                            "type": "function",
                            "function": {"name": "submit_research_report", "arguments": arguments},
                        }
                    ],
                },
            }
        ],
    }


def rejected(call):
    with pytest.raises(GenerationError) as info:
        call()
    error = info.value
    assert error.outcome == "rejected"
    assert error.args == (REJECTED,)
    assert str(error) == REJECTED
    return error


def too_large(call):
    with pytest.raises(GenerationError) as info:
        call()
    error = info.value
    assert error.outcome == "rejected"
    assert error.args == ("model_response_too_large",)
    return error


def evidence(error):
    """Collect everything a traceback renderer could print.

    Frame locals are only inspected for ``cr_core`` frames: the test frame
    necessarily holds the response body it just built, which is not the leak
    under test. Source lines are still collected for every frame.
    """

    captured = traceback.TracebackException.from_exception(error, capture_locals=True)
    parts = [str(error), repr(error)]
    # `from None` only sets __suppress_context__: the chained exception stays
    # reachable via __context__, so a crash reporter that walks the chain could
    # still print the provider input. Walk it here too.
    chained = error.__context__
    while chained is not None:
        parts.append(f"context {type(chained).__name__}: {chained!r}")
        chained = chained.__context__
    for frame in captured.stack:
        parts.append(f"{frame.filename}:{frame.lineno}: {frame.line}")
        if "cr_core" not in Path(frame.filename).parts:
            continue
        for name, value in (frame.locals or {}).items():
            parts.append(f"{frame.name}.{name}={value!r}")
    return "\n".join(parts)


def assert_no_leak(error):
    text = evidence(error)
    assert [item for item in SENTINELS if item in text] == []


def invalid_arguments():
    return dump({"claims": [{"kind": "bogus", "text": PROMPT, "citations": []}], "unknowns": []})


def test_unparsable_body_is_not_retained():
    assert_no_leak(rejected(lambda: decode_report(b'{"id":"' + BODY.encode(), config())))


def test_oversized_body_is_not_retained():
    oversized = BODY.encode() + (b"x" * 1024)
    oversized_config = GenerationConfig(max_response_bytes=1024, api_key=SecretStr(KEY))
    assert_no_leak(too_large(lambda: decode_report(oversized, oversized_config)))


def test_unexpected_model_echo_is_not_retained():
    assert_no_leak(rejected(lambda: decode_report(dump(envelope(model="other-model")), config())))


def test_rejected_tool_arguments_are_not_retained():
    body = dump(envelope(invalid_arguments().decode()))
    assert_no_leak(rejected(lambda: decode_report(body, config())))


def test_schema_fingerprint_never_carries_provider_text():
    """The added observation must stay structural: no prompt text, no body."""

    body = dump(envelope(invalid_arguments().decode()))
    error = rejected(lambda: decode_report(body, config()))
    fingerprint = error.safe_failure_value
    assert fingerprint == "1|claims.0.kind:literal_error"
    assert [item for item in SENTINELS if item in fingerprint] == []
    assert_no_leak(error)


def test_schema_rejection_does_not_chain_the_validation_error():
    """The pydantic error must not survive in __context__ (it holds `input`)."""

    body = dump(
        envelope(
            json.dumps(
                {
                    "claims": [
                        {
                            "kind": "extract",
                            "text": "x",
                            "citations": [{"evidence_id": "e1", "quote": BODY}],
                        }
                    ],
                    "unknowns": [],
                }
            )
        )
    )
    error = rejected(lambda: decode_report(body, config()))
    chain = []
    current = error.__context__
    while current is not None:
        chain.append(type(current).__name__)
        current = current.__context__
    assert chain == ["ValueError"]
    assert_no_leak(error)


def test_profile_decode_path_is_not_retained():
    body = dump(envelope(invalid_arguments().decode()))
    assert_no_leak(rejected(lambda: decode_profile_report(body, config())))


def test_v2_runtime_drops_prompt_and_key_from_rejected_traceback(monkeypatch):
    from cr_core.research import model_v2_runtime as runtime

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, *_args, **_kwargs):
            return None

    class Transport:
        async def send(self, payload, generation_config):
            assert payload == prepared_payload
            assert generation_config.model == ZHIPU_MODEL
            arguments = json.loads(invalid_arguments())
            arguments["sections"] = [
                {
                    "kind": "gap_report",
                    "items": [{"requirement_line": 1, "actions": [BODY], "evidence_ids": []}],
                }
            ]
            return dump(envelope(json.dumps(arguments), model=ZHIPU_MODEL))

    operation_id = uuid4()
    prepared_payload = b'{"prompt":"' + PROMPT.encode() + b'"}'
    prepared = SimpleNamespace(
        operation_id=operation_id,
        payload=prepared_payload,
        config={"model": ZHIPU_MODEL},
    )
    payload_sha256 = runtime.payload_sha256(prepared_payload)
    prepared_report = PreparedPreparationReport(
        {"goal": PROMPT},
        (),
        prepared_payload,
        payload_sha256,
        setup()[0],
    )
    lease = SimpleNamespace(owner="owner", fencing_token=1)
    permit = SimpleNamespace(
        operation_id=operation_id,
        payload_sha256=payload_sha256,
        network_deadline=datetime.now(timezone.utc) + timedelta(seconds=30),
        operation_started_at=datetime.now(timezone.utc),
        consume=lambda: None,
    )
    monkeypatch.setattr(runtime, "start_operation", lambda *_args, **_kwargs: permit)

    def transaction(*_args, operation_started_at):
        assert operation_started_at == permit.operation_started_at
        return Session()

    monkeypatch.setattr(runtime, "workspace_session", transaction)
    failures = []
    monkeypatch.setattr(runtime, "fail_operation", lambda *args: failures.append(args[-1]))

    async def invoke():
        return await runtime.execute_v2_once(
            None,
            None,
            lease,
            prepared,
            prepared_report,
            GenerationConfig(model=ZHIPU_MODEL, api_key=SecretStr(KEY)),
            Transport(),
            restore_quote=lambda _reference: "",
        )

    error = rejected(lambda: asyncio.run(invoke()))
    assert error.safe_failure_stage == "report_schema"
    assert failures == [REJECTED]
    assert_no_leak(error)
