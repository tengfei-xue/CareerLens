"""Deterministic report contract and evidence-gated persistence."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import Engine, text

from cr_core.preparation import _digest
from cr_core.research.answer_batches import validate_answer_batches
from cr_core.research.catalog import uses_model_report
from cr_core.research.interview_expressions import build_interview_expressions
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.planning import execution_plan
from cr_core.research.preparation_context import (
    load_preparation_answers,
    load_preparation_context,
    preparation_body,
)
from cr_core.research.preparation_report import PreparationReport
from cr_core.research.tasks import FencedRunError, ResearchTaskError, RunLease
from cr_core.research.user_questions import questions_for_focus
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, SavedSourceText, read_snapshot_markdown
from cr_core.sources.snapshot import Contract
from cr_core.tenancy import WorkspaceContext, workspace_session


class ReportError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


ReportOutcome = Literal["succeeded", "partial"]


class ReportClaimPayload(Contract):
    id: UUID
    type: str = Field(pattern=r"^(fact|inference|unknown)$")
    review_status: str = Field(pattern=r"^(verified|unverified|unknown)$")
    text: str = Field(min_length=1, max_length=16_000)
    citation_ids: list[UUID]


class ReportPayload(Contract):
    schema_version: str = "research-report-v1"
    adapter: str = "deterministic-copy-v1"
    goal: str = Field(min_length=1, max_length=4000)
    claims: list[ReportClaimPayload]
    unknowns: list[str]
    preparation: PreparationReport | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


@dataclass(frozen=True)
class VerifiedClaim:
    claim_id: UUID
    text: str
    claim_type: str
    review_status: str
    citations: tuple[EvidenceReference, ...]


@dataclass(frozen=True)
class ReportDraft:
    body: dict
    claims: tuple[VerifiedClaim, ...]


NO_EVIDENCE_LIMITATION = "已处理可用来源，但没有找到可核验的证据；本报告不包含事实性结论。"


def build_deterministic_report(
    goal: str,
    references: tuple[EvidenceReference, ...],
    restore_quote,
    *,
    unknowns: tuple[str, ...] = (),
) -> ReportDraft:
    """Synthetic local adapter: every fact is copied from verified source text.

    This is deliberately not a model capability claim. A future provider adapter
    may propose claims, but this gate still requires IDs from the retrieved set and
    a successful read_evidence call for every factual citation.
    """
    claims: list[VerifiedClaim] = []
    for reference in references:
        quote = restore_quote(reference)
        if quote != reference.text:
            raise ReportError("citation_quote_mismatch")
        claims.append(VerifiedClaim(uuid4(), reference.text, "fact", "verified", (reference,)))
    if not claims:
        body = {
            "schema_version": "research-report-v1",
            "adapter": "deterministic-copy-v1",
            "goal": goal,
            "claims": [],
            "unknowns": [NO_EVIDENCE_LIMITATION, *unknowns],
        }
    else:
        body = {
            "schema_version": "research-report-v1",
            "adapter": "deterministic-copy-v1",
            "goal": goal,
            "claims": [
                {
                    "id": str(claim.claim_id),
                    "type": claim.claim_type,
                    "review_status": claim.review_status,
                    "text": claim.text,
                    "citation_ids": [str(ref.chunk_id) for ref in claim.citations],
                }
                for claim in claims
            ],
            "unknowns": list(unknowns),
        }
    try:
        body = ReportPayload.model_validate_json(json.dumps(body, ensure_ascii=False)).model_dump(
            mode="json"
        )
    except ValueError:
        raise ReportError("invalid_report_schema") from None
    return ReportDraft(body, tuple(claims))


def _validate_outcome(outcome: str) -> ReportOutcome:
    if outcome not in {"succeeded", "partial"}:
        raise ReportError("invalid_report_outcome")
    return outcome


def validate_preparation_draft(draft: ReportDraft, goal: str) -> None:
    try:
        payload = ReportPayload.model_validate_json(json.dumps(draft.body, ensure_ascii=False))
    except ValueError:
        raise ResearchTaskError("invalid_preparation_report_schema") from None
    expected_claims = [
        {
            "id": str(claim.claim_id),
            "type": claim.claim_type,
            "review_status": claim.review_status,
            "text": claim.text,
            "citation_ids": [str(ref.chunk_id) for ref in claim.citations],
        }
        for claim in draft.claims
    ]
    if (
        payload.schema_version != "research-report-v1"
        or payload.adapter != "deterministic-copy-v1"
        or payload.goal != goal
        or draft.body["claims"] != expected_claims
    ):
        raise ResearchTaskError("invalid_preparation_report_schema")


def persist_report(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    draft: ReportDraft,
    *,
    outcome: ReportOutcome,
) -> UUID:
    outcome = _validate_outcome(outcome)
    report_id = uuid4()
    with workspace_session(engine, identity) as session:
        task = session.execute(
            text("""
            SELECT t.current_run_id,t.cancel_requested,t.pause_requested,t.owner_id,
                t.model_ledger_required task_model,r.model_ledger_required run_model,
                r.graph_version,r.input_snapshot
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task FOR UPDATE OF t,r
            """),
            {"workspace": identity.workspace_id, "task": lease.task_id},
        ).one_or_none()
        if task is None or task.current_run_id != lease.run_id:
            raise FencedRunError()
        if task.input_snapshot.get("schema_version") == "profile-plan-v2":
            raise ResearchTaskError("model_workflow_not_enabled")
        if task.cancel_requested:
            raise ResearchTaskError("task_cancelled")
        if task.pause_requested:
            raise ResearchTaskError("task_paused")
        plan = execution_plan(task.input_snapshot)
        if plan is not None and plan.preparation is not None:
            if task.owner_id != identity.actor_id:
                raise ReportError("preparation_owner_mismatch")
            validate_preparation_draft(draft, lease.goal)
            context = load_preparation_context(session, identity, plan)
            answers = load_preparation_answers(session, identity, lease.run_id, context)
            if draft.body.get("preparation") != preparation_body(
                context, draft.claims, answers=answers
            ):
                raise ReportError("preparation_report_mismatch")
        elif draft.body.get("preparation") is not None:
            raise ReportError("preparation_report_unbound")
        if not draft.claims:
            if not draft.body.get("unknowns"):
                raise ReportError("report_without_claims_requires_limitation")
            if outcome != "partial":
                raise ReportError("report_without_claims_requires_partial")
        existing = session.execute(
            text("SELECT id FROM research_reports WHERE workspace_id=:workspace AND run_id=:run"),
            {"workspace": identity.workspace_id, "run": lease.run_id},
        ).scalar_one_or_none()
        valid = session.execute(
            text("""
            SELECT 1 FROM research_runs WHERE workspace_id=:workspace AND id=:run
              AND task_id=:task AND status='running' AND lease_owner=:owner
              AND generation=:generation AND fencing_token=:token AND lease_until>clock_timestamp()
            """),
            {
                "workspace": identity.workspace_id,
                "run": lease.run_id,
                "task": lease.task_id,
                "owner": lease.owner,
                "token": lease.fencing_token,
                "generation": lease.generation,
            },
        ).scalar_one_or_none()
        if valid is None:
            raise FencedRunError()
        if existing is not None:
            _publish_terminal(session, identity, lease, outcome)
            return existing
        revision = session.execute(
            text("""
            SELECT coalesce(max(revision),0)+1 FROM research_reports
            WHERE workspace_id=:workspace AND task_id=:task
            """),
            {"workspace": identity.workspace_id, "task": lease.task_id},
        ).scalar_one()
        session.execute(
            text("""
            INSERT INTO research_reports(workspace_id,id,task_id,run_id,revision,schema_version,body_json)
            VALUES (:workspace,:id,:task,:run,:revision,'research-report-v1',CAST(:body AS jsonb))
            """),
            {
                "workspace": identity.workspace_id,
                "id": report_id,
                "task": lease.task_id,
                "run": lease.run_id,
                "revision": revision,
                "body": json.dumps(draft.body, ensure_ascii=False),
            },
        )
        for claim in draft.claims:
            session.execute(
                text("""
                INSERT INTO research_claims(workspace_id,report_id,id,claim_type,text,review_status)
                VALUES (:workspace,:report,:claim,:type,:text,:review)
                """),
                {
                    "workspace": identity.workspace_id,
                    "report": report_id,
                    "claim": claim.claim_id,
                    "type": claim.claim_type,
                    "text": claim.text,
                    "review": claim.review_status,
                },
            )
            for ordinal, ref in enumerate(claim.citations):
                session.execute(
                    text("""
                    INSERT INTO research_citations(workspace_id,report_id,claim_id,ordinal,source_id,
                        source_version_id,chunk_id,quote,locator_json)
                    VALUES (:workspace,:report,:claim,:ordinal,:source,:version,:chunk,:quote,CAST(:locator AS jsonb))
                    """),
                    {
                        "workspace": identity.workspace_id,
                        "report": report_id,
                        "claim": claim.claim_id,
                        "ordinal": ordinal,
                        "source": ref.source_id,
                        "version": ref.source_version_id,
                        "chunk": ref.chunk_id,
                        "quote": ref.text,
                        "locator": json.dumps(
                            ref.locator.model_dump(mode="json"), ensure_ascii=False
                        ),
                    },
                )
        _publish_terminal(session, identity, lease, outcome)
    return report_id


def _publish_terminal(
    session, identity: WorkspaceContext, lease: RunLease, outcome: ReportOutcome
) -> None:
    updated = session.execute(
        text("""
        UPDATE research_runs SET status=:status,lease_owner=NULL,lease_until=NULL,
            finished_at=now(),error_code=NULL
        WHERE workspace_id=:workspace AND id=:run AND task_id=:task AND status='running'
          AND lease_owner=:owner AND fencing_token=:token AND lease_until>clock_timestamp()
        """),
        {
            "workspace": identity.workspace_id,
            "run": lease.run_id,
            "task": lease.task_id,
            "owner": lease.owner,
            "token": lease.fencing_token,
            "status": outcome,
        },
    ).rowcount
    if updated != 1:
        raise FencedRunError()
    session.execute(
        text("""
        UPDATE research_tasks SET status=:status,updated_at=now(),version=version+1
        WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run
        """),
        {
            "workspace": identity.workspace_id,
            "task": lease.task_id,
            "run": lease.run_id,
            "status": outcome,
        },
    )
    session.execute(
        text("""
        INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
        SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,:status,'{}'::jsonb
        FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
        """),
        {
            "workspace": identity.workspace_id,
            "task": lease.task_id,
            "run": lease.run_id,
            "status": outcome,
        },
    )


def load_report(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text("""
            SELECT r.id,r.task_id,r.run_id,r.revision,r.schema_version,r.body_json,r.created_at,
                t.owner_id,t.model_ledger_required task_model,
                run.model_ledger_required run_model,run.graph_version,
                run.input_snapshot->>'schema_version' input_schema,
                CASE WHEN t.owner_id=:actor THEN run.input_snapshot#>>'{preparation,role_id}'
                     END AS role_id
            FROM research_reports r JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            JOIN research_runs run ON run.workspace_id=r.workspace_id AND run.id=r.run_id
            WHERE r.workspace_id=:workspace AND r.task_id=:task
              AND (
                (coalesce(run.input_snapshot->>'schema_version','legacy')
                 NOT IN ('profile-plan-v1','profile-plan-v2')
                 AND NOT t.model_ledger_required AND NOT run.model_ledger_required
                 AND run.graph_version='research-v1')
                OR t.owner_id=:actor
              )
            ORDER BY r.revision DESC LIMIT 1
            """),
                {"workspace": identity.workspace_id, "task": task_id, "actor": identity.actor_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ReportError("report_not_found")
        if (
            row["input_schema"] in {"profile-plan-v1", "profile-plan-v2"}
            or row["task_model"]
            or row["run_model"]
            or row["graph_version"] != "research-v1"
        ) and row["owner_id"] != identity.actor_id:
            raise ReportError("report_not_found")
        citations = (
            session.execute(
                text("""
            SELECT claim_id,ordinal,source_id,source_version_id,chunk_id,quote,locator_json
            FROM research_citations WHERE workspace_id=:workspace AND report_id=:report
            ORDER BY claim_id,ordinal
            """),
                {"workspace": identity.workspace_id, "report": row["id"]},
            )
            .mappings()
            .all()
        )
    result = {
        key: value
        for key, value in row.items()
        if key not in {"owner_id", "task_model", "run_model", "graph_version", "input_schema"}
        and (key != "role_id" or value is not None)
    }
    result["citations"] = [dict(item) for item in citations]
    return result


def load_task_report(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    """Load the current task report through its version-appropriate read path."""
    with workspace_session(engine, identity) as session:
        task = (
            session.execute(
                text("""
                SELECT t.current_run_id,t.model_ledger_required task_model,
                       r.model_ledger_required run_model,r.graph_version,
                       r.input_snapshot->>'schema_version' input_schema
                FROM research_tasks t LEFT JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.id=:task
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
            .mappings()
            .one_or_none()
        )
    if task is None:
        raise ReportError("report_not_found")

    model_report = uses_model_report(
        task["input_schema"], task["task_model"], task["run_model"], task["graph_version"]
    )
    if model_report:
        if task["current_run_id"] is None:
            raise ReportError("report_not_found")
        report = load_published_report(engine, identity, task["current_run_id"])
    else:
        report = load_report(engine, identity, task_id)
    return _with_task_context(engine, identity, task_id, _reconcile_preparation_citations(report))


def _reconcile_preparation_citations(report: dict) -> dict:
    """Drop preparation references that no published claim verifies.

    Old reports could expose sealed excerpts in preparation blocks even though
    the report gates never published them as claims. Readers must not see
    citations that cannot be opened, and the read path must not invent
    replacements: unresolved ids are removed and the target becomes
    ``not_found``.
    """

    body = report.get("body_json")
    if not isinstance(body, dict):
        return report
    preparation = body.get("preparation")
    if not isinstance(preparation, dict):
        return report
    verified: set[str] = set()
    claims = body.get("claims")
    citations = report.get("citations")
    if not isinstance(claims, list) or not isinstance(citations, list):
        return report
    claim_chunks: dict[str, set[str]] = {}
    for claim in claims:
        if (
            isinstance(claim, dict)
            and claim.get("type") == "fact"
            and claim.get("review_status") == "verified"
            and isinstance(claim.get("id"), str)
            and isinstance(claim.get("citation_ids"), list)
        ):
            claim_chunks[claim["id"]] = {
                item for item in claim["citation_ids"] if isinstance(item, str)
            }
    for citation in citations:
        if not isinstance(citation, dict):
            continue
        chunk_id = str(citation.get("chunk_id"))
        if chunk_id in claim_chunks.get(str(citation.get("claim_id")), set()):
            verified.add(chunk_id)

    def reconcile(target: dict) -> None:
        ids = target.get("citation_ids")
        if not isinstance(ids, list):
            return
        kept = list(
            dict.fromkeys(item for item in ids if isinstance(item, str) and item in verified)
        )
        if kept == ids:
            return
        target["citation_ids"] = kept
        if not kept:
            target["material_status"] = "not_found"
        elif target.get("material_status") not in {"keyword_related", "model_referenced"}:
            target["material_status"] = "model_referenced"

    cleaned = deepcopy(preparation)
    sections = cleaned.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if isinstance(section, dict) and isinstance(section.get("items"), list):
                for item in section["items"]:
                    if isinstance(item, dict):
                        reconcile(item)
    focus_points = cleaned.get("focus_points")
    if isinstance(focus_points, list):
        for point in focus_points:
            if isinstance(point, dict):
                reconcile(point)
    if cleaned == preparation:
        return report
    return {**report, "body_json": {**body, "preparation": cleaned}}


def _with_task_context(
    engine: Engine, identity: WorkspaceContext, task_id: UUID, report: dict
) -> dict:
    """Attach task metadata, revision history and a stored model overview."""
    with workspace_session(engine, identity, read_only=True) as session:
        task = (
            session.execute(
                text("""
                SELECT t.status,t.updated_at,r.finished_at AS completed_at,
                       rv.title AS role_title,rv.company AS role_company
                FROM research_tasks t LEFT JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                LEFT JOIN role_versions rv ON rv.workspace_id=t.workspace_id AND rv.owner_id=t.owner_id
                  AND rv.role_id::text=r.input_snapshot->'preparation'->>'role_id'
                  AND rv.revision::text=r.input_snapshot->'preparation'->>'role_revision'
                WHERE t.workspace_id=:workspace AND t.id=:task
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
            .mappings()
            .one_or_none()
        )
        revisions = (
            session.execute(
                text("""
                SELECT DISTINCT r.revision,r.run_id,r.created_at,
                       EXISTS (SELECT 1 FROM model_report_publications p
                         WHERE p.workspace_id=r.workspace_id AND p.report_id=r.id) AS published
                FROM research_reports r
                WHERE r.workspace_id=:workspace AND r.task_id=:task
                ORDER BY r.revision
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
            .mappings()
            .all()
        )
    preparation = (report.get("body_json") or {}).get("preparation") or {}
    stored_overview = preparation.get("overview")
    # Older reports carry no model-authored overview. Never rebuild one from
    # requirement counts or JD text; the detail page asks for regeneration.
    overview = stored_overview if isinstance(stored_overview, dict) else None
    return {
        **report,
        "task": (
            {
                "task_id": str(task_id),
                "status": task["status"],
                "updated_at": task["updated_at"],
                "completed_at": task["completed_at"],
                "role_title": task["role_title"],
                "role_company": task["role_company"],
            }
            if task
            else None
        ),
        "revisions": [
            {
                "revision": row["revision"],
                "run_id": row["run_id"],
                "created_at": row["created_at"],
                "published": row["published"],
            }
            for row in revisions
        ],
        "overview": overview,
    }


def load_published_report(engine: Engine, identity: WorkspaceContext, run_id: UUID) -> dict:
    """Load a model-v2 publication through the owner-bound publication row."""

    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text(
                    """
                SELECT p.report_id,p.run_id,p.task_id,p.operation_id,p.result_sha256,
                       p.readback_sha256,p.created_at,r.revision,r.schema_version,
                       r.body_json,t.owner_id,run.input_snapshot#>>'{preparation,role_id}' AS role_id
                FROM model_report_publications p
                JOIN research_reports r
                  ON r.workspace_id=p.workspace_id AND r.id=p.report_id
                JOIN research_tasks t
                  ON t.workspace_id=p.workspace_id AND t.id=p.task_id
                JOIN research_runs run
                  ON run.workspace_id=p.workspace_id AND run.task_id=p.task_id AND run.id=p.run_id
                WHERE p.workspace_id=:workspace AND p.run_id=:run
                  AND t.owner_id=:actor
                """
                ),
                {"workspace": identity.workspace_id, "run": run_id, "actor": identity.actor_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ReportError("report_not_found")
        claims = (
            session.execute(
                text(
                    """
                SELECT id AS claim_id,claim_type,text,review_status
                FROM research_claims
                WHERE workspace_id=:workspace AND report_id=:report
                ORDER BY id
                """
                ),
                {"workspace": identity.workspace_id, "report": row["report_id"]},
            )
            .mappings()
            .all()
        )
        citations = (
            session.execute(
                text(
                    """
                SELECT claim_id,ordinal,source_id,source_version_id,chunk_id,quote,locator_json
                FROM research_citations
                WHERE workspace_id=:workspace AND report_id=:report
                ORDER BY claim_id,ordinal
                """
                ),
                {"workspace": identity.workspace_id, "report": row["report_id"]},
            )
            .mappings()
            .all()
        )

    result = {
        key: value
        for key, value in row.items()
        if key != "owner_id" and (key != "role_id" or value is not None)
    }
    result["claims"] = [dict(item) for item in claims]
    result["citations"] = [dict(item) for item in citations]
    return result


def read_citation_source(
    engine: Engine,
    identity: WorkspaceContext,
    objects: SnapshotObjects,
    task_id: UUID,
    chunk_id: UUID,
) -> SavedSourceText:
    """Read the immutable saved source referenced by the owner's published report."""
    report = load_task_report(engine, identity, task_id)
    try:
        claims = report["body_json"]["claims"]
        citations = report["citations"]
        if not isinstance(claims, list) or not isinstance(citations, list):
            raise ValueError
        claim_bindings: dict[UUID, set[UUID]] = {}
        for claim in claims:
            if not isinstance(claim, dict):
                raise ValueError
            claim_id = UUID(str(claim["id"]))
            citation_ids = claim["citation_ids"]
            if not isinstance(citation_ids, list) or not all(
                isinstance(item, str) for item in citation_ids
            ):
                raise ValueError
            claim_bindings[claim_id] = {UUID(item) for item in citation_ids}

        references: dict[str, EvidenceReference] = {}
        for citation in citations:
            if not isinstance(citation, dict) or UUID(str(citation["chunk_id"])) != chunk_id:
                continue
            claim_id = UUID(str(citation["claim_id"]))
            if chunk_id not in claim_bindings.get(claim_id, set()):
                raise ValueError
            reference = EvidenceReference.model_validate(
                {
                    "source_id": citation["source_id"],
                    "source_version_id": citation["source_version_id"],
                    "chunk_id": citation["chunk_id"],
                    "text": citation["quote"],
                    "locator": citation["locator_json"],
                }
            )
            references[reference.model_dump_json()] = reference
        if len(references) != 1:
            raise ValueError
        reference = next(iter(references.values()))
    except (KeyError, TypeError, ValueError):
        raise ReportError("citation_source_unavailable") from None
    return read_snapshot_markdown(engine, identity, objects, reference)


def load_interview_expressions(
    engine: Engine, identity: WorkspaceContext, report: dict
) -> dict | None:
    """Compose read-only practice prompts from the exact completed report inputs."""
    preparation = report.get("body_json", {}).get("preparation")
    if not isinstance(preparation, dict) or not any(
        isinstance(section, dict) and section.get("kind") == "interview_checklist"
        for section in preparation.get("sections", [])
    ):
        return None

    with workspace_session(engine, identity, read_only=True) as session:
        row = session.execute(
            text("""
            SELECT run.input_snapshot,p.content_json,p.content_sha256,
                   d.snapshot_json#>>'{privacy,use_personal_background}' AS use_background
            FROM research_runs run
            JOIN research_tasks t ON t.workspace_id=run.workspace_id AND t.id=run.task_id
            JOIN interview_preparation_plans d ON d.workspace_id=t.workspace_id
             AND d.owner_id=t.owner_id
             AND d.id::text=run.input_snapshot#>>'{preparation,draft_id}'
            JOIN profile_versions p ON p.workspace_id=d.workspace_id AND p.owner_id=d.owner_id
             AND p.id=d.profile_version_id AND p.revision=d.profile_revision
             AND p.content_sha256=d.profile_sha256
             AND p.id::text=run.input_snapshot#>>'{preparation,profile_version_id}'
             AND p.content_sha256=d.snapshot_json#>>'{profile,sha256}'
            WHERE run.workspace_id=:workspace AND run.id=:run
             AND t.id=:task AND t.owner_id=:actor
            """),
            {
                "workspace": identity.workspace_id,
                "actor": identity.actor_id,
                "run": report["run_id"],
                "task": report["task_id"],
            },
        ).one_or_none()
        if row is None:
            return None
        try:
            raw = row.input_snapshot
            plan = (
                ModelPlanSnapshot.model_validate(raw)
                if raw.get("schema_version") == "profile-plan-v2"
                else execution_plan(raw)
            )
            if plan is None or plan.plan.status != "confirmed" or plan.preparation is None:
                return None
            binding = plan.preparation
            if (
                str(binding.draft_id) != preparation["draft_id"]
                or binding.draft_digest != preparation["draft_digest"]
                or "interview_checklist" not in binding.deliverables
                or _digest(row.content_json) != row.content_sha256
            ):
                return None
            context = load_preparation_context(session, identity, plan)
            if isinstance(plan, ModelPlanSnapshot):
                if plan.answer_batches is not None:
                    batches = tuple(plan.answer_batches)
                    validate_answer_batches(questions_for_focus(list(context.focus)), batches)
                    initial = batches[0]
                    answers = {
                        question.requirement_line: answer
                        for question, answer in zip(initial.questions, initial.answers, strict=True)
                    }
                else:
                    answers = (
                        plan.answer_round.answers_for_focus(context.focus)
                        if plan.answer_round
                        else {}
                    )
            else:
                rounds = load_preparation_answers(session, identity, report["run_id"], context)
                answers = {line: entries[0] for line, entries in rounds.items()}
        except (ResearchTaskError, ValueError):
            return None

    return build_interview_expressions(
        plan.request.job.title,
        context.focus,
        {} if row.use_background == "false" else row.content_json,
        answers,
    )
