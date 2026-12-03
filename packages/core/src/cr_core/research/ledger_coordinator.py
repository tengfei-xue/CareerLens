"""Explicit durable model-operation coordination.

This module is an opt-in library boundary. It is intentionally not imported by
the LangGraph worker, API, or existing deterministic graph.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid5

from sqlalchemy import Engine, text

from cr_core.research.generation import (
    SYSTEM_PROMPT,
    GenerationBudget,
    GenerationConfig,
    GenerationError,
    ModelReport,
    PreparedReport,
    ReportTransport,
    _strict_json,
    decode_report,
    prepare_report,
    report_draft,
    report_tool_schema,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.report import ReportDraft
from cr_core.research.tasks import RunLease
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.tenancy import WorkspaceContext, workspace_session


@dataclass(frozen=True)
class PreparedOperation:
    operation_id: UUID
    reused: bool
    payload: bytes
    binding: dict
    config: dict
    report: PreparedReport | None = None


@dataclass
class DurablePermit:
    operation_id: UUID
    permit_id: UUID
    network_deadline: datetime
    payload_sha256: str
    payload_bytes: int
    operation_started_at: datetime
    _consumed: bool = False

    def consume(self) -> None:
        if self._consumed:
            raise GenerationError("model_permit_consumed", outcome="not_sent")
        if self.network_deadline.timestamp() <= time.time():
            raise GenerationError("model_permit_expired", outcome="not_sent")
        self._consumed = True


def payload_sha256(payload: bytes) -> str:
    if not isinstance(payload, bytes) or not payload:
        raise ValueError("model_payload_invalid")
    return hashlib.sha256(payload).hexdigest()


def prepare_operation(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    *,
    config: dict,
    binding: dict,
    payload: bytes,
    evidence: tuple[dict, ...] = (),
) -> PreparedOperation:
    digest = payload_sha256(payload)
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text(
                "SELECT * FROM cr_model_prepare_operation(:run,CAST(:config AS jsonb),CAST(:binding AS jsonb),:payload,:size,CAST(:evidence AS jsonb))"
            ),
            {
                "run": run_id,
                "config": json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                "binding": json.dumps(binding, ensure_ascii=False, separators=(",", ":")),
                "payload": digest,
                "size": len(payload),
                "evidence": json.dumps(evidence, ensure_ascii=False, default=str),
            },
        ).one()
    return PreparedOperation(row.operation_id, row.reused, payload, binding, config)


def _check_operation_lease(session, lease: RunLease, operation_id: UUID, *, binding=None, outcome):
    # These columns and the stored binding are immutable. Read before acquiring locks
    # so validation does not introduce an operation -> task lock inversion.
    row = session.execute(
        text("SELECT task_id,run_id,binding_json FROM tool_operations WHERE id=:op"),
        {"op": operation_id},
    ).one_or_none()
    if (
        row is None
        or (row.task_id, row.run_id) != (lease.task_id, lease.run_id)
        or row.binding_json.get("task_id") != str(lease.task_id)
        or row.binding_json.get("run_id") != str(lease.run_id)
        or (binding is not None and binding != row.binding_json)
    ):
        raise GenerationError("model_lease_binding_mismatch", outcome=outcome)


def start_operation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    operation_id: UUID,
    *,
    prepared: PreparedOperation | None = None,
) -> DurablePermit:
    with workspace_session(engine, identity) as session:
        _check_operation_lease(session, lease, operation_id, outcome="not_sent")
        if prepared is not None:
            session.execute(
                text(
                    "SELECT cr_model_validate_start_binding(:operation,:run,CAST(:binding AS jsonb),CAST(:config AS jsonb),:hash,:size)"
                ),
                {
                    "operation": operation_id,
                    "run": lease.run_id,
                    "binding": json.dumps(prepared.binding),
                    "config": json.dumps(prepared.config),
                    "hash": payload_sha256(prepared.payload),
                    "size": len(prepared.payload),
                },
            )
        row = session.execute(
            text("SELECT * FROM cr_model_start_operation(:run,:operation,:owner,:fence)"),
            {
                "run": lease.run_id,
                "operation": operation_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
            },
        ).one()
        started_at = session.info["personal_data_operation_started_at"] or session.scalar(
            text("SELECT transaction_timestamp()")
        )
    return DurablePermit(
        operation_id,
        row.permit_id,
        row.network_deadline,
        row.payload_sha256,
        row.payload_bytes,
        started_at,
    )


def finish_operation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    permit: DurablePermit,
    result: dict,
    usage: dict | None,
    *,
    http_status: int | None = 200,
    provider_request_id: str | None = None,
    response: bytes | None = None,
) -> None:
    response_hash = hashlib.sha256(response).hexdigest() if response is not None else None
    with workspace_session(
        engine, identity, operation_started_at=permit.operation_started_at
    ) as session:
        _check_operation_lease(session, lease, permit.operation_id, outcome="unknown")
        session.execute(
            text(
                "SELECT cr_model_finish_operation(:operation,:owner,:fence,CAST(:result AS jsonb),CAST(:usage AS jsonb),:status,:request,:response)"
            ),
            {
                "operation": permit.operation_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "result": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                "usage": json.dumps(usage, ensure_ascii=False, separators=(",", ":")),
                "status": http_status,
                "request": provider_request_id,
                "response": response_hash,
            },
        )


def fail_operation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    permit: DurablePermit,
    error_code: str,
    *,
    http_status: int | None = None,
) -> None:
    with workspace_session(
        engine, identity, operation_started_at=permit.operation_started_at
    ) as session:
        _check_operation_lease(session, lease, permit.operation_id, outcome="unknown")
        session.execute(
            text("SELECT cr_model_fail_operation(:operation,:owner,:fence,:error,:status)"),
            {
                "operation": permit.operation_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "error": error_code,
                "status": http_status,
            },
        )


def unknown_operation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    permit: DurablePermit,
    error_code: str,
) -> None:
    with workspace_session(
        engine, identity, operation_started_at=permit.operation_started_at
    ) as session:
        session.execute(
            text("SELECT cr_model_unknown_operation(:operation,:owner,:fence,:error)"),
            {
                "operation": permit.operation_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "error": error_code,
            },
        )


def generation_binding(config: GenerationConfig, budget: GenerationBudget) -> dict:
    from decimal import Decimal

    def milliseconds(value: float) -> int:
        number = Decimal(str(value)) * 1000
        if number != number.to_integral_value():
            raise GenerationError("model_timeout_precision", outcome="not_sent")
        return int(number)

    return {
        "config_version": "model-config-v2",
        "provider": "deepseek",
        "model": config.model,
        "adapter_version": "deepseek-strict-report-v1",
        "report_schema": "research-report-v1",
        "prompt_version": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
        "schema_sha256": canonical_sha256(report_tool_schema()),
        "thinking": "disabled",
        "max_tokens": config.max_tokens,
        "max_request_bytes": config.max_request_bytes,
        "max_response_bytes": config.max_response_bytes,
        "total_timeout_ms": milliseconds(config.total_timeout),
        "connect_timeout_ms": milliseconds(config.connect_timeout),
        "io_timeout_ms": milliseconds(config.io_timeout),
        "max_evidence": config.max_evidence,
        "max_evidence_bytes": config.max_evidence_bytes,
        "max_total_evidence_bytes": config.max_total_evidence_bytes,
        "allow_network": config.allow_network,
        "max_requests": budget.max_requests,
        "max_input_bytes": budget.max_input_bytes,
        "max_output_tokens": budget.max_output_tokens,
    }


def _restore_all(engine, identity, report, objects, *, outcome):
    for ref in report.references:
        try:
            quote = read_evidence(engine, identity, objects, ref)
        except Exception:
            raise GenerationError("model_evidence_unavailable", outcome=outcome) from None
        if quote != ref.text:
            raise GenerationError("model_quote_mismatch", outcome=outcome)


def prepare_generation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    config: GenerationConfig,
    budget: GenerationBudget,
    references: tuple[EvidenceReference, ...],
    objects: SnapshotObjects | None,
) -> PreparedOperation:
    report = prepare_report(lease.goal, references, config, budget)
    _restore_all(engine, identity, report, objects, outcome="not_sent")
    cfg = generation_binding(config, budget)
    evidence = []
    with workspace_session(engine, identity) as session:
        account = session.execute(
            text(
                "SELECT account_id,plan_revision,plan_digest FROM model_run_budgets WHERE run_id=:r"
            ),
            {"r": lease.run_id},
        ).one()
        for ordinal, ref in enumerate(references, 1):
            row = session.execute(
                text("""SELECT v.content_hash source_sha256,v.manifest_sha256,c.content_hash chunk_sha256
                FROM source_versions v JOIN chunks c ON c.workspace_id=v.workspace_id AND c.source_version_id=v.id
                WHERE v.id=:v AND v.source_id=:s AND c.id=:c"""),
                {"v": ref.source_version_id, "s": ref.source_id, "c": ref.chunk_id},
            ).one()
            locator = ref.locator.model_dump(mode="json")
            evidence.append(
                {
                    "ordinal": ordinal,
                    "evidence_id": f"e{ordinal}",
                    "source_id": str(ref.source_id),
                    "source_version_id": str(ref.source_version_id),
                    "chunk_id": str(ref.chunk_id),
                    **dict(row._mapping),
                    "locator_json": locator,
                    "locator_sha256": canonical_sha256(locator),
                }
            )
    binding = {
        "version": "model-binding-v1",
        "workspace_id": str(identity.workspace_id),
        "task_id": str(lease.task_id),
        "run_id": str(lease.run_id),
        "account_id": str(account.account_id),
        "goal_sha256": hashlib.sha256(lease.goal.encode()).hexdigest(),
        "plan_revision": account.plan_revision,
        "plan_digest": account.plan_digest,
        "config_sha256": canonical_sha256(cfg),
        "payload_sha256": payload_sha256(report.payload),
        "evidence_sha256": canonical_sha256(evidence),
        "provider": "deepseek",
        "model": config.model,
        "endpoint": "deepseek-beta-chat-completions",
        "graph_version": "research-model-v2",
    }
    prepared = prepare_operation(
        engine,
        identity,
        lease.run_id,
        config=cfg,
        binding=binding,
        payload=report.payload,
        evidence=tuple(evidence),
    )
    return replace(prepared, report=report)


def _check_report_binding(engine, identity, operation_id, report):
    # Request text alone cannot distinguish two sources with identical content.
    with workspace_session(engine, identity) as session:
        rows = session.execute(
            text(
                "SELECT source_id,source_version_id,chunk_id,locator_json FROM tool_operation_evidence WHERE operation_id=:op ORDER BY ordinal"
            ),
            {"op": operation_id},
        ).all()
    expected = [
        (r.source_id, r.source_version_id, r.chunk_id, r.locator.model_dump(mode="json"))
        for r in report.references
    ]
    if [tuple(row) for row in rows] != expected:
        raise GenerationError("model_evidence_binding_mismatch", outcome="not_sent")


def _stable_draft(operation_id: UUID, report: PreparedReport, result: ModelReport) -> ReportDraft:
    # The caller restores ALL inputs. This mapping still applies the formal strict contract.
    draft = report_draft(report, result, lambda ref: ref.text)
    claims = tuple(
        replace(c, claim_id=uuid5(operation_id, str(i))) for i, c in enumerate(draft.claims, 1)
    )
    body = {
        **draft.body,
        "claims": [
            {**item, "id": str(c.claim_id)}
            for item, c in zip(draft.body["claims"], claims, strict=True)
        ],
    }
    return ReportDraft(body, claims)


def reuse_result(
    engine: Engine,
    identity: WorkspaceContext,
    operation_id: UUID,
    *,
    binding: dict,
    config: dict,
    payload: bytes,
    lease: RunLease,
    report: PreparedReport,
    objects: SnapshotObjects | None,
) -> ReportDraft | None:
    with workspace_session(engine, identity) as session:
        _check_operation_lease(session, lease, operation_id, binding=binding, outcome="not_sent")
    if payload != report.payload or payload_sha256(payload) != binding.get("payload_sha256"):
        raise GenerationError("model_payload_mismatch", outcome="not_sent")
    _restore_all(engine, identity, report, objects, outcome="not_sent")
    _check_report_binding(engine, identity, operation_id, report)
    with workspace_session(engine, identity) as session:
        value = session.scalar(
            text(
                "SELECT cr_model_reuse_operation(:operation,CAST(:binding AS jsonb),:payload,CAST(:config AS jsonb),:owner,:fence)"
            ),
            {
                "operation": operation_id,
                "binding": json.dumps(binding),
                "payload": payload_sha256(payload),
                "config": json.dumps(config),
                "owner": lease.owner,
                "fence": lease.fencing_token,
            },
        )
    if value is None:
        return None
    try:
        draft = _stable_draft(
            operation_id, report, ModelReport.model_validate(value["model_report"])
        )
        if draft.body != value["draft"]:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise GenerationError("model_result_invalid", outcome="not_sent") from None
    _restore_all(engine, identity, report, objects, outcome="not_sent")
    return draft


def _validate_send(prepared, config, budget):
    if prepared.config != generation_binding(config, budget) or not config.allow_network:
        raise GenerationError("model_config_mismatch", outcome="not_sent")
    key = config.api_key.get_secret_value() if config.api_key is not None else ""
    if not key or len(key) > 4096 or any(not 33 <= ord(c) <= 126 for c in key):
        raise GenerationError("model_key_invalid", outcome="not_sent")
    if prepared.report is None or prepared.payload != prepared.report.payload:
        raise GenerationError("model_payload_mismatch", outcome="not_sent")
    if (
        prepared.payload
        != prepare_report(prepared.report.goal, prepared.report.references, config, budget).payload
    ):
        raise GenerationError("model_payload_mismatch", outcome="not_sent")
    if payload_sha256(prepared.payload) != prepared.binding.get(
        "payload_sha256"
    ) or canonical_sha256(prepared.config) != prepared.binding.get("config_sha256"):
        raise GenerationError("model_binding_mismatch", outcome="not_sent")


async def execute_once(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    prepared: PreparedOperation,
    transport: ReportTransport,
    generation_config: GenerationConfig,
    budget: GenerationBudget,
    *,
    objects: SnapshotObjects | None = None,
) -> ReportDraft:
    """Formal opt-in strict report call. HTTP is outside all DB transactions."""
    _validate_send(prepared, generation_config, budget)
    _restore_all(engine, identity, prepared.report, objects, outcome="not_sent")
    _check_report_binding(engine, identity, prepared.operation_id, prepared.report)
    # No permit escapes until the OUTER COMMIT is confirmed. Unknown COMMIT never sends.
    permit = start_operation(engine, identity, lease, prepared.operation_id, prepared=prepared)
    try:
        if permit.payload_sha256 != payload_sha256(prepared.payload) or permit.payload_bytes != len(
            prepared.payload
        ):
            raise GenerationError("model_payload_mismatch", outcome="unknown")
        remaining = permit.network_deadline.timestamp() - time.time()
        async with asyncio.timeout(max(0, remaining)):
            with workspace_session(
                engine, identity, operation_started_at=permit.operation_started_at
            ) as session:
                session.execute(
                    text(
                        "SELECT cr_model_before_send(:op,:owner,:fence,:hash,:size,CAST(:cfg AS jsonb))"
                    ),
                    {
                        "op": permit.operation_id,
                        "owner": lease.owner,
                        "fence": lease.fencing_token,
                        "hash": payload_sha256(prepared.payload),
                        "size": len(prepared.payload),
                        "cfg": json.dumps(prepared.config),
                    },
                )
            permit.consume()
            body = await transport.send(prepared.payload, generation_config)
            result = decode_report(body, generation_config)
            _restore_all(engine, identity, prepared.report, objects, outcome="rejected")
            draft = _stable_draft(prepared.operation_id, prepared.report, result)
            envelope = _strict_json(body)
            raw_usage = envelope.get("usage")
            usage = {}
            if (
                isinstance(raw_usage, dict)
                and all(
                    type(raw_usage.get(k)) is int and raw_usage[k] >= 0
                    for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                )
                and raw_usage["total_tokens"]
                == raw_usage["prompt_tokens"] + raw_usage["completion_tokens"]
            ):
                usage = {
                    "input_tokens": raw_usage["prompt_tokens"],
                    "output_tokens": raw_usage["completion_tokens"],
                }
            finish_operation(
                engine,
                identity,
                lease,
                permit,
                {"draft": draft.body, "model_report": result.model_dump(mode="json")},
                usage,
                response=body,
            )
            return draft
    except TimeoutError as exc:
        # The outer absolute deadline fired. It must not be reported as an
        # unexplained unknown result: the request was cut by our own budget.
        try:
            unknown_operation(engine, identity, lease, permit, "model_timeout_unknown")
        except Exception:
            body = prepared = generation_config = transport = result = draft = envelope = (
                raw_usage
            ) = None
            exc = None
            raise GenerationError("model_state_write_failed", outcome="unknown") from None
        body = prepared = generation_config = transport = result = draft = envelope = raw_usage = (
            None
        )
        exc = None
        raise GenerationError("model_timeout_unknown", outcome="unknown") from None
    except BaseException as exc:
        # Failed diagnostic persistence leaves STARTED blocking further calls.
        try:
            if isinstance(exc, GenerationError) and exc.outcome in {"not_sent", "rejected"}:
                fail_operation(engine, identity, lease, permit, exc.code)
            else:
                unknown_operation(engine, identity, lease, permit, "model_result_unknown")
        except Exception:
            if isinstance(exc, asyncio.CancelledError):
                raise exc
            body = prepared = generation_config = transport = result = draft = envelope = (
                raw_usage
            ) = None
            exc = None
            raise GenerationError("model_state_write_failed", outcome="unknown") from None
        if isinstance(exc, (GenerationError, asyncio.CancelledError)):
            body = prepared = generation_config = transport = result = draft = envelope = (
                raw_usage
            ) = None
            exc = None
            raise
        body = prepared = generation_config = transport = result = draft = envelope = raw_usage = (
            None
        )
        exc = None
        raise GenerationError("model_result_unknown", outcome="unknown") from None
