"""Explicit durable model-operation coordination.

This module is an opt-in library boundary. It is intentionally not imported by
the LangGraph worker, API, or existing deterministic graph.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Protocol
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.generation import GenerationConfig, GenerationError, ReportTransport
from cr_core.research.tasks import RunLease
from cr_core.tenancy import WorkspaceContext, workspace_session


class EvidenceReader(Protocol):
    def __call__(self, evidence_id: str) -> Any: ...


class ResultDecoder(Protocol):
    def __call__(self, body: bytes) -> tuple[dict, dict, int | None, str | None, str | None]: ...


@dataclass(frozen=True)
class PreparedOperation:
    operation_id: UUID
    reused: bool
    payload: bytes
    binding: dict
    config: dict


@dataclass
class DurablePermit:
    operation_id: UUID
    permit_id: UUID
    network_deadline: datetime
    payload_sha256: str
    payload_bytes: int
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
) -> PreparedOperation:
    digest = payload_sha256(payload)
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text(
                "SELECT * FROM cr_model_prepare_operation(:run,CAST(:config AS jsonb),CAST(:binding AS jsonb),:payload,:size)"
            ),
            {
                "run": run_id,
                "config": json.dumps(config, ensure_ascii=False, separators=(",", ":")),
                "binding": json.dumps(binding, ensure_ascii=False, separators=(",", ":")),
                "payload": digest,
                "size": len(payload),
            },
        ).one()
    return PreparedOperation(row.operation_id, row.reused, payload, binding, config)


def start_operation(
    engine: Engine, identity: WorkspaceContext, lease: RunLease, operation_id: UUID
) -> DurablePermit:
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("SELECT * FROM cr_model_start_operation(:run,:operation,:owner,:fence)"),
            {
                "run": lease.run_id,
                "operation": operation_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
            },
        ).one()
    return DurablePermit(
        operation_id,
        row.permit_id,
        row.network_deadline,
        row.payload_sha256,
        row.payload_bytes,
    )


def finish_operation(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    permit: DurablePermit,
    result: dict,
    usage: dict,
    *,
    http_status: int | None = 200,
    provider_request_id: str | None = None,
    response: bytes | None = None,
) -> None:
    response_hash = hashlib.sha256(response).hexdigest() if response is not None else None
    with workspace_session(engine, identity) as session:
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
    with workspace_session(engine, identity) as session:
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
    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT cr_model_unknown_operation(:operation,:owner,:fence,:error)"),
            {
                "operation": permit.operation_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "error": error_code,
            },
        )


def reuse_result(
    engine: Engine,
    identity: WorkspaceContext,
    operation_id: UUID,
    *,
    binding: dict,
    config: dict,
    payload: bytes,
) -> dict | None:
    with workspace_session(engine, identity) as session:
        return session.scalar(
            text(
                "SELECT cr_model_reuse_operation(:operation,CAST(:binding AS jsonb),:payload,CAST(:config AS jsonb))"
            ),
            {
                "operation": operation_id,
                "binding": json.dumps(binding, ensure_ascii=False, separators=(",", ":")),
                "payload": payload_sha256(payload),
                "config": json.dumps(config, ensure_ascii=False, separators=(",", ":")),
            },
        )


async def execute_once(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    prepared: PreparedOperation,
    transport: ReportTransport,
    generation_config: GenerationConfig,
    decode: ResultDecoder,
    *,
    read_evidence: Callable[[], Awaitable[None]] | None = None,
) -> dict:
    """Run one durable call. The HTTP operation is outside every DB transaction."""
    permit = start_operation(engine, identity, lease, prepared.operation_id)
    try:
        permit.consume()
        remaining = permit.network_deadline.timestamp() - time.time()
        if remaining <= 0:
            raise GenerationError("model_permit_expired", outcome="unknown")
        async with asyncio.timeout(remaining):
            body = await transport.send(prepared.payload, generation_config)
        if read_evidence is not None:
            await read_evidence()
        result, usage, status, request_id, _ = decode(body)
        finish_operation(
            engine,
            identity,
            lease,
            permit,
            result,
            usage,
            http_status=status,
            provider_request_id=request_id,
            response=body,
        )
        return result
    except GenerationError as exc:
        if exc.outcome == "rejected":
            fail_operation(engine, identity, lease, permit, exc.code)
        else:
            unknown_operation(engine, identity, lease, permit, exc.code)
        raise
    except Exception:
        unknown_operation(engine, identity, lease, permit, "model_result_unknown")
        raise GenerationError("model_result_unknown", outcome="unknown") from None
