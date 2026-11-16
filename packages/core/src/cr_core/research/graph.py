"""Small LangGraph research graph with deterministic, evidence-gated output."""

from __future__ import annotations

import json
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from cr_core.research.report import ReportDraft, build_deterministic_report
from cr_core.sources.retrieval import EvidenceReference
from cr_core.sources.snapshot import SourceError


class ResearchState(TypedDict, total=False):
    task_id: str
    run_id: str
    goal: str
    references: list[dict[str, Any]]
    verified_quotes: dict[str, str]
    report: dict[str, Any]


def build_research_graph(
    retrieve: Callable[[str], tuple[EvidenceReference, ...]],
    read_evidence: Callable[[EvidenceReference], str],
    *,
    unknowns: tuple[str, ...] = (),
    enrich_report: Callable[[ReportDraft], ReportDraft] | None = None,
):
    def retrieve_node(state: ResearchState) -> dict[str, Any]:
        refs = retrieve(state["goal"])
        return {"references": [ref.model_dump(mode="json") for ref in refs]}

    def verify_node(state: ResearchState) -> dict[str, Any]:
        quotes: dict[str, str] = {}
        for raw in state.get("references", []):
            ref = EvidenceReference.model_validate_json(json.dumps(raw))
            try:
                quote = read_evidence(ref)
            except SourceError:
                raise
            if quote != ref.text:
                raise SourceError("evidence_quote_mismatch")
            quotes[str(ref.chunk_id)] = quote
        return {"verified_quotes": quotes}

    def report_node(state: ResearchState) -> dict[str, Any]:
        refs = tuple(
            EvidenceReference.model_validate_json(json.dumps(raw))
            for raw in state.get("references", [])
        )
        quotes = state.get("verified_quotes", {})
        draft = build_deterministic_report(
            state["goal"],
            refs,
            lambda ref: quotes.get(str(ref.chunk_id), ""),
            unknowns=unknowns,
        )
        if enrich_report is not None:
            draft = enrich_report(draft)
        return {"report": {"body": draft.body, "claims": _serialize_claims(draft)}}

    graph = StateGraph(ResearchState)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("verify_evidence", verify_node)
    graph.add_node("synthesize", report_node)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "verify_evidence")
    graph.add_edge("verify_evidence", "synthesize")
    graph.add_edge("synthesize", END)
    return graph


def _serialize_claims(draft: ReportDraft) -> list[dict[str, Any]]:
    return [
        {
            "claim_id": str(claim.claim_id),
            "text": claim.text,
            "claim_type": claim.claim_type,
            "review_status": claim.review_status,
            "citations": [ref.model_dump(mode="json") for ref in claim.citations],
        }
        for claim in draft.claims
    ]
