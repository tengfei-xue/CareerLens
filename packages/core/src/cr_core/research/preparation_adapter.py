"""Versioned, consent-bound preparation request/response adapter."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from cr_core.research import generation, model_preparation, model_v2
from cr_core.research.generation import (
    GenerationBudget,
    GenerationConfig,
    GenerationError,
    PreparedReport,
    decode_report,
    report_tool_schema,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.model_preparation import (
    PREPARATION_SYSTEM_PROMPT,
    ModelPreparationReport,
    preparation_input,
    preparation_report_draft,
)
from cr_core.research.model_v2 import (
    PROFILE_SYSTEM_PROMPT,
    PreparedProfileReport,
    _envelope,
    prepare_profile_report,
)
from cr_core.research.preparation_context import PreparationContext

ADAPTER_VERSION = "deepseek-strict-preparation-report-v3"
PAYLOAD_VERSION = "preparation-report-payload-v3"
SYSTEM_PROMPT = PROFILE_SYSTEM_PROMPT + " " + PREPARATION_SYSTEM_PROMPT


def preparation_artifact_hashes() -> dict[str, str]:
    """Pin the executable builder dependencies as well as prompt and tool schema."""
    return {
        "prompt_version": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
        "schema_sha256": canonical_sha256(report_tool_schema(report_type=ModelPreparationReport)),
        "payload_builder_sha256": canonical_sha256(
            {
                module.__name__: hashlib.sha256(
                    Path(module.__file__).read_bytes().replace(b"\r\n", b"\n")
                ).hexdigest()
                for module in (generation, model_preparation, model_v2)
            }
            | {
                "adapter": hashlib.sha256(
                    Path(__file__).read_bytes().replace(b"\r\n", b"\n")
                ).hexdigest()
            }
        ),
    }


@dataclass(frozen=True)
class PreparedPreparationReport(PreparedProfileReport):
    context: PreparationContext


def prepare_preparation_report(
    snapshot: ModelPlanSnapshot,
    references,
    config: GenerationConfig,
    budget: GenerationBudget,
    context: PreparationContext,
    *,
    authorization_config: dict,
) -> PreparedPreparationReport:
    processing = snapshot.plan.model_consent.processing
    hashes = preparation_artifact_hashes()
    if (
        snapshot.preparation != context.binding
        or processing.adapter_version != ADAPTER_VERSION
        or processing.payload_version != PAYLOAD_VERSION
        or authorization_config.get("adapter_version") != ADAPTER_VERSION
        or authorization_config.get("payload_version") != PAYLOAD_VERSION
        or any(authorization_config.get(key) != value for key, value in hashes.items())
        or processing.prompt_sha256 != hashes["prompt_version"]
        or processing.tool_schema_sha256 != hashes["schema_sha256"]
        or snapshot.plan.model_consent.config_digest != canonical_sha256(authorization_config)
    ):
        raise GenerationError("model_config_mismatch", outcome="not_sent")
    base = prepare_profile_report(snapshot, references, config, budget)
    if any(
        ref.source_version_id not in context.binding.source_version_ids for ref in base.references
    ):
        raise GenerationError("model_evidence_binding_mismatch", outcome="not_sent")
    document = {**base.document, "preparation": preparation_input(context)}
    payload = _envelope(
        document, config, system_prompt=SYSTEM_PROMPT, report_type=ModelPreparationReport
    )
    if len(payload) > config.max_request_bytes:
        raise GenerationError("model_input_too_large", outcome="not_sent")
    if len(payload) > budget.max_input_bytes:
        raise GenerationError("model_budget_exceeded", outcome="not_sent")
    return PreparedPreparationReport(
        document, base.references, payload, hashlib.sha256(payload).hexdigest(), context
    )


def decode_preparation_report(
    response: bytes,
    config: GenerationConfig,
    *,
    section_kinds: tuple[str, ...] | None = None,
) -> ModelPreparationReport:
    try:
        return decode_report(
            response,
            config,
            report_type=ModelPreparationReport,
            shape_tolerance=True,
            section_kinds=section_kinds,
        )
    except Exception:
        response = None
        raise


def draft_preparation_report(
    prepared: PreparedPreparationReport, result: ModelPreparationReport, restore_quote
):
    base = PreparedReport(prepared.document["goal"], prepared.references, prepared.payload)
    return preparation_report_draft(
        base, result, prepared.context, restore_quote, adapter=ADAPTER_VERSION
    )
