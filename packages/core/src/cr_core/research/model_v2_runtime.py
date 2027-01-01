"""Durable execution helpers for the bounded ``research-model-v2`` graph."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol
from uuid import UUID

from langgraph.graph import END
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.config import get_settings
from cr_core.model_provider_store import active_model_provider
from cr_core.research.byok import byok_route_matches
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
from cr_core.research.model_planning import ConsentConfig, ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_providers import configured_route, route_for
from cr_core.research.model_v2 import (
    ADAPTER_VERSION as PROFILE_ADAPTER,
)
from cr_core.research.model_v2 import (
    PreparedProfileReport,
    build_model_v2_graph,
    checkpoint_state,
    decode_profile_report,
    evidence_items,
    prepare_profile_report,
    profile_report_draft,
    read_evidence_seal,
    seal_evidence,
)
from cr_core.research.preparation_adapter import (
    ADAPTER_VERSION as PREPARATION_ADAPTER,
)
from cr_core.research.preparation_adapter import (
    PreparedPreparationReport,
    decode_preparation_report,
    draft_preparation_report,
    prepare_preparation_report,
)
from cr_core.research.preparation_answer_adapter import (
    ADAPTER_VERSION as ANSWER_ADAPTER,
)
from cr_core.research.preparation_answer_adapter import (
    PreparedAnsweredReport,
    draft_answered_report,
    prepare_answered_report,
)
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION as BATCH_ANSWER_ADAPTER,
)
from cr_core.research.preparation_batch_adapter import (
    PreparedBatchedPreparationReport,
    decode_batched_preparation_report,
    draft_batched_preparation_report,
    prepare_batched_preparation_report,
)
from cr_core.research.preparation_context import load_preparation_context
from cr_core.research.report import ReportDraft, ReportError, load_published_report
from cr_core.research.tasks import (
    ResearchTaskError,
    RunLease,
    assert_run_continues,
)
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


def _identity_model_api_key(
    engine: Engine, identity: WorkspaceContext, provider: str
) -> SecretStr | None:
    from cr_core.model_credentials import ModelCredentialError, load_model_credential

    try:
        value = load_model_credential(engine, identity, get_settings(), provider)
    except ModelCredentialError:
        raise GenerationError("model_key_invalid", outcome="not_sent") from None
    return SecretStr(value) if value else None


def _byok_target(
    engine: Engine, identity: WorkspaceContext, config: dict[str, Any], task_id: UUID, digest: str
) -> dict[str, Any] | None:
    if config.get("provider") != "custom":
        return None

    try:
        target = active_model_provider(engine, identity, get_settings())
    except ValueError:
        target = None
    if target is None:
        raise GenerationError("model_provider_unavailable", outcome="not_sent")
    with workspace_session(engine, identity, read_only=True) as session:
        if not byok_route_matches(session, identity, task_id, digest, target):
            raise GenerationError("model_provider_changed", outcome="not_sent")
    return target


def _generation_config(
    config: dict[str, Any],
    *,
    api_key: SecretStr | None = None,
    runtime_target: dict[str, Any] | None = None,
) -> GenerationConfig:
    # Network access is granted only by an explicit, user-confirmed consent that
    # the durable binding already validated. Consent stays False unless the user
    # opted in; the transport independently re-checks allow_network and the key.
    allow_network = config["allow_network"] is True
    endpoint_url = None
    route = route_for(config["provider"], config["model"])
    if route is None:
        raise GenerationError("model_config_mismatch", outcome="not_sent")
    if runtime_target is not None:
        model = runtime_target["model"]
        route_model = config["model"]
        base_url = runtime_target["base_url"]
    else:
        # A queued run must use the exact model its owner approved. A later
        # platform change must never silently reroute it to another model.
        model = route_model = route.model
        base_url = None
        if allow_network:
            settings = get_settings()
            if settings.chat_provider == route.provider:
                try:
                    current = configured_route(settings.chat_provider, settings.chat_model)
                except ValueError:
                    raise GenerationError("model_provider_changed", outcome="not_sent") from None
                if current.model != model:
                    raise GenerationError("model_provider_changed", outcome="not_sent")
                base_url = settings.chat_base_url
                api_key = api_key or settings.chat_api_key
            elif api_key is None and settings.chat_api_key:
                raise GenerationError("model_provider_changed", outcome="not_sent")
    if allow_network and (runtime_target is not None or base_url):
        from cr_core.model_provider_probe import ModelProviderProbeError, validate_provider_base_url

        try:
            base_url = validate_provider_base_url(base_url)
        except ModelProviderProbeError:
            raise GenerationError("model_provider_unavailable", outcome="not_sent") from None
        endpoint_url = (
            base_url
            if base_url.endswith("/chat/completions")
            else base_url.rstrip("/") + "/chat/completions"
        )
    return GenerationConfig(
        allow_network=allow_network,
        api_key=api_key if allow_network else None,
        model=model,
        route_model=route_model,
        endpoint_url=endpoint_url,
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


def reconcile_expired_started_operation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    operation_id: UUID,
) -> V2ExecutionResult | None:
    """Classify a STARTED send whose network deadline has passed as UNKNOWN.

    A worker that dies after committing STARTED leaves the attempt behind with
    its original owner and fence. The successor lease can never resend that
    attempt, so without this convergence the run is re-leased and returns
    ``started`` forever. The restricted ledger writer owns the transition; the
    attempt row is the only source of the owner/fence pair it expects.
    """
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text(
                    """
                    SELECT a.owner,a.fencing_token,
                        (a.network_deadline<=clock_timestamp()
                         AND (r.status<>'running' OR r.lease_owner IS DISTINCT FROM a.owner
                              OR r.fencing_token<>a.fencing_token OR r.lease_until IS NULL
                              OR r.lease_until<=clock_timestamp()
                              OR t.cancel_requested OR t.pause_requested)) AS abandoned
                    FROM tool_attempts a
                    JOIN tool_operations o ON o.workspace_id=a.workspace_id
                        AND o.id=a.operation_id
                    JOIN research_runs r ON r.workspace_id=o.workspace_id AND r.id=o.run_id
                    JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                    WHERE a.workspace_id=:workspace AND a.operation_id=:operation
                      AND a.attempt_no=1 AND a.status='STARTED' AND o.status='STARTED'
                    """
                ),
                {"workspace": identity.workspace_id, "operation": operation_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None or not row["abandoned"]:
            return None
        session.execute(
            text(
                "SELECT cr_model_unknown_operation(:operation,:owner,:fence,'model_result_unknown')"
            ),
            {
                "operation": operation_id,
                "owner": row["owner"],
                "fence": row["fencing_token"],
            },
        )
    return V2ExecutionResult(None, operation_id, "reconciling", "model_result_unknown")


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


def _checkpoint_value(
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
) -> dict[str, Any]:
    source_version_ids = list(dict.fromkeys(str(ref.source_version_id) for ref in references))
    evidence_chunk_ids = list(dict.fromkeys(str(ref.chunk_id) for ref in references))
    return checkpoint_state(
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
    )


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
) -> dict[str, Any]:
    value = _checkpoint_value(
        identity,
        lease,
        snapshot,
        step,
        references=references,
        evidence_set_id=evidence_set_id,
        operation_id=operation_id,
        report_id=report_id,
        error_code=error_code,
    )
    if callback is not None:
        callback(step, value)
    return value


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
        "provider": config["provider"],
        "model": config["model"],
        "endpoint": ConsentConfig.model_validate(config).endpoint_id,
        "graph_version": "research-model-v2",
    }


def _authorization_config(
    engine: Engine, identity: WorkspaceContext, lease: RunLease
) -> dict[str, Any]:
    with workspace_session(engine, identity) as session:
        return dict(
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


def _prepare(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    snapshot: ModelPlanSnapshot,
    references: tuple[EvidenceReference, ...],
    *,
    config: dict[str, Any] | None = None,
) -> tuple[PreparedOperation, PreparedProfileReport, GenerationConfig, GenerationBudget]:
    config = dict(config) if config is not None else _authorization_config(engine, identity, lease)
    adapter = config.get("adapter_version")
    if adapter not in {
        PROFILE_ADAPTER,
        PREPARATION_ADAPTER,
        ANSWER_ADAPTER,
        BATCH_ANSWER_ADAPTER,
    }:
        raise GenerationError("model_config_mismatch", outcome="not_sent")
    runtime_target = None
    api_key = None
    if config.get("allow_network") is True:
        runtime_target = _byok_target(
            engine, identity, config, lease.task_id, model_plan_digest(snapshot)
        )
        api_key = (
            SecretStr(runtime_target["api_key"])
            if runtime_target is not None
            else _identity_model_api_key(engine, identity, config["provider"])
        )
    generation_config = _generation_config(
        config,
        api_key=api_key,
        runtime_target=runtime_target,
    )
    budget = _generation_budget(snapshot)
    if adapter in {PREPARATION_ADAPTER, ANSWER_ADAPTER, BATCH_ANSWER_ADAPTER}:
        with workspace_session(engine, identity, read_only=True) as session:
            context = load_preparation_context(session, identity, snapshot)
        builder = {
            PREPARATION_ADAPTER: prepare_preparation_report,
            ANSWER_ADAPTER: prepare_answered_report,
            BATCH_ANSWER_ADAPTER: prepare_batched_preparation_report,
        }[adapter]
        prepared_report = builder(
            snapshot, references, generation_config, budget, context, authorization_config=config
        )
    else:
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
    if type(prepared_report) not in {
        PreparedBatchedPreparationReport,
        PreparedAnsweredReport,
        PreparedPreparationReport,
        PreparedProfileReport,
    }:
        raise GenerationError("model_config_mismatch", outcome="not_sent")
    permit = start_operation(engine, identity, lease, prepared.operation_id, prepared=prepared)
    try:
        if permit.payload_sha256 != payload_sha256(prepared.payload):
            raise GenerationError("model_payload_mismatch", outcome="unknown")
        with workspace_session(
            engine, identity, operation_started_at=permit.operation_started_at
        ) as session:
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
        context = getattr(prepared_report, "context", None)
        section_kinds = tuple(context.binding.deliverables) if context is not None else None
        if type(prepared_report) is PreparedBatchedPreparationReport:
            result = decode_batched_preparation_report(
                body, generation_config, section_kinds=section_kinds
            )
            draft = draft_batched_preparation_report(prepared_report, result, restore_quote)
        elif type(prepared_report) is PreparedAnsweredReport:
            result = decode_preparation_report(body, generation_config, section_kinds=section_kinds)
            draft = draft_answered_report(prepared_report, result, restore_quote)
        elif type(prepared_report) is PreparedPreparationReport:
            result = decode_preparation_report(body, generation_config, section_kinds=section_kinds)
            draft = draft_preparation_report(prepared_report, result, restore_quote)
        elif type(prepared_report) is PreparedProfileReport:
            result = decode_profile_report(body, generation_config)
            draft = profile_report_draft(prepared_report, result, restore_quote)
        else:
            raise GenerationError("model_config_mismatch", outcome="not_sent")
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
        # The raw provider body must not survive in this frame's locals.
        try:
            if isinstance(exc, GenerationError) and exc.outcome in {"not_sent", "rejected"}:
                fail_operation(engine, identity, lease, permit, exc.code)
            else:
                unknown_operation(engine, identity, lease, permit, "model_result_unknown")
        except Exception:
            body = prepared = prepared_report = generation_config = transport = None
            result = draft = exc = None
            raise GenerationError("model_state_write_failed", outcome="unknown") from None
        body = prepared = prepared_report = generation_config = transport = None
        result = draft = exc = None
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


class _V2GraphStop(Exception):
    pass


class _V2GraphRuntime:
    def __init__(
        self,
        engine: Engine,
        identity: WorkspaceContext,
        lease: RunLease,
        snapshot: ModelPlanSnapshot,
        transport: ModelTransport,
        *,
        references: tuple[EvidenceReference, ...] | None,
        objects: SnapshotObjects | None,
        collect: Callable[[], tuple[EvidenceReference, ...]] | None,
        checkpoint: CheckpointCallback | None,
        started_at: float,
    ) -> None:
        self.started_at = started_at
        self.engine = engine
        self.identity = identity
        self.lease = lease
        self.snapshot = snapshot
        self.transport = transport
        self.references = tuple(references or ())
        self.objects = objects
        self.collect = collect
        self.checkpoint = checkpoint
        self.route_action: str | None = None
        self.result: V2ExecutionResult | None = None
        self.exception: BaseException | None = None
        self.authorization_config: dict[str, Any] | None = None
        self.seal_id: UUID | None = None
        self.sealed_refs: tuple[EvidenceReference, ...] = ()
        self.operation: dict[str, Any] | None = None
        self.prepared: PreparedOperation | None = None
        self.prepared_report: PreparedProfileReport | None = None
        self.generation_config: GenerationConfig | None = None
        self.failure_code: str | None = None

    def _step(
        self,
        step: str,
        *,
        references: tuple[EvidenceReference, ...] = (),
        evidence_set_id: UUID | None = None,
        operation_id: UUID | None = None,
        report_id: UUID | None = None,
        error_code: str | None = None,
    ) -> dict[str, Any]:
        return _checkpoint(
            self.checkpoint,
            self.identity,
            self.lease,
            self.snapshot,
            step,
            references=references,
            evidence_set_id=evidence_set_id,
            operation_id=operation_id,
            report_id=report_id,
            error_code=error_code,
        )

    def route(self, source: str, state: dict[str, Any]) -> str:
        del state
        action = self.route_action
        self.route_action = None
        if action is None:
            raise RuntimeError(f"model-v2 route missing after {source}")
        return action

    def _operation_id(self, state: dict[str, Any]) -> UUID:
        if state["model_operation_id"] is not None:
            return UUID(state["model_operation_id"])
        if self.operation is None:
            raise ResearchTaskError("model_checkpoint_incompatible")
        return UUID(str(self.operation["id"]))

    def _seal_id(self, state: dict[str, Any]) -> UUID:
        if state["evidence_set_id"] is not None:
            return UUID(state["evidence_set_id"])
        if self.seal_id is None:
            raise ResearchTaskError("model_checkpoint_incompatible")
        return self.seal_id

    def _route_operation(self) -> None:
        if self.operation is None:
            self.route_action = "prepare_operation"
            return
        status = self.operation["status"]
        if status == "PREPARED":
            self.route_action = "invoke_model"
            return
        if status == "SUCCEEDED":
            self.route_action = "reuse"
            return
        if status == "FAILED":
            self.failure_code = self.operation.get("error_code") or "model_result_invalid"
            self.route_action = "checkpoint_finalize"
            return
        if status == "UNKNOWN":
            self.result = V2ExecutionResult(
                None, UUID(str(self.operation["id"])), "reconciling", "model_result_unknown"
            )
            self.route_action = "classify_unknown"
            return
        if status == "STARTED":
            reconciled = reconcile_expired_started_operation(
                self.engine, self.identity, self.lease, UUID(str(self.operation["id"]))
            )
            if reconciled is not None:
                self.result = reconciled
                self.route_action = "classify_unknown"
                return
        self.result = V2ExecutionResult(None, UUID(str(self.operation["id"])), str(status).lower())
        self.route_action = END

    def _prepare_run(self, state: dict[str, Any]) -> dict[str, Any]:
        self.seal_id = sealed_evidence_id(self.engine, self.identity, self.lease.run_id)
        self.operation = _operation(self.engine, self.identity, self.lease.run_id)
        self.route_action = "seal_evidence" if self.seal_id is not None else "read_authorization"
        return self._step("prepare_run", references=self.references)

    def _read_authorization(self, state: dict[str, Any]) -> dict[str, Any]:
        del state
        assert_run_continues(self.engine, self.identity, self.lease, self.started_at)
        self.authorization_config = _authorization_config(self.engine, self.identity, self.lease)
        return self._step("read_authorization", references=self.references)

    def _collect_retrieve(self, state: dict[str, Any]) -> dict[str, Any]:
        del state
        assert_run_continues(self.engine, self.identity, self.lease, self.started_at)
        if not self.references and self.collect is not None:
            self.references = tuple(self.collect())
        if not self.references:
            self.failure_code = "model_evidence_missing"
            self.exception = GenerationError("model_evidence_missing", outcome="not_sent")
            self.route_action = "checkpoint_finalize"
        else:
            self.route_action = "seal_evidence"
        return self._step("collect_retrieve", references=self.references)

    def _seal_evidence(self, state: dict[str, Any]) -> dict[str, Any]:
        del state
        if self.seal_id is None:
            assert_run_continues(self.engine, self.identity, self.lease, self.started_at)
            if not self.references:
                self.failure_code = "model_evidence_missing"
                self.exception = GenerationError("model_evidence_missing", outcome="not_sent")
                self.route_action = "checkpoint_finalize"
                return self._step("seal_evidence")
            self.seal_id = seal_evidence(self.engine, self.identity, self.lease, self.references)
        self.sealed_refs = restore_from_seal(self.engine, self.identity, self.seal_id, self.objects)
        self.operation = _operation(self.engine, self.identity, self.lease.run_id)
        value = self._step(
            "seal_evidence",
            references=self.sealed_refs,
            evidence_set_id=self.seal_id,
        )
        self._route_operation()
        return value

    def _prepare_operation(self, state: dict[str, Any]) -> dict[str, Any]:
        del state
        assert_run_continues(self.engine, self.identity, self.lease, self.started_at)
        (
            self.prepared,
            self.prepared_report,
            self.generation_config,
            _,
        ) = _prepare(
            self.engine,
            self.identity,
            self.lease,
            self.snapshot,
            self.sealed_refs,
            config=self.authorization_config,
        )
        self.operation = _operation(self.engine, self.identity, self.lease.run_id)
        return self._step(
            "prepare_operation",
            references=self.sealed_refs,
            evidence_set_id=self.seal_id,
            operation_id=self.prepared.operation_id,
        )

    async def _invoke_model(self, state: dict[str, Any]) -> dict[str, Any]:
        self.operation = _operation(self.engine, self.identity, self.lease.run_id)
        if self.operation is None:
            self.route_action = "prepare_operation"
            return {}
        status = self.operation["status"]
        operation_id = UUID(str(self.operation["id"]))
        if status == "SUCCEEDED":
            self.route_action = "reuse"
            return {}
        if status == "FAILED":
            self.failure_code = self.operation.get("error_code") or "model_result_invalid"
            self.route_action = "checkpoint_finalize"
            return {}
        if status == "UNKNOWN":
            self.result = V2ExecutionResult(
                None, operation_id, "reconciling", "model_result_unknown"
            )
            self.route_action = "classify_unknown"
            return {}
        if status != "PREPARED":
            # STARTED is already checkpointed as seal_evidence.  Preserve the
            # existing ledger-first behavior: do not write a new checkpoint for
            # a wait/expired classification that may have released its lease.
            reconciled = reconcile_expired_started_operation(
                self.engine, self.identity, self.lease, operation_id
            )
            if reconciled is not None:
                self.result = reconciled
                self.route_action = "classify_unknown"
                return {}
            self.result = V2ExecutionResult(None, operation_id, str(status).lower())
            self.route_action = END
            return {}

        assert_run_continues(self.engine, self.identity, self.lease, self.started_at)
        if self.prepared is None or self.prepared.operation_id != operation_id:
            (
                self.prepared,
                self.prepared_report,
                self.generation_config,
                _,
            ) = _prepare(
                self.engine,
                self.identity,
                self.lease,
                self.snapshot,
                self.sealed_refs,
                config=self.authorization_config,
            )
        if self.prepared.operation_id != operation_id:
            raise ResearchTaskError("model_checkpoint_incompatible")
        value = self._step(
            "invoke_model",
            references=self.sealed_refs,
            evidence_set_id=self.seal_id,
            operation_id=operation_id,
        )
        # Writing the checkpoint or rebuilding a prepared payload can consume
        # the remaining time. Check again before acquiring the paid permit.
        assert_run_continues(self.engine, self.identity, self.lease, self.started_at)
        try:
            await execute_v2_once(
                self.engine,
                self.identity,
                self.lease,
                self.prepared,
                self.prepared_report,
                self.generation_config,
                self.transport,
                restore_quote=(
                    lambda ref: (
                        read_evidence(self.engine, self.identity, self.objects, ref)
                        if self.objects is not None
                        else ref.text
                    )
                ),
            )
        except GenerationError as exc:
            if exc.outcome == "unknown":
                self.exception = exc
                self.route_action = "classify_unknown"
                return value
            self.failure_code = exc.code
            self.exception = exc
            self.route_action = "checkpoint_finalize"
            return value
        self.route_action = "finalize"
        return value

    def _reuse(self, state: dict[str, Any]) -> dict[str, Any]:
        del state
        self.operation = _operation(self.engine, self.identity, self.lease.run_id)
        if self.operation is None or self.operation["status"] != "SUCCEEDED":
            raise ResearchTaskError("model_checkpoint_incompatible")
        return self._step(
            "reuse",
            references=self.sealed_refs,
            evidence_set_id=self.seal_id,
            operation_id=UUID(str(self.operation["id"])),
        )

    def _finalize(self, state: dict[str, Any]) -> dict[str, Any]:
        operation_id = self._operation_id(state)
        return self._step(
            "finalize",
            references=self.sealed_refs,
            evidence_set_id=self._seal_id(state),
            operation_id=operation_id,
        )

    def _return_published(self, state: dict[str, Any]) -> dict[str, Any]:
        operation_id = self._operation_id(state)
        seal_id = self._seal_id(state)
        published = _publish(self.engine, self.identity, self.lease, operation_id, seal_id)
        report_id = UUID(published["report_id"])
        try:
            value = self._step(
                "return_published",
                references=self.sealed_refs,
                evidence_set_id=seal_id,
                operation_id=operation_id,
                report_id=report_id,
            )
        except Exception:
            try:
                load_published_report(self.engine, self.identity, self.lease.run_id)
            except Exception:
                raise
            value = _checkpoint_value(
                self.identity,
                self.lease,
                self.snapshot,
                "return_published",
                references=self.sealed_refs,
                evidence_set_id=seal_id,
                operation_id=operation_id,
                report_id=report_id,
            )
        self.result = V2ExecutionResult(report_id, operation_id, "succeeded")
        return value

    def _checkpoint_finalize(self, state: dict[str, Any]) -> dict[str, Any]:
        operation_id = (
            self._operation_id(state)
            if state["model_operation_id"] is not None or self.operation is not None
            else None
        )
        error_code = self.failure_code or "model_result_invalid"
        value = self._step(
            "checkpoint_finalize",
            references=self.sealed_refs,
            evidence_set_id=self.seal_id,
            operation_id=operation_id,
            error_code=error_code,
        )
        if self.result is None and self.exception is None:
            self.result = V2ExecutionResult(None, operation_id, "failed", error_code)
        return value

    def _classify_unknown(self, state: dict[str, Any]) -> dict[str, Any]:
        if self.result is None:
            operation_id = self._operation_id(state) if state["model_operation_id"] else None
            self.result = V2ExecutionResult(
                None, operation_id, "reconciling", "model_result_unknown"
            )
        raise _V2GraphStop

    async def node(self, name: str, state: dict[str, Any]) -> dict[str, Any]:
        if name == "prepare_run":
            return self._prepare_run(state)
        if name == "read_authorization":
            return self._read_authorization(state)
        if name == "collect_retrieve":
            return self._collect_retrieve(state)
        if name == "seal_evidence":
            return self._seal_evidence(state)
        if name == "prepare_operation":
            return self._prepare_operation(state)
        if name == "invoke_model":
            return await self._invoke_model(state)
        if name == "reuse":
            return self._reuse(state)
        if name == "finalize":
            return self._finalize(state)
        if name == "return_published":
            return self._return_published(state)
        if name == "classify_unknown":
            return self._classify_unknown(state)
        if name == "checkpoint_finalize":
            return self._checkpoint_finalize(state)
        raise RuntimeError(f"unknown model-v2 node {name}")


async def run_v2_once(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    transport: ModelTransport,
    *,
    references: tuple[EvidenceReference, ...] | None = None,
    objects: SnapshotObjects | None = None,
    collect: Callable[[], tuple[EvidenceReference, ...]] | None = None,
    checkpoint: CheckpointCallback | None = None,
    started_at: float | None = None,
) -> V2ExecutionResult:
    if started_at is None:
        started_at = time.monotonic()
    snapshot = _snapshot(lease)
    published = published_v2_result(engine, identity, lease.run_id)
    if published is not None:
        return published
    unknown = existing_unknown_operation(engine, identity, lease)
    if unknown is not None:
        return V2ExecutionResult(None, unknown, "reconciling", "model_result_unknown")

    runtime = _V2GraphRuntime(
        engine,
        identity,
        lease,
        snapshot,
        transport,
        references=references,
        objects=objects,
        collect=collect,
        checkpoint=checkpoint,
        started_at=started_at,
    )
    initial = _checkpoint_value(
        identity,
        lease,
        snapshot,
        "prepare_run",
        references=tuple(references or ()),
    )
    graph = build_model_v2_graph(runtime.node, runtime.route).compile()
    try:
        await graph.ainvoke(initial)
    except _V2GraphStop:
        pass
    if runtime.exception is not None:
        raise runtime.exception
    if runtime.result is not None:
        return runtime.result

    published = published_v2_result(engine, identity, lease.run_id)
    if published is not None:
        return published
    unknown = existing_unknown_operation(engine, identity, lease)
    if unknown is not None:
        return V2ExecutionResult(None, unknown, "reconciling", "model_result_unknown")
    operation = _operation(engine, identity, lease.run_id)
    if operation is not None:
        status = operation["status"]
        operation_id = UUID(str(operation["id"]))
        if status == "FAILED":
            return V2ExecutionResult(
                None,
                operation_id,
                "failed",
                operation.get("error_code") or "model_result_invalid",
            )
        return V2ExecutionResult(None, operation_id, str(status).lower())
    raise ResearchTaskError("model_checkpoint_incompatible")
