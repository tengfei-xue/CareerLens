"""Query adaptation tests with explicit counting/search doubles; no runtime claim."""

from types import SimpleNamespace

import pytest
from cr_core.research.workflow import _bounded_research_queries, _retrieve_research_evidence
from cr_core.sources.keywords import query_expression
from cr_core.sources.snapshot import SourceError
from test_research_graph import reference


class CountingBackend:
    def token_count(self, text):
        return len(text) + 2


def test_short_query_keeps_original_single_search_text():
    questions = ("PostgreSQL transactions", "Redis queues")
    assert _bounded_research_queries(questions, CountingBackend()) == ("\n".join(questions),)


@pytest.mark.parametrize(
    "question",
    [
        "数据库事务与个人背景事实。" * 35,
        "identifier_" * 40,
        " " * 300 + "😀" * 190,
        "😀" * 190 + " " * 300,
        "独" + " " * 300 + "立" * 190,
    ],
)
def test_long_question_is_lossless_and_each_piece_obeys_every_budget(question):
    backend = CountingBackend()
    pieces = _bounded_research_queries((question,), backend)
    assert len(pieces) > 1
    assert "".join(pieces) == question
    for piece in pieces:
        if piece.strip():
            query_expression(piece.strip())
            assert len(piece.strip()) <= 512
            assert backend.token_count(piece.strip()) <= 128


def test_many_lexical_terms_split_even_when_model_count_is_small():
    backend = SimpleNamespace(token_count=lambda _: 3)
    question = " ".join(f"word{number}" for number in range(65))
    with pytest.raises(SourceError, match="keyword_query_too_large"):
        query_expression(question)
    pieces = _bounded_research_queries((question,), backend)
    assert len(pieces) > 1
    assert "".join(pieces) == question
    for piece in pieces:
        query_expression(piece)


def test_all_questions_are_searched_with_filter_and_one_global_cap(monkeypatch):
    refs = [reference("one"), reference("two"), reference("three")]
    questions = ("first" * 20, "later" * 20, "last" * 25)
    calls, guards = [], []
    source_ids = (refs[0].source_version_id,)

    def search(engine, identity, query, backend, **kwargs):
        calls.append((query, kwargs))
        return (refs[0], refs[len(calls) % 2 + 1])

    monkeypatch.setattr("cr_core.research.workflow.search_hybrid", search)
    result = _retrieve_research_evidence(
        None,
        None,
        questions,
        CountingBackend(),
        top_k=2,
        source_version_ids=source_ids,
        before_query=lambda: guards.append(True),
    )
    assert [call[0] for call in calls] == list(questions)
    assert len(guards) == len(questions)
    assert all(call[1] == {"top_k": 2, "source_version_ids": source_ids} for call in calls)
    assert len(result) == 2
    assert len({ref.chunk_id for ref in result}) == 2
    assert result[0] == refs[0]


def test_control_failure_stops_before_search(monkeypatch):
    monkeypatch.setattr(
        "cr_core.research.workflow.search_hybrid",
        lambda *args, **kwargs: pytest.fail("search after lost control"),
    )

    def stop():
        raise RuntimeError("lost control")

    with pytest.raises(RuntimeError, match="lost control"):
        _retrieve_research_evidence(
            None,
            None,
            ("query",),
            CountingBackend(),
            top_k=2,
            source_version_ids=("version",),
            before_query=stop,
        )


def test_profile_v2_collection_splits_long_approved_questions_and_deduplicates(monkeypatch):
    from cr_core.research import workflow

    hit = reference("one")
    questions = ["数据库事务隔离" * 48, "分布式系统恢复" * 45]
    content = SimpleNamespace(
        research_questions=questions[:1], gap_questions=questions[1:], source_urls=["url"]
    )
    snapshot = SimpleNamespace(plan=SimpleNamespace(content=content), preparation=None)
    lease = SimpleNamespace(budget={"max_results": 2})
    backend = CountingBackend()
    calls, guards = [], []
    monkeypatch.setattr(workflow, "create_embedding_backend", lambda: backend)
    monkeypatch.setattr(workflow, "normalize_public_markdown_urls", lambda urls: urls)
    monkeypatch.setattr(workflow, "acquire_markdown", lambda url: "source")
    monkeypatch.setattr(workflow, "chunk_markdown", lambda source: "chunk")
    monkeypatch.setattr(workflow, "publish_snapshot", lambda *args, **kwargs: hit)
    monkeypatch.setattr(workflow, "assert_run_continues", lambda *args: guards.append(args[-1]))

    def search(engine, identity, query, model, *, source_version_ids, top_k):
        query_expression(query)
        assert source_version_ids == (hit.source_version_id,) and top_k == 2
        assert model.token_count(query) <= 128
        calls.append(query)
        return (hit,)

    monkeypatch.setattr(workflow, "search_hybrid", search)
    result = workflow._collect_model_evidence(None, None, lease, snapshot, None, 31.5)
    assert len(calls) > 1 and "".join(calls) == "".join(questions)
    assert guards == [31.5] * (len(calls) + 1)
    assert len(result) == 1 and result[0].chunk_id == hit.chunk_id
