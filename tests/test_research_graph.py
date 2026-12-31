"""Deterministic synthetic graph tests; no model, network, or object store is used."""

from uuid import uuid4

import pytest
from cr_core.research.graph import build_research_graph
from cr_core.research.report import NO_EVIDENCE_LIMITATION, ReportError, build_deterministic_report
from cr_core.research.tasks import ResearchTaskError
from cr_core.research.workflow import _invoke_from_checkpoint, _report_outcome
from cr_core.sources.markdown import MarkdownLocator
from cr_core.sources.retrieval import EvidenceReference
from cr_core.sources.snapshot import SourceIdentity


def reference(text="合成证据😀"):
    source = SourceIdentity(
        repository_uri="https://github.com/synthetic/docs",
        path="README.md",
        commit_sha="a" * 40,
    )
    locator = MarkdownLocator(
        source=source,
        snapshot_sha256="b" * 64,
        chunk_sha256="c" * 64,
        line_start=1,
        line_end=1,
        char_start=0,
        char_end=len(text),
        byte_start=0,
        byte_end=len(text.encode()),
    )
    return EvidenceReference(
        source_id=uuid4(), source_version_id=uuid4(), chunk_id=uuid4(), text=text, locator=locator
    )


def test_graph_restores_evidence_before_deterministic_report():
    ref = reference()
    graph = build_research_graph(lambda goal: (ref,), lambda item: item.text).compile()
    result = graph.invoke({"goal": "合成问题"})
    assert result["verified_quotes"] == {str(ref.chunk_id): ref.text}
    assert result["report"]["body"]["adapter"] == "deterministic-copy-v1"
    assert result["report"]["claims"][0]["citations"][0]["source_version_id"] == str(
        ref.source_version_id
    )


def test_empty_retrieval_is_explicit_unknown():
    graph = build_research_graph(lambda goal: (), lambda item: item.text).compile()
    result = graph.invoke({"goal": "没有命中"})
    assert result["report"]["body"]["claims"] == []
    assert result["report"]["body"]["unknowns"] == [NO_EVIDENCE_LIMITATION]


def test_graph_carries_source_coverage_limitation_into_unknown_report():
    graph = build_research_graph(
        lambda goal: (),
        lambda item: item.text,
        unknowns=("有 1 个声明来源永久不可用；报告仅覆盖可用来源。",),
    ).compile()
    result = graph.invoke({"goal": "部分来源不可用"})
    assert result["report"]["body"]["unknowns"] == [
        NO_EVIDENCE_LIMITATION,
        "有 1 个声明来源永久不可用；报告仅覆盖可用来源。",
    ]


def test_report_outcome_is_driven_by_execution_facts_only():
    assert (
        _report_outcome(available_source_count=1, permanent_unavailable_count=0, claim_count=2)
        == "succeeded"
    )
    assert (
        _report_outcome(available_source_count=1, permanent_unavailable_count=1, claim_count=2)
        == "partial"
    )
    assert (
        _report_outcome(available_source_count=1, permanent_unavailable_count=0, claim_count=0)
        == "partial"
    )
    with pytest.raises(ResearchTaskError, match="no_usable_sources"):
        _report_outcome(available_source_count=0, permanent_unavailable_count=2, claim_count=2)


def test_report_rejects_unverified_quote():
    ref = reference()
    with pytest.raises(ReportError, match="citation_quote_mismatch"):
        build_deterministic_report("问题", (ref,), lambda item: "篡改")


class _CheckpointGraph:
    def __init__(self, values, next_steps=()):
        self.state = type("State", (), {"values": values, "next": next_steps})()
        self.calls = []

    def get_state(self, config):
        return self.state

    def invoke(self, value, config, durability):
        self.calls.append((value, config, durability))
        return {"report": {"body": {"adapter": "deterministic-copy-v1"}}}


def test_checkpoint_recovery_does_not_resubmit_initial_input():
    graph = _CheckpointGraph({"report": {"body": {"adapter": "deterministic-copy-v1"}}})
    result = _invoke_from_checkpoint(graph, {"goal": "初始输入"}, {"configurable": {}})
    assert result["report"]
    assert graph.calls == []


def test_checkpoint_recovery_resumes_pending_node_without_initial_input():
    graph = _CheckpointGraph({"goal": "已保存"}, ("verify_evidence",))
    result = _invoke_from_checkpoint(graph, {"goal": "错误初始输入"}, {"configurable": {}})
    assert result["report"]
    assert graph.calls[0][0] is None
