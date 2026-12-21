"""Worker-side graph execution and fixed-version evidence publication."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import quote
from uuid import UUID

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.conninfo import make_conninfo
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from cr_core.config import Settings
from cr_core.database import database_health
from cr_core.research.generation import GenerationError
from cr_core.research.graph import build_research_graph
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.research.model_inspection import existing_unknown_operation
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_recovery import stop_model_publish_for_evidence
from cr_core.research.model_v2 import (
    build_model_v2_graph,
    checkpoint_state,
    validate_checkpoint_state,
)
from cr_core.research.model_v2_runtime import (
    published_v2_result,
    run_v2_once,
    sealed_evidence_id,
    validate_recovery_bindings,
)
from cr_core.research.planning import execution_plan
from cr_core.research.preparation_context import (
    load_preparation_answers,
    load_preparation_context,
    preparation_body,
)
from cr_core.research.report import (
    ReportDraft,
    ReportOutcome,
    VerifiedClaim,
    persist_report,
    validate_preparation_draft,
)
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    RunLease,
    assert_run_continues,
    is_model_v2_run,
    mark_run_finished,
    require_deterministic_run,
)
from cr_core.research.user_interaction import wait_for_preparation_answers
from cr_core.sources.acquire import (
    acquire_markdown,
    normalize_public_markdown_urls,
    parse_github_raw_url,
)
from cr_core.sources.embedding import (
    MAX_TOKENS,
    EmbeddingBackend,
    create_embedding_backend,
)
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.keywords import query_expression
from cr_core.sources.markdown import chunk_markdown, load_bundle
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence, search_keywords
from cr_core.sources.snapshot import SourceError, save_snapshot
from cr_core.storage import storage_client
from cr_core.tenancy import (
    WorkspaceContext,
    personal_data_operation,
    personal_data_started_at,
    workspace_session,
)

logger = logging.getLogger(__name__)

PERMANENT_SOURCE_ERRORS = frozenset({"http_status_404", "http_status_410"})


def _source_coverage_unknown(permanent_unavailable: int) -> str:
    return (
        f"有 {permanent_unavailable} 个声明来源永久不可用；"
        "本报告仅覆盖可用来源，关键结论可能不完整。"
    )


def _report_outcome(
    *, available_source_count: int, permanent_unavailable_count: int, claim_count: int
) -> ReportOutcome:
    if available_source_count <= 0:
        raise ResearchTaskError("no_usable_sources")
    if permanent_unavailable_count > 0 or claim_count == 0:
        return "partial"
    return "succeeded"


# Fixed enums only. Provider text, exception messages and any other dynamic
# value are dropped, so a surfaced failure detail can never carry prompts or
# credentials.
_FAILURE_STAGES = frozenset(
    {
        "response_json",
        "response_envelope",
        "choice_cardinality",
        "message_refusal",
        "message_content",
        "finish_reason",
        "assistant_role",
        "tool_call",
        "tool_arguments",
        "tool_arguments_json",
        "report_schema",
        "report_content",
        "report_payload",
        "preparation_report",
        "preparation_section_order",
        "preparation_requirement_order",
        "preparation_empty_action",
        "preparation_claims",
        "unknown_evidence_id",
        "duplicate_evidence_id",
        "missing_citation",
        "extract_cardinality",
    }
)
_FAILURE_VALUES = frozenset({"length", "stop", "content_filter", "other"})
_REPORT_SCHEMA_FIELDS = frozenset(
    {
        "claims",
        "unknowns",
        "kind",
        "text",
        "citations",
        "evidence_id",
        "sections",
        "items",
        "requirement_line",
        "actions",
        "evidence_ids",
        "<extra>",
        "<root>",
    }
)


def _safe_failure_detail(stage: str | None, value: str | None) -> tuple[str | None, str | None]:
    # Stage and value are bound as a pair: an unknown stage drops both, and each
    # known stage accepts only the value kind it can legitimately produce.
    if stage not in _FAILURE_STAGES:
        return None, None
    if stage == "finish_reason":
        return stage, (value if value in _FAILURE_VALUES else None)
    if stage == "report_schema":
        if isinstance(value, str) and len(value) <= 512:
            parts = value.split("|")
            count = parts[0]
            if count.isascii() and count.isdecimal() and 0 < len(parts) - 1 <= int(count):
                for part in parts[1:]:
                    location, separator, error_type = part.partition(":")
                    safe_location = all(
                        (segment.isascii() and segment.isdecimal())
                        or segment in _REPORT_SCHEMA_FIELDS
                        for segment in location.split(".")
                    )
                    if (
                        not separator
                        or not safe_location
                        or re.fullmatch(r"[a-z_?]+", error_type) is None
                    ):
                        return stage, None
                return stage, value
        return stage, None
    # No other stage in generation.py ever sets safe_failure_value.
    return stage, None


def _checkpoint_url(settings: Settings, identity: WorkspaceContext, lease: RunLease) -> str:
    url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql")
    options = (
        f"-c cr.workspace_id={identity.workspace_id} -c cr.actor_id={identity.actor_id} "
        f"-c cr.run_owner={lease.owner} -c cr.fencing_token={lease.fencing_token}"
    )
    started_at = personal_data_started_at()
    if started_at is not None:
        options += f" -c cr.personal_data_started_at={started_at.isoformat()}"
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


def _unknown_projection(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> dict | None:
    """The authoritative UNKNOWN/reconciling outcome, whichever entry observed it.

    A send classified UNKNOWN in this run writes reconciling and releases the
    lease, so the generic failure path must report that outcome instead of
    failing to finish a run that is no longer running.
    """
    operation_id = existing_unknown_operation(engine, identity, lease)
    if operation_id is None:
        return None
    return {
        "task_id": str(lease.task_id),
        "run_id": str(lease.run_id),
        "operation_id": str(operation_id),
        "status": "reconciling",
        "error": "model_result_unknown",
    }


def _project_committed_unknown(
    engine: Engine, identity: WorkspaceContext, lease: RunLease, original: BaseException
) -> dict | None:
    """Answer a failure with a committed UNKNOWN without replacing that failure.

    A checkpoint write rejected by the lease trigger, or a finish refused because
    the UNKNOWN commit already released the lease, says nothing about the ledger.
    The ledger decides, so it is read once; if that read fails too, the original
    exception is the one the caller sees.

    An inconsistent ledger is deliberately not translated: it is raised as its
    own error so a run whose outcome cannot be established is neither reported as
    a committed UNKNOWN nor finished under the original failure.
    """
    try:
        return _unknown_projection(engine, identity, lease)
    except ResearchTaskError as exc:
        if exc.code == "model_ledger_inconsistent":
            raise
        raise original from None
    except DBAPIError:
        raise original from None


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
    projection = _unknown_projection(engine, identity, lease)
    if projection is not None:
        return projection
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
                try:
                    prior = validate_checkpoint_state(existing.values)
                except ValueError:
                    raise ResearchTaskError("model_checkpoint_incompatible") from None
                if (
                    prior["workspace_id"] != str(identity.workspace_id)
                    or prior["task_id"] != str(lease.task_id)
                    or prior["run_id"] != str(lease.run_id)
                    or prior["plan_revision"] != snapshot.plan.revision
                    or prior["plan_digest"] != model_plan_digest(snapshot)
                ):
                    raise ResearchTaskError("model_checkpoint_incompatible")

            existing_seal_id = sealed_evidence_id(engine, identity, lease.run_id)
            if prior is not None:
                validate_recovery_bindings(engine, identity, lease, prior, existing_seal_id)

            def collect() -> tuple[EvidenceReference, ...]:
                if snapshot.preparation is not None:
                    with workspace_session(engine, identity, read_only=True) as session:
                        load_preparation_context(session, identity, snapshot)
                    source_version_ids = _frozen_preparation_sources(engine, identity, snapshot)
                    return _retrieve_research_evidence(
                        engine,
                        identity,
                        snapshot.plan.content.research_questions
                        + snapshot.plan.content.gap_questions,
                        None,
                        top_k=lease.budget.get("max_results", 10),
                        source_version_ids=tuple(source_version_ids),
                        before_query=lambda: assert_run_continues(engine, identity, lease, started),
                    )
                backend = create_embedding_backend()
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
                    collect=collect,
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


def _has_unpublished_succeeded_model_result(
    engine: Engine, identity: WorkspaceContext, lease: RunLease
) -> bool:
    """Whether this run owns an unpublished SUCCEEDED model result for its actor.

    A single short read: no lock upgrade, no write, no checkpoint inference. The
    ledger is authoritative, so the answer must come from the database. SUCCEEDED
    describes the model result only; usage/hold may still be UNKNOWN.
    """
    with workspace_session(engine, identity) as session:
        return bool(
            session.scalar(
                text(
                    """
                    SELECT 1
                    FROM tool_operations o
                    JOIN research_tasks t
                      ON t.workspace_id=o.workspace_id AND t.id=o.task_id
                    WHERE o.workspace_id=:workspace AND o.task_id=:task AND o.run_id=:run
                      AND o.operation_slot='report.generate.v1' AND o.status='SUCCEEDED'
                      AND t.owner_id=:actor AND t.current_run_id=:run
                      AND NOT EXISTS (SELECT 1 FROM model_report_publications p
                          WHERE p.workspace_id=o.workspace_id AND p.run_id=o.run_id)
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "task": lease.task_id,
                    "run": lease.run_id,
                    "actor": identity.actor_id,
                },
            )
        )


def _stop_model_publish_or_finish_control(
    engine: Engine, identity: WorkspaceContext, lease: RunLease
) -> dict | None:
    """Stop under the primitive's locks; a concurrent cancel takes precedence over pause."""
    try:
        stop_model_publish_for_evidence(engine, identity, lease)
    except ResearchTaskError as exc:
        if exc.code not in {"task_cancelled", "task_paused"}:
            raise
        status = "cancelled" if exc.code == "task_cancelled" else "paused"
        code = mark_run_finished(engine, identity, lease, status, exc.code)
        return {"task_id": str(lease.task_id), "run_id": str(lease.run_id), "error": code}
    return None


def _bounded_research_queries(
    questions: tuple[str, ...], backend: EmbeddingBackend | None
) -> tuple[str, ...]:
    """Keep short queries unchanged; split oversized reviewed text without truncation."""

    def fits(query: str) -> bool:
        query = query.strip()
        if not query:
            return True  # Whitespace is retained in pieces, never sent to embedding.
        try:
            query_expression(query)
        except SourceError as exc:
            if exc.code not in {"invalid_keyword_query", "keyword_query_too_large"}:
                raise
            return False
        return backend is None or backend.token_count(query) <= getattr(
            backend, "max_tokens", MAX_TOKENS
        )

    joined = "\n".join(questions)
    if fits(joined):
        return (joined,)

    def split(question: str) -> tuple[str, ...]:
        if fits(question):
            return (question,)
        middle = len(question) // 2
        # Strictly smaller pieces guarantee termination without losing characters.
        if not 0 < middle < len(question):
            raise SourceError("research_query_unsplittable")
        return split(question[:middle]) + split(question[middle:])

    return tuple(piece for question in questions for piece in split(question))


def _embedding_backend_or_none() -> EmbeddingBackend | None:
    """Embedding backend when one is configured; None keeps lexical retrieval."""
    try:
        return create_embedding_backend()
    except SourceError:
        return None


def _has_vectors(engine: Engine, identity: WorkspaceContext, source_version_ids) -> bool:
    """Whether any bounded source version carries chunk embeddings for its model.

    The hybrid search joins on chunk_embeddings, so sources without vectors can
    only ever be matched lexically. Reports reuse frozen sources whose index
    may be keyword-only, so hybrid is enabled only when the vectors exist.
    """
    if not source_version_ids:
        return False
    with workspace_session(engine, identity, read_only=True) as session:
        return (
            session.scalar(
                text(
                    """
                    SELECT 1 FROM chunk_embeddings
                    WHERE workspace_id=:workspace
                      AND source_version_id = ANY(CAST(:ids AS uuid[]))
                    LIMIT 1
                    """
                ),
                {"workspace": identity.workspace_id, "ids": list(source_version_ids)},
            )
            is not None
        )


def _retrieve_research_evidence(
    engine, identity, questions, backend, *, top_k, source_version_ids, before_query
) -> tuple[EvidenceReference, ...]:
    """Search every bounded piece, fuse ranks, deduplicate, then apply one result cap."""
    scores, references = {}, {}
    for query in _bounded_research_queries(tuple(questions), backend):
        query = query.strip()
        if not query:
            continue
        before_query()
        if backend is None:
            hits = search_keywords(
                engine, identity, query, top_k=top_k, source_version_ids=source_version_ids
            )
        else:
            hits = search_hybrid(
                engine, identity, query, backend, top_k=top_k, source_version_ids=source_version_ids
            )
        for rank, hit in enumerate(hits, 1):
            key = (str(hit.source_id), str(hit.source_version_id), str(hit.chunk_id))
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)
            references[key] = EvidenceReference(
                source_id=hit.source_id,
                source_version_id=hit.source_version_id,
                chunk_id=hit.chunk_id,
                text=hit.text,
                locator=hit.locator,
            )
    ranked = sorted(scores, key=lambda key: (-scores[key], key))
    return tuple(references[key] for key in ranked[:top_k])


def _frozen_preparation_sources(engine, identity, plan):
    """Reuse reviewed publications; never refetch or silently substitute a new version."""
    versions = plan.preparation.source_version_ids
    with workspace_session(engine, identity, read_only=True) as session:
        for version, url in zip(versions, plan.plan.content.source_urls, strict=True):
            source = parse_github_raw_url(url)
            uri = source.repository_uri + "#" + quote(source.path, safe="/-._~")
            exists = session.scalar(
                text("""
                SELECT 1 FROM sources s JOIN source_versions v
                  ON v.workspace_id=s.workspace_id AND v.source_id=s.id
                WHERE s.workspace_id=:w AND v.id=:v AND s.canonical_uri=:uri
                  AND v.commit_sha=:commit AND s.status='active'
                  AND s.kind='repository' AND s.access_scope='workspace'
                  AND v.index_status='ready' AND v.published_at IS NOT NULL
                  AND v.storage_format='sha256-v1'
                  AND (v.index_config_version LIKE 'markdown-keyword-v1:%'
                       OR v.index_config_version LIKE 'markdown-hybrid-v1:%')
                """),
                {"w": identity.workspace_id, "v": version, "uri": uri, "commit": source.commit_sha},
            )
            if not exists:
                raise SourceError("preparation_source_unavailable")
    return list(versions)


@personal_data_operation()
def execute_claimed_run(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> dict:
    from cr_core.config import get_settings

    # Refuse mismatched deployments before model, source fetch, object operations
    # or checkpoint/report writes. The caller retains normal lease recovery.
    database_health(engine)
    v2 = is_model_v2_run(engine, identity, lease)
    if not v2:
        require_deterministic_run(engine, identity, lease)
    settings = get_settings()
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
        preparation = plan is not None and plan.preparation is not None
        preparation_context = None
        preparation_answers = {}
        if preparation:
            waiting = wait_for_preparation_answers(engine, identity, lease)
            if waiting is not None:
                return {key: str(value) for key, value in waiting.items()}
            with workspace_session(engine, identity, read_only=True) as session:
                preparation_context = load_preparation_context(session, identity, plan)
                preparation_answers = load_preparation_answers(
                    session, identity, lease.run_id, preparation_context
                )
        # Preparation reports reuse frozen sources and may not need vectors, but
        # when an embedding model is configured they still benefit from hybrid
        # semantic retrieval; without one they fall back to lexical search.
        backend = _embedding_backend_or_none() if preparation else create_embedding_backend()
        client = storage_client(settings)
        objects = SnapshotObjects(client, settings.s3_bucket)
        source_version_ids = []
        permanent_unavailable = 0
        first_permanent_error = None
        source_urls = (
            plan.plan.content.source_urls if plan else lease.input_snapshot.get("source_urls")
        )
        if source_urls is None:
            raise ResearchTaskError("sources_required")
        try:
            source_urls = normalize_public_markdown_urls(source_urls)
        except SourceError:
            raise ResearchTaskError("invalid_sources") from None
        if preparation:
            source_version_ids = _frozen_preparation_sources(engine, identity, plan)
        for url in () if preparation else source_urls:
            assert_run_continues(engine, identity, lease, started)
            try:
                snapshot = acquire_markdown(url)
            except SourceError as exc:
                if exc.code not in PERMANENT_SOURCE_ERRORS:
                    raise
                permanent_unavailable += 1
                if first_permanent_error is None:
                    first_permanent_error = exc
                continue
            with tempfile.TemporaryDirectory(prefix="cr-research-source-") as temp_dir:
                run_dir = save_snapshot(snapshot, Path(temp_dir))
                bundle = chunk_markdown(snapshot)
                with (run_dir / "chunks.json").open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(bundle.model_dump_json(indent=2))
                load_bundle(run_dir)
                published = publish_bundle(run_dir, engine, identity, objects, embedding=backend)
            source_version_ids.append(published.source_version_id)
        if not source_version_ids:
            if first_permanent_error is not None:
                raise first_permanent_error
            raise SourceError("source_unavailable")
        source_unknowns = (
            (_source_coverage_unknown(permanent_unavailable),) if permanent_unavailable else ()
        )

        # The hybrid vector join only matches sources that carry embeddings. A
        # preparation report reuses frozen sources that may be keyword-only, so
        # drop to lexical retrieval when none of them have vectors; a configured
        # embedding backend is otherwise used for semantic recall.
        if backend is not None and not _has_vectors(engine, identity, source_version_ids):
            backend = None

        def retrieve(goal: str):
            return _retrieve_research_evidence(
                engine,
                identity,
                (
                    plan.plan.content.research_questions + plan.plan.content.gap_questions
                    if plan
                    else [goal]
                ),
                backend,
                top_k=lease.budget.get("max_results", 10),
                source_version_ids=tuple(source_version_ids),
                before_query=lambda: assert_run_continues(engine, identity, lease, started),
            )

        def read(ref: EvidenceReference):
            quote = read_evidence(engine, identity, objects, ref)
            assert_run_continues(engine, identity, lease, started)
            return quote

        def enrich(draft: ReportDraft) -> ReportDraft:
            if preparation_context is None:
                return draft
            body = {
                **draft.body,
                "preparation": preparation_body(
                    preparation_context, draft.claims, answers=preparation_answers
                ),
            }
            return ReportDraft(body, draft.claims)

        with checkpoint_for(settings, identity, lease) as saver:
            assert_run_continues(engine, identity, lease, started)
            graph = build_research_graph(retrieve, read, unknowns=source_unknowns).compile(
                checkpointer=saver
            )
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
        draft = _draft_from_state(state)
        # Owner-specific background links stay outside workspace-visible legacy
        # checkpoints. Both fresh and resumed extract states use the same draft.
        if preparation:
            validate_preparation_draft(draft, lease.goal)
        if preparation and "preparation" not in draft.body:
            draft = enrich(draft)
        outcome = _report_outcome(
            available_source_count=len(source_version_ids),
            permanent_unavailable_count=permanent_unavailable,
            claim_count=len(draft.claims),
        )
        report_id = persist_report(engine, identity, lease, draft, outcome=outcome)
        return {
            "task_id": str(lease.task_id),
            "run_id": str(lease.run_id),
            "report_id": str(report_id),
        }
    except FencedRunError as exc:
        if v2:
            projection = _project_committed_unknown(engine, identity, lease, exc)
            if projection is not None:
                return projection
        raise
    except DBAPIError as exc:
        original = exc.orig
        primary = getattr(getattr(original, "diag", None), "message_primary", None)
        sqlstate = getattr(original, "sqlstate", None)
        if (
            v2
            and sqlstate == "42501"
            and primary
            in {
                "model publish evidence unavailable",
                "model publish authorization denied",
            }
            and _has_unpublished_succeeded_model_result(engine, identity, lease)
        ):
            control = _stop_model_publish_or_finish_control(engine, identity, lease)
            if control is not None:
                return control
        if v2:
            # A checkpoint rejected by the lease trigger can follow an UNKNOWN
            # commit; the ledger, not the rejected write, states the outcome.
            projection = _project_committed_unknown(engine, identity, lease, exc)
            if projection is not None:
                return projection
        raise
    except (
        GenerationError,
        SourceError,
        ResearchTaskError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        # A revoked source discovered while re-reading the seal must not destroy an
        # existing, unpublished SUCCEEDED model result. Only the v2 route with that
        # exact code and a database-confirmed SUCCEEDED operation is preserved; the
        # original SourceError is re-raised after stopping for explicit keyed
        # recovery, so the caller still sees a failure. Other errors keep their handling.
        if (
            v2
            and isinstance(exc, SourceError)
            and exc.code == "evidence_unavailable"
            and _has_unpublished_succeeded_model_result(engine, identity, lease)
        ):
            control = _stop_model_publish_or_finish_control(engine, identity, lease)
            if control is not None:
                return control
            raise
        if v2:
            # A send classified UNKNOWN here already wrote the authoritative
            # reconciling outcome and released the lease; report it instead of
            # trying to finish a run that is no longer running.
            projection = _project_committed_unknown(engine, identity, lease, exc)
            if projection is not None:
                return projection
        code = (
            exc.code
            if isinstance(exc, (GenerationError, SourceError, ResearchTaskError))
            else "research_failed"
        )
        if code == "research_failed":
            # Domain errors carry their own codes; anything else is a defect and
            # must stay diagnosable without widening the client-facing payload.
            logger.exception("research run failed with an unmapped %s", type(exc).__name__)
        status = (
            "cancelled"
            if code == "task_cancelled"
            else ("paused" if code == "task_paused" else "failed")
        )
        failure = {
            "task_id": str(lease.task_id),
            "run_id": str(lease.run_id),
            "error": code,
        }
        failure_detail = None
        if isinstance(exc, GenerationError):
            safe_stage, safe_value = _safe_failure_detail(
                exc.safe_failure_stage, exc.safe_failure_value
            )
            if safe_stage is not None:
                failure["failure_stage"] = safe_stage
            if safe_value is not None:
                failure["failure_value"] = safe_value
            if status == "failed":
                failure_detail = {
                    key: failure[key]
                    for key in ("failure_stage", "failure_value")
                    if key in failure
                } or None
        try:
            finished = mark_run_finished(
                engine, identity, lease, status, code, failure_detail=failure_detail
            )
        except FencedRunError as fenced:
            # A refused finish is also just a lost race: if this run's UNKNOWN
            # already committed, that is the outcome, not the fencing refusal.
            if v2:
                projection = _project_committed_unknown(engine, identity, lease, fenced)
                if projection is not None:
                    return projection
            raise
        if finished == "model_result_unknown":
            # The finish classified an expired STARTED send as UNKNOWN. That
            # commit owns the run/task outcome, so report the authoritative
            # reconciling projection rather than the triggering failure code.
            projection = _unknown_projection(engine, identity, lease)
            if projection is None:
                raise ResearchTaskError("model_ledger_inconsistent")
            return projection
        return failure
    finally:
        if client is not None:
            client.close()
