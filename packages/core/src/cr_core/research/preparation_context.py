"""Owner-scoped original preparation context and reproducible report binding."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text

from cr_core.preparation_plans import _digest
from cr_core.research.planning import PlanSnapshot, PreparationBinding
from cr_core.research.preparation_report import PreparationFocus, build_preparation_report
from cr_core.research.tasks import ResearchTaskError


@dataclass(frozen=True)
class PreparationContext:
    binding: PreparationBinding
    focus: tuple[PreparationFocus, ...]


def load_preparation_context(session, identity, plan: PlanSnapshot) -> PreparationContext:
    binding = plan.preparation
    if binding is None:
        raise ResearchTaskError("preparation_binding_invalid")
    row = (
        session.execute(
            text("""
        SELECT snapshot_json,snapshot_sha256 FROM interview_preparation_plans
        WHERE workspace_id=:w AND owner_id=:a AND id=:p
        """),
            {"w": identity.workspace_id, "a": identity.actor_id, "p": binding.draft_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ResearchTaskError("preparation_context_unavailable")
    saved = row["snapshot_json"]
    try:
        valid = (
            _digest(saved) == row["snapshot_sha256"] == binding.draft_digest
            and saved["schema_version"] == "interview-preparation-plan-v1"
            and saved["role"]["id"] == str(binding.role_id)
            and saved["role"]["revision"] == binding.role_revision
            and saved["profile"]["version_id"] == str(binding.profile_version_id)
            and saved["profile"]["revision"] == binding.profile_revision
            and saved["deliverables"] == binding.deliverables
            and saved["time_budget_seconds"] == binding.time_budget_seconds
            and saved["role"]["title"].strip() == plan.request.job.title
            and saved["role"]["description"].replace("\r\n", "\n").replace("\r", "\n").strip()
            == plan.request.job.text
        )
        focus = tuple(PreparationFocus.model_validate(item) for item in saved["preparation_focus"])
    except (KeyError, TypeError, ValueError):
        raise ResearchTaskError("preparation_binding_invalid") from None
    if not valid or not focus:
        raise ResearchTaskError("preparation_binding_invalid")
    return PreparationContext(binding, focus)


def preparation_body(context: PreparationContext, claims) -> dict:
    materials = {}
    for claim in claims:
        if claim.claim_type != "fact" or claim.review_status != "verified":
            continue
        for ref in claim.citations:
            if ref.source_version_id not in context.binding.source_version_ids:
                raise ResearchTaskError("preparation_citation_unbound")
            if ref.chunk_id in materials and materials[ref.chunk_id] != ref.text:
                raise ResearchTaskError("preparation_citation_conflict")
            materials[ref.chunk_id] = ref.text
    return build_preparation_report(
        draft_id=context.binding.draft_id,
        draft_digest=context.binding.draft_digest,
        focus=list(context.focus),
        deliverables=context.binding.deliverables,
        verified_materials=materials,
    ).model_dump(mode="json")
