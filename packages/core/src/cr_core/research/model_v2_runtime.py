"""Durable execution helpers for the bounded ``research-model-v2`` graph."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.generation import GenerationBudget, GenerationConfig, GenerationError
from cr_core.research.ledger_coordinator import (
    PreparedOperation,
    fail_operation,
    finish_operation,
    payload_sha256,
    prepare_operation,
    start_operation,
    unknown_operation,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.model_v2 import (
    PreparedProfileReport,
    decode_profile_report,
    evidence_items,
    prepare_profile_report,
    profile_report_draft,
    read_evidence_seal,
    seal_evidence,
)
from cr_core.research.report import ReportDraft
from cr_core.research.tasks import RunLease
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.tenancy import WorkspaceContext, workspace_session


class ModelTransport(Protocol):
    async def send(self, payload: bytes, config: GenerationConfig) -> bytes: ...


@dataclass(frozen=True)
class V2ExecutionResult:
    report_id: UUID | None
    operation_id: UUID | None
    status: str
    error_code: str | None = None


def _snapshot(lease: RunLease) -> ModelPlanSnapshot:
    return ModelPlanSnapshot.model_validate(lease.input_snapshot)


def _generation_config(config: dict[str, Any]) -> GenerationConfig:
    # The consent record controls the durable binding. Network access is supplied
    # by the explicit transport boundary and is never enabled by the snapshot.
    return GenerationConfig(
        allow_network=False,
        model=config["model"],
        max_tokens=config["max_tokens"],
        max_request_bytes=config["max_request_bytes"],
        max_response_bytes=config["max_response_bytes"],
        max_evidence=config["max_evidence"],
        max_evidence_bytes=config["max_evidence_bytes"],
        max_total_evidence_bytes=config["max_total_evidence_bytes"],
        connect_timeout=config["connect_timeout_ms"] / 1000,
        io_timeout=config["io_timeout_ms"] / 1000,
        total_timeout=config["total_timeout_ms"] / 1000,
    )


def _generation_budget(snapshot: ModelPlanSnapshot) -> GenerationBudget:
    quota = snapshot.plan.model_consent.quota
    limits = snapshot.plan.model_consent.limits
    return GenerationBudget(
        max_requests=quota.request_limit,
        max_input_bytes=limits.payload_bytes,
        max_output_tokens=limits.output_ceiling,
    )


def _references_for_seal(
    engine: Engine, identity: WorkspaceContext, seal_id: UUID
) -> tuple[EvidenceReference, ...]:
    with workspace_session(engine, identity) as session:
        rows = (
            session.execute(
                text(
                    """
                SELECT i.source_id,i.source_version_id,i.chunk_id,c.text,c.locator_json
                FROM model_run_evidence_seal_items i
                JOIN chunks c ON c.workspace_id=i.workspace_id
                  AND c.source_version_id=i.source_version_id AND c.id=i.chunk_id
                WHERE i.workspace_id=:workspace AND i.seal_id=:seal
                ORDER BY i.ordinal
                """
                ),
                {"workspace": identity.workspace_id, "seal": seal_id},
            )
            .mappings()
            .all()
        )
    return tuple(
        EvidenceReference(
            source_id=row["source_id"],
            source_version_id=row["source_version_id"],
            chunk_id=row["chunk_id"],
            text=row["text"],
            locator=row["locator_json"],
        )
        for row in rows
    )


def _operation(engine: Engine, identity: WorkspaceContext, run_id: UUID) -> dict[str, Any] | None:
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text(
                    """
                SELECT id,status,config_sha256,operation_config_json,binding_json,
                       payload_sha256,payload_bytes,result_sha256,result_json,error_code
                FROM tool_operations
                WHERE workspace_id=:workspace AND run_id=:run
                  AND operation_slot='report.generate.v1'
                """
                ),
                {"workspace": identity.workspace_id, "run": run_id},
            )
            .mappings()
            .one_or_none()
        )
    return dict(row) if row is not None else None


def _account_binding(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    config: dict[str, Any],
    payload: bytes,
    evidence: tuple[dict[str, Any], ...],
) -> dict[str, Any]:
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text(
                """
            SELECT account_id,plan_revision,plan_digest
            FROM model_run_budgets
            WHERE workspace_id=:workspace AND run_id=:run AND task_id=:task
            """
            ),
            {"workspace": identity.workspace_id, "run": lease.run_id, "task": lease.task_id},
        ).one()
    return {
        "version": "model-binding-v1",
        "workspace_id": str(identity.workspace_id),
        "task_id": str(lease.task_id),
        "run_id": str(lease.run_id),
        "account_id": str(row.account_id),
        "goal_sha256": hashlib.sha256(lease.goal.encode()).hexdigest(),
        "plan_revision": row.plan_revision,
        "plan_digest": row.plan_digest,
        "config_sha256": canonical_sha256(config),
        "payload_sha256": payload_sha256(payload),
        "evidence_sha256": canonical_sha256(list(evidence)),
        "provider": "deepseek",
        "model": config["model"],
        "endpoint": "deepseek-beta-chat-completions",
        "graph_version": "research-model-v2",
    }


def _prepare(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    snapshot: ModelPlanSnapshot,
    references: tuple[EvidenceReference, ...],
) -> tuple[PreparedOperation, PreparedProfileReport, GenerationConfig, GenerationBudget]:
    with workspace_session(engine, identity) as session:
        config = dict(
            session.execute(
                text(
                    """
                SELECT config_json
                FROM model_run_consents
                WHERE workspace_id=:workspace AND run_id=:run
                """
                ),
                {"workspace": identity.workspace_id, "run": lease.run_id},
            ).scalar_one()
        )
    generation_config = _generation_config(config)
    budget = _generation_budget(snapshot)
    prepared_report = prepare_profile_report(snapshot, references, generation_config, budget)
    _, items = evidence_items(engine, identity, references)
    binding = _account_binding(
        engine, identity, lease, config, prepared_report.payload, tuple(items)
    )
    prepared = prepare_operation(
        engine,
        identity,
        lease.run_id,
        config=config,
        binding=binding,
        payload=prepared_report.payload,
        evidence=tuple(items),
    )
    return prepared, prepared_report, generation_config, budget


def _usage(body: bytes) -> dict[str, int]:
    try:
        envelope = json.loads(body)
        usage = envelope.get("usage")
        if (
            isinstance(usage, dict)
            and all(
                type(usage.get(key)) is int and usage[key] >= 0
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            )
            and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
        ):
            return {
                "input_tokens": usage["prompt_tokens"],
                "output_tokens": usage["completion_tokens"],
            }
    except (TypeError, ValueError, AttributeError):
        pass
    return {}


async def execute_v2_once(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    prepared: PreparedOperation,
    prepared_report: PreparedProfileReport,
    generation_config: GenerationConfig,
    transport: ModelTransport,
    *,
    restore_quote,
) -> ReportDraft:
    permit = start_operation(engine, identity, lease, prepared.operation_id, prepared=prepared)
    try:
        if permit.payload_sha256 != payload_sha256(prepared.payload):
            raise GenerationError("model_payload_mismatch", outcome="unknown")
        with workspace_session(engine, identity) as session:
            session.execute(
                text(
                    """
                SELECT cr_model_before_send(:operation,:owner,:fence,:hash,:size,CAST(:config AS jsonb))
                """
                ),
                {
                    "operation": permit.operation_id,
                    "owner": lease.owner,
                    "fence": lease.fencing_token,
                    "hash": payload_sha256(prepared.payload),
                    "size": len(prepared.payload),
                    "config": json.dumps(prepared.config, separators=(",", ":")),
                },
            )
        permit.consume()
        remaining = permit.network_deadline.timestamp() - time.time()
        async with asyncio.timeout(max(0.0, remaining)):
            body = await transport.send(prepared.payload, generation_config)
        result = decode_profile_report(body, generation_config)
        draft = profile_report_draft(prepared_report, result, restore_quote)
        finish_operation(
            engine,
            identity,
            lease,
            permit,
            {"draft": draft.body, "model_report": result.model_dump(mode="json")},
            _usage(body),
            response=body,
        )
        return draft
    except BaseException as exc:
        try:
            if isinstance(exc, GenerationError) and exc.outcome in {"not_sent", "rejected"}:
                fail_operation(engine, identity, lease, permit, exc.code)
            else:
                unknown_operation(engine, identity, lease, permit, "model_result_unknown")
        except Exception:
            raise GenerationError("model_state_write_failed", outcome="unknown") from None
        raise


def publish_v2(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    operation_id: UUID,
    result_hash: str,
    evidence_set_id: UUID,
) -> dict[str, Any]:
    items = read_evidence_seal(engine, identity, evidence_set_id)
    with workspace_session(engine, identity) as session:
        return session.scalar(
            text(
                """
            SELECT cr_model_publish_report(
                :run,:operation,:result_hash,:owner,:fence,CAST(:manifest AS jsonb))
            """
            ),
            {
                "run": lease.run_id,
                "operation": operation_id,
                "result_hash": result_hash,
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "manifest": json.dumps(
                    list(items), ensure_ascii=False, separators=(",", ":"), default=str
                ),
            },
        )


def sealed_evidence_id(engine: Engine, identity: WorkspaceContext, run_id: UUID) -> UUID | None:
    with workspace_session(engine, identity) as session:
        return session.scalar(
            text(
                """
            SELECT id FROM model_run_evidence_seals
            WHERE workspace_id=:workspace AND run_id=:run
            """
            ),
            {"workspace": identity.workspace_id, "run": run_id},
        )


def operation_result_hash(engine: Engine, identity: WorkspaceContext, operation_id: UUID) -> str:
    with workspace_session(engine, identity) as session:
        value = session.scalar(
            text(
                "SELECT result_sha256 FROM tool_operations WHERE workspace_id=:workspace AND id=:operation"
            ),
            {"workspace": identity.workspace_id, "operation": operation_id},
        )
    if not value:
        raise GenerationError("model_result_invalid", outcome="not_sent")
    return value


def restore_from_seal(
    engine: Engine,
    identity: WorkspaceContext,
    seal_id: UUID,
    objects: SnapshotObjects | None,
) -> tuple[EvidenceReference, ...]:
    references = _references_for_seal(engine, identity, seal_id)
    if objects is not None:
        for reference in references:
            read_evidence(engine, identity, objects, reference)
    return references


async def run_v2_once(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    transport: ModelTransport,
    *,
    references: tuple[EvidenceReference, ...] | None = None,
    objects: SnapshotObjects | None = None,
) -> V2ExecutionResult:
    snapshot = _snapshot(lease)
    seal_id = sealed_evidence_id(engine, identity, lease.run_id)
    if seal_id is None:
        if not references:
            raise GenerationError("model_evidence_missing", outcome="not_sent")
        seal_id = seal_evidence(engine, identity, lease, references)
    sealed_refs = restore_from_seal(engine, identity, seal_id, objects)
    operation = _operation(engine, identity, lease.run_id)
    if operation is None:
        prepared, prepared_report, generation_config, _ = _prepare(
            engine, identity, lease, snapshot, sealed_refs
        )
        operation_id = prepared.operation_id
    else:
        operation_id = operation["id"]
        if operation["status"] == "UNKNOWN":
            return V2ExecutionResult(None, operation_id, "reconciling", "model_result_unknown")
        if operation["status"] == "SUCCEEDED":
            result_hash = operation_result_hash(engine, identity, operation_id)
            published = publish_v2(engine, identity, lease, operation_id, result_hash, seal_id)
            return V2ExecutionResult(UUID(published["report_id"]), operation_id, "succeeded")
        if operation["status"] != "PREPARED":
            return V2ExecutionResult(None, operation_id, operation["status"].lower())
        prepared, prepared_report, generation_config, _ = _prepare(
            engine, identity, lease, snapshot, sealed_refs
        )
    draft = await execute_v2_once(
        engine,
        identity,
        lease,
        prepared,
        prepared_report,
        generation_config,
        transport,
        restore_quote=(
            lambda ref: (
                read_evidence(engine, identity, objects, ref) if objects is not None else ref.text
            )
        ),
    )
    del draft
    result_hash = operation_result_hash(engine, identity, operation_id)
    published = publish_v2(engine, identity, lease, operation_id, result_hash, seal_id)
    return V2ExecutionResult(UUID(published["report_id"]), operation_id, "succeeded")
