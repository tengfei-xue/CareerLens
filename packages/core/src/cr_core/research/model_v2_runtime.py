"""Durable execution helpers for the bounded ``research-model-v2`` graph."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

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
from cr_core.research.model_inspection import existing_unknown_operation
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_v2 import (
    PreparedProfileReport,
    checkpoint_state,
    decode_profile_report,
    evidence_items,
    prepare_profile_report,
    profile_report_draft,
    read_evidence_seal,
    seal_evidence,
)
from cr_core.research.report import ReportDraft, ReportError, load_published_report
from cr_core.research.tasks import ResearchTaskError, RunLease, assert_run_continues
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.tenancy import WorkspaceContext, workspace_session


class ModelTransport(Protocol):
    async def send(self, payload: bytes, config: GenerationConfig) -> bytes: ...


CheckpointCallback = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class V2ExecutionResult:
    report_id: UUID | None
    operation_id: UUID | None
    status: str
    error_code: str | None = None


def published_v2_result(
    engine: Engine, identity: WorkspaceContext, run_id: UUID
) -> V2ExecutionResult | None:
    try:
        published = load_published_report(engine, identity, run_id)
    except ReportError as exc:
        if exc.code != "report_not_found":
            raise
        return None
    return V2ExecutionResult(published["report_id"], published["operation_id"], "succeeded")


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


def validate_recovery_bindings(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    state: dict[str, Any],
    seal_id: UUID | None,
) -> None:
    if state["evidence_set_id"] is not None:
        if seal_id is None or state["evidence_set_id"] != str(seal_id):
            raise ResearchTaskError("model_checkpoint_incompatible")
        items = read_evidence_seal(engine, identity, seal_id)
        sources = list(dict.fromkeys(str(item["source_version_id"]) for item in items))
        chunks = [str(item["chunk_id"]) for item in items]
        if state["source_version_ids"] != sources or state["evidence_chunk_ids"] != chunks:
            raise ResearchTaskError("model_checkpoint_incompatible")
    if state["model_operation_id"] is not None:
        operation = _operation(engine, identity, lease.run_id)
        if operation is None or state["model_operation_id"] != str(operation["id"]):
            raise ResearchTaskError("model_checkpoint_incompatible")
    if state["report_id"] is not None:
        published = published_v2_result(engine, identity, lease.run_id)
        if published is None or state["report_id"] != str(published.report_id):
            raise ResearchTaskError("model_checkpoint_incompatible")


def _checkpoint(
    callback: CheckpointCallback | None,
    identity: WorkspaceContext,
    lease: RunLease,
    snapshot: ModelPlanSnapshot,
    step: str,
    *,
    references: tuple[EvidenceReference, ...] = (),
    evidence_set_id: UUID | None = None,
    operation_id: UUID | None = None,
    report_id: UUID | None = None,
    error_code: str | None = None,
) -> None:
    if callback is None:
        return
    source_version_ids = list(dict.fromkeys(str(ref.source_version_id) for ref in references))
    evidence_chunk_ids = list(dict.fromkeys(str(ref.chunk_id) for ref in references))
    callback(
        step,
        checkpoint_state(
            workspace_id=str(identity.workspace_id),
            task_id=str(lease.task_id),
            run_id=str(lease.run_id),
            plan_revision=snapshot.plan.revision,
            plan_digest=model_plan_digest(snapshot),
            source_version_ids=source_version_ids,
            evidence_set_id=str(evidence_set_id) if evidence_set_id else None,
            evidence_chunk_ids=evidence_chunk_ids,
            model_operation_id=str(operation_id) if operation_id else None,
            result_operation_id=str(operation_id) if operation_id else None,
            report_id=str(report_id) if report_id else None,
            step_id=step,
            error_code=error_code,
        ),
    )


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


def _control_denial(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> str | None:
    """Translate a publish authorization denial caused by task control only."""

    with workspace_session(engine, identity) as session:
        row = session.execute(
            text(
                """
                SELECT t.cancel_requested,t.pause_requested
                FROM research_tasks t JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.id=:task AND r.id=:run
                """
            ),
            {"workspace": identity.workspace_id, "task": lease.task_id, "run": lease.run_id},
        ).one_or_none()
    if row is None:
        return None
    if row.cancel_requested:
        return "task_cancelled"
    if row.pause_requested:
        return "task_paused"
    return None


def _publish(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    operation_id: UUID,
    evidence_set_id: UUID,
) -> dict[str, Any]:
    result_hash = operation_result_hash(engine, identity, operation_id)
    try:
        return publish_v2(engine, identity, lease, operation_id, result_hash, evidence_set_id)
    except DBAPIError as exc:
        # A pause/cancel that wins the race is a control outcome, not a model
        # failure: keep the SUCCEEDED operation and let the caller close the run.
        # Only the frozen 0021 publish authorization denial may be reclassified;
        # any other database error is surfaced unchanged.
        orig = exc.orig
        if (
            getattr(orig, "sqlstate", None) == "42501"
            and getattr(getattr(orig, "diag", None), "message_primary", None)
            == "model publish authorization denied"
        ):
            code = _control_denial(engine, identity, lease)
            if code is not None:
                raise ResearchTaskError(code) from None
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
    checkpoint: CheckpointCallback | None = None,
) -> V2ExecutionResult:
    snapshot = _snapshot(lease)
    published = published_v2_result(engine, identity, lease.run_id)
    if published is not None:
        return published
    unknown = existing_unknown_operation(engine, identity, lease)
    if unknown is not None:
        return V2ExecutionResult(None, unknown, "reconciling", "model_result_unknown")
    _checkpoint(checkpoint, identity, lease, snapshot, "prepare_run", references=references or ())
    seal_id = sealed_evidence_id(engine, identity, lease.run_id)
    if seal_id is None:
        # A control request must win before a new seal is created.  Recovery
        # with an existing seal remains read-only and may proceed to classify
        # UNKNOWN or reuse a publication after the old lease was released.
        assert_run_continues(engine, identity, lease, time.monotonic())
        if not references:
            _checkpoint(
                checkpoint,
                identity,
                lease,
                snapshot,
                "checkpoint_finalize",
                error_code="model_evidence_missing",
            )
            raise GenerationError("model_evidence_missing", outcome="not_sent")
        seal_id = seal_evidence(engine, identity, lease, references)
    sealed_refs = restore_from_seal(engine, identity, seal_id, objects)
    _checkpoint(
        checkpoint,
        identity,
        lease,
        snapshot,
        "seal_evidence",
        references=sealed_refs,
        evidence_set_id=seal_id,
    )
    operation = _operation(engine, identity, lease.run_id)
    if operation is None:
        # The first paid operation still requires an active control lease.  The
        # SQL coordinator remains the final race guard for a request arriving
        # after this check.
        assert_run_continues(engine, identity, lease, time.monotonic())
        prepared, prepared_report, generation_config, _ = _prepare(
            engine, identity, lease, snapshot, sealed_refs
        )
        operation_id = prepared.operation_id
        _checkpoint(
            checkpoint,
            identity,
            lease,
            snapshot,
            "prepare_operation",
            references=sealed_refs,
            evidence_set_id=seal_id,
            operation_id=operation_id,
        )
    else:
        operation_id = operation["id"]
        if operation["status"] == "UNKNOWN":
            # The UNKNOWN commit already classified this operation, and when it was
            # the first commit it also released the lease and made reconciling
            # authoritative. Re-checkpointing the classification would need that
            # released lease, so the write could only fail and mask the outcome.
            return V2ExecutionResult(None, operation_id, "reconciling", "model_result_unknown")
        if operation["status"] == "SUCCEEDED":
            _checkpoint(
                checkpoint,
                identity,
                lease,
                snapshot,
                "reuse",
                references=sealed_refs,
                evidence_set_id=seal_id,
                operation_id=operation_id,
            )
            published = _publish(engine, identity, lease, operation_id, seal_id)
            report_id = UUID(published["report_id"])
            try:
                _checkpoint(
                    checkpoint,
                    identity,
                    lease,
                    snapshot,
                    "return_published",
                    references=sealed_refs,
                    evidence_set_id=seal_id,
                    operation_id=operation_id,
                    report_id=report_id,
                )
            except Exception:
                try:
                    load_published_report(engine, identity, lease.run_id)
                except Exception:
                    raise
            return V2ExecutionResult(report_id, operation_id, "succeeded")
        if operation["status"] == "FAILED":
            _checkpoint(
                checkpoint,
                identity,
                lease,
                snapshot,
                "checkpoint_finalize",
                references=sealed_refs,
                evidence_set_id=seal_id,
                operation_id=operation_id,
                error_code=operation.get("error_code") or "model_result_invalid",
            )
            return V2ExecutionResult(
                None, operation_id, "failed", operation.get("error_code") or "model_result_invalid"
            )
        if operation["status"] != "PREPARED":
            return V2ExecutionResult(None, operation_id, operation["status"].lower())
        assert_run_continues(engine, identity, lease, time.monotonic())
        prepared, prepared_report, generation_config, _ = _prepare(
            engine, identity, lease, snapshot, sealed_refs
        )
    _checkpoint(
        checkpoint,
        identity,
        lease,
        snapshot,
        "invoke_model",
        references=sealed_refs,
        evidence_set_id=seal_id,
        operation_id=operation_id,
    )
    try:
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
                    read_evidence(engine, identity, objects, ref)
                    if objects is not None
                    else ref.text
                )
            ),
        )
    except GenerationError as exc:
        if exc.outcome != "unknown":
            _checkpoint(
                checkpoint,
                identity,
                lease,
                snapshot,
                "checkpoint_finalize",
                references=sealed_refs,
                evidence_set_id=seal_id,
                operation_id=operation_id,
                error_code=exc.code,
            )
        # An unknown outcome is already committed to the ledger as UNKNOWN by the
        # send that lost its response. Checkpointing it would need the lease that
        # commit released, so the write could only fail and hide the result.
        raise
    del draft
    _checkpoint(
        checkpoint,
        identity,
        lease,
        snapshot,
        "finalize",
        references=sealed_refs,
        evidence_set_id=seal_id,
        operation_id=operation_id,
    )
    published = _publish(engine, identity, lease, operation_id, seal_id)
    report_id = UUID(published["report_id"])
    try:
        _checkpoint(
            checkpoint,
            identity,
            lease,
            snapshot,
            "return_published",
            references=sealed_refs,
            evidence_set_id=seal_id,
            operation_id=operation_id,
            report_id=report_id,
        )
    except Exception:
        try:
            load_published_report(engine, identity, lease.run_id)
        except Exception:
            raise
    return V2ExecutionResult(report_id, operation_id, "succeeded")
