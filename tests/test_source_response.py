"""Synthetic wire-size regression; no network/model/database substitutes for live tests."""

import io
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.sources.response import MAX_RESULT_BYTES, serialize_response, write_response
from cr_core.sources.search_cli import main
from cr_core.sources.snapshot import SourceError


@pytest.mark.parametrize("text", ["中文😀\r\n", "ascii", '"\\\t'])
def test_exact_wire_boundary_includes_wrapper_and_newline(monkeypatch, text):
    response = {"success": True, "hits": [{"text": text, "locator": {"path": "中文😀.md"}}]}
    expected = json.dumps(response, ensure_ascii=True, separators=(",", ":")) + "\n"
    size = len(expected.encode("ascii"))
    monkeypatch.setattr("cr_core.sources.response.MAX_RESULT_BYTES", size)
    assert serialize_response(response) == expected
    monkeypatch.setattr("cr_core.sources.response.MAX_RESULT_BYTES", size - 1)
    with pytest.raises(SourceError, match="response_too_large"):
        serialize_response(response)
    # A payload can fit while its actual success envelope does not.
    monkeypatch.setattr(
        "cr_core.sources.response.MAX_RESULT_BYTES", len(json.dumps(response["hits"]).encode())
    )
    with pytest.raises(SourceError, match="response_too_large"):
        serialize_response(response)


def test_twenty_legal_length_unicode_hits_exceed_wire_limit():
    response = {
        "success": True,
        "hits": [{"text": "中文😀" * 5333, "locator": {"path": "中文.md"}}] * 20,
    }
    assert len(json.dumps(response, ensure_ascii=False).encode()) < MAX_RESULT_BYTES
    assert len(json.dumps(response, ensure_ascii=True).encode()) > MAX_RESULT_BYTES
    with pytest.raises(SourceError, match="response_too_large"):
        serialize_response(response)


def test_evidence_wrapper_and_repeated_quote_count_towards_limit(monkeypatch):
    reference = {"text": "中文😀", "locator": {"path": "中文.md"}}
    response = {
        "success": True,
        "verified": True,
        "reference": reference,
        "restored_text": reference["text"],
    }
    size = len(serialize_response(response).encode("ascii"))
    monkeypatch.setattr("cr_core.sources.response.MAX_RESULT_BYTES", size - 1)
    with pytest.raises(SourceError, match="response_too_large"):
        serialize_response(response)


def test_binary_output_has_exact_checked_bytes_even_with_windows_text_translation(monkeypatch):
    response = {"success": True, "hits": [{"text": "中文😀"}]}
    wire = serialize_response(response).encode("ascii")
    monkeypatch.setattr("cr_core.sources.response.MAX_RESULT_BYTES", len(wire))
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="ascii", newline="\r\n")
    write_response(response, console.buffer)
    console.flush()
    assert buffer.getvalue() == wire and len(buffer.getvalue()) == len(wire)


def test_cli_rechecks_complete_response_without_partial_stdout(monkeypatch, capsys):
    monkeypatch.setenv("import_workspace_id", str(uuid4()))
    monkeypatch.setenv("import_actor_id", str(uuid4()))
    monkeypatch.setattr("cr_core.sources.search_cli.get_settings", lambda: None)
    monkeypatch.setattr("cr_core.sources.search_cli.database_health", lambda _: None)
    monkeypatch.setattr(
        "cr_core.sources.search_cli.create_db_engine",
        lambda _: SimpleNamespace(dispose=lambda: None),
    )
    hit = SimpleNamespace(
        model_dump=lambda **_: {"text": "中文😀" * 5333, "locator": {"path": "中文.md"}}
    )
    monkeypatch.setattr("cr_core.sources.search_cli.search_keywords", lambda *a, **kw: (hit,) * 20)
    assert main(["query", "合成输入", "--top-k", "20"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err) == {"success": False, "error": "response_too_large"}
