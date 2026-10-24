"""Worker-side graph execution and fixed-version evidence publication."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from uuid import UUID

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.conninfo import make_conninfo
from sqlalchemy import Engine
from sqlalchemy.engine import make_url

from cr_core.config import Settings
from cr_core.database import database_health
from cr_core.research.generation import GenerationError
from cr_core.research.graph import build_research_graph
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_v2 import (
    build_model_v2_graph,
    checkpoint_state,
    validate_checkpoint_state,
)
from cr_core.research.model_v2_runtime import (
    published_v2_result,
    restore_from_seal,
    run_v2_once,
    sealed_evidence_id,
)
from cr_core.research.planning import execution_plan
from cr_core.research.report import ReportDraft, VerifiedClaim, persist_report
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    RunLease,
    assert_run_continues,
    is_model_v2_run,
    mark_run_finished,
    require_deterministic_run,
)
from cr_core.sources.acquire import acquire_markdown, normalize_public_markdown_urls
from cr_core.sources.embedding import LocalEmbedding
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.markdown import chunk_markdown, load_bundle
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError, save_snapshot
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext


def _checkpoint_url(settings: Settings, identity: WorkspaceContext, lease: RunLease) -> str:
    url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql")
    options = (
        f"-c cr.workspace_id={identity.workspace_id} -c cr.actor_id={identity.actor_id} "
        f"-c cr.run_owner={lease.owner} -c cr.fencing_token={lease.fencing_token}"
    )
    return make_conninfo(url.render_as_string(hide_password=False), options=options)


@contextmanager
def checkpoint_for(
    settings: Settings, identity: WorkspaceContext, lease: RunLease
) -> Iterator[PostgresSaver]:
    # setup() is intentionally never called here: migration 0007 owns the schema.
    with PostgresSaver.from_conn_string(_checkpoint_url(settings, identity, lease)) as saver:
        yield saver


def _draft_from_state(state: dict) -> ReportDraft:
    claims = []
    for raw in state.get("report", {}).get("claims", []):
        refs = tuple(
            EvidenceReference.model_validate_json(json.dumps(item))
            for item in raw.get("citations", [])
        )
        claims.append(
            VerifiedClaim(
                UUID(raw["claim_id"] if "claim_id" in raw else raw["id"]),
                raw["text"],
                raw["claim_type"],
                raw["review_status"],
                refs,
            )
        )
    return ReportDraft(state["report"]["body"], tuple(claims))


def _invoke_from_checkpoint(graph, initial_input: dict, config: dict) -> dict:
    checkpoint = graph.get_state(config)
    if checkpoint.values:
        if not checkpoint.next and "report" in checkpoint.values:
            return checkpoint.values
        if checkpoint.next:
            return graph.invoke(None, config, durability="sync")
        raise ResearchTaskError("checkpoint_state_invalid")
    return graph.invoke(initial_input, config, durability="sync")


def _execute_model_v2_claimed_run(
    engine: Engine, identity: WorkspaceContext, lease: RunLease, settings: Settings
) -> dict:
    snapshot = ModelPlanSnapshot.model_validate(lease.input_snapshot)
    published = published_v2_result(engine, identity, lease.run_id)
    if published is not None:
        return {
            "task_id": str(lease.task_id),
            "run_id": str(lease.run_id),
            "report_id": str(published.report_id),
            "operation_id": str(published.operation_id),
        }
    client = storage_client(settings)
    objects = SnapshotObjects(client, settings.s3_bucket)
    started = time.monotonic()
    try:
        with checkpoint_for(settings, identity, lease) as saver:
            graph = build_model_v2_graph().compile(checkpointer=saver)
            config = {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}}
            existing = graph.get_state(config)
            prior = None
            if existing.values:
                prior = validate_checkpoint_state(existing.values)
                if (
                    prior["workspace_id"] != str(identity.workspace_id)
                    or prior["task_id"] != str(lease.task_id)
                    or prior["run_id"] != str(lease.run_id)
                    or prior["plan_revision"] != snapshot.plan.revision
                    or prior["plan_digest"] != model_plan_digest(snapshot)
                ):
                    raise ResearchTaskError("model_checkpoint_incompatible")

            references: tuple[EvidenceReference, ...] = ()
            existing_seal_id = sealed_evidence_id(engine, identity, lease.run_id)
            if existing_seal_id is not None:
                if (
                    prior is not None
                    and prior["evidence_set_id"] is not None
                    and prior["evidence_set_id"] != str(existing_seal_id)
                ):
                    raise ResearchTaskError("model_checkpoint_incompatible")
                references = restore_from_seal(engine, identity, existing_seal_id, objects)
            elif prior is not None and prior["evidence_set_id"] is not None:
                raise ResearchTaskError("model_checkpoint_incompatible")
            else:
                model_dir = os.environ.get("CR_RESEARCH_MODEL_DIR")
                if not model_dir:
                    raise SourceError("model_unavailable")
                backend = LocalEmbedding(Path(model_dir))
                source_version_ids: list[UUID] = []
                try:
                    source_urls = normalize_public_markdown_urls(snapshot.plan.content.source_urls)
                except SourceError:
                    raise ResearchTaskError("invalid_sources") from None
                for url in source_urls:
                    assert_run_continues(engine, identity, lease, started)
                    source = acquire_markdown(url)
                    with tempfile.TemporaryDirectory(prefix="cr-research-source-") as temp_dir:
                        run_dir = save_snapshot(source, Path(temp_dir))
                        bundle = chunk_markdown(source)
                        with (run_dir / "chunks.json").open(
                            "x", encoding="utf-8", newline="\n"
                        ) as stream:
                            stream.write(bundle.model_dump_json(indent=2))
                        load_bundle(run_dir)
                        published = publish_bundle(
                            run_dir, engine, identity, objects, embedding=backend
                        )
                    source_version_ids.append(published.source_version_id)

                assert_run_continues(engine, identity, lease, started)
                hits = search_hybrid(
                    engine,
                    identity,
                    "\n".join(
                        snapshot.plan.content.research_questions
                        + snapshot.plan.content.gap_questions
                    ),
                    backend,
                    top_k=lease.budget.get("max_results", 10),
                    source_version_ids=tuple(source_version_ids),
                )
                references = tuple(
                    EvidenceReference(
                        source_id=hit.source_id,
                        source_version_id=hit.source_version_id,
                        chunk_id=hit.chunk_id,
                        text=hit.text,
                        locator=hit.locator,
                    )
                    for hit in hits
                )

            def checkpoint(step: str, state: dict) -> None:
                validated = checkpoint_state(**state)
                if graph.get_state(config).values:
                    graph.update_state(config, validated, as_node="validate_checkpoint")
                else:
                    graph.invoke(validated, config, durability="sync")

            result = asyncio.run(
                run_v2_once(
                    engine,
                    identity,
                    lease,
                    DeepSeekHTTPTransport(),
                    references=references,
                    objects=objects,
                    checkpoint=checkpoint,
                )
            )
        if result.status == "failed":
            raise ResearchTaskError(result.error_code or "model_result_invalid")
        if result.status != "succeeded":
            return {
                "task_id": str(lease.task_id),
                "run_id": str(lease.run_id),
                "status": result.status,
                "operation_id": str(result.operation_id) if result.operation_id else None,
                "error": result.error_code,
            }
        return {
            "task_id": str(lease.task_id),
            "run_id": str(lease.run_id),
            "report_id": str(result.report_id),
            "operation_id": str(result.operation_id),
        }
    finally:
        client.close()


def execute_claimed_run(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> dict:
    from cr_core.config import get_settings

    # Refuse mismatched deployments before model, source fetch, object operations
    # or checkpoint/report writes. The caller retains normal lease recovery.
    database_health(engine)
    v2 = is_model_v2_run(engine, identity, lease)
    if not v2:
        require_deterministic_run(engine, identity, lease)
    settings = get_settings()
    model_dir = os.environ.get("CR_RESEARCH_MODEL_DIR")
    objects = None
    client = None
    started = time.monotonic()
    try:
        if v2:
            return _execute_model_v2_claimed_run(engine, identity, lease, settings)
        try:
            plan = execution_plan(lease.input_snapshot)
        except ValueError:
            raise ResearchTaskError("plan_not_confirmed") from None
        assert_run_continues(engine, identity, lease, started)
        if not model_dir:
            raise SourceError("model_unavailable")
        backend = LocalEmbedding(Path(model_dir))
        client = storage_client(settings)
        objects = SnapshotObjects(client, settings.s3_bucket)
        source_version_ids = []
        source_urls = (
            plan.plan.content.source_urls if plan else lease.input_snapshot.get("source_urls")
        )
        if source_urls is None:
            raise ResearchTaskError("sources_required")
        try:
            source_urls = normalize_public_markdown_urls(source_urls)
        except SourceError:
            raise ResearchTaskError("invalid_sources") from None
        for url in source_urls:
            assert_run_continues(engine, identity, lease, started)
            snapshot = acquire_markdown(url)
            with tempfile.TemporaryDirectory(prefix="cr-research-source-") as temp_dir:
                run_dir = save_snapshot(snapshot, Path(temp_dir))
                bundle = chunk_markdown(snapshot)
                with (run_dir / "chunks.json").open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(bundle.model_dump_json(indent=2))
                load_bundle(run_dir)
                published = publish_bundle(run_dir, engine, identity, objects, embedding=backend)
            source_version_ids.append(published.source_version_id)

        def retrieve(goal: str):
            assert_run_continues(engine, identity, lease, started)
            hits = search_hybrid(
                engine,
                identity,
                (
                    "\n".join(
                        plan.plan.content.research_questions + plan.plan.content.gap_questions
                    )
                    if plan
                    else goal
                ),
                backend,
                top_k=lease.budget.get("max_results", 10),
                source_version_ids=tuple(source_version_ids),
            )
            return tuple(
                EvidenceReference(
                    source_id=hit.source_id,
                    source_version_id=hit.source_version_id,
                    chunk_id=hit.chunk_id,
                    text=hit.text,
                    locator=hit.locator,
                )
                for hit in hits
            )

        def read(ref: EvidenceReference):
            quote = read_evidence(engine, identity, objects, ref)
            assert_run_continues(engine, identity, lease, started)
            return quote

        with checkpoint_for(settings, identity, lease) as saver:
            assert_run_continues(engine, identity, lease, started)
            graph = build_research_graph(retrieve, read).compile(checkpointer=saver)
            config = {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}}
            state = _invoke_from_checkpoint(
                graph,
                {
                    "task_id": str(lease.task_id),
                    "run_id": str(lease.run_id),
                    "goal": lease.goal,
                },
                config,
            )
        report_id = persist_report(engine, identity, lease, _draft_from_state(state))
        return {
            "task_id": str(lease.task_id),
            "run_id": str(lease.run_id),
            "report_id": str(report_id),
        }
    except FencedRunError:
        raise
    except (
        GenerationError,
        SourceError,
        ResearchTaskError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        code = (
            exc.code
            if isinstance(exc, (GenerationError, SourceError, ResearchTaskError))
            else "research_failed"
        )
        status = (
            "cancelled"
            if code == "task_cancelled"
            else ("paused" if code == "task_paused" else "failed")
        )
        try:
            mark_run_finished(engine, identity, lease, status, code)
        except FencedRunError:
            raise
        return {"task_id": str(lease.task_id), "run_id": str(lease.run_id), "error": code}
    finally:
        if client is not None:
            client.close()
