"""Offline synthetic contract tests, plus explicitly enabled REAL local ONNX tests."""

import os
import socket
from pathlib import Path

import numpy as np
import pytest
from cr_core.sources.embedding import (
    DIMENSION,
    LocalEmbedding,
    embed_bundle,
    embed_query,
    model_config,
    model_config_id,
    validate_vector,
)
from cr_core.sources.markdown import restore_quote
from cr_core.sources.snapshot import SourceError
from test_source_publication import artifact as artifact


class SyntheticEmbedding:
    """Explicit deterministic test double, never a real model validation."""

    @property
    def config(self):
        return {**model_config(), "test_double": "synthetic-character-count-v1"}

    def token_count(self, text):
        return len(text) + 2

    def embed(self, text):
        assert self.token_count(text) <= 128
        return (1.0,) + (0.0,) * (DIMENSION - 1)


@pytest.mark.parametrize(
    "content", ["中文😀\r\n重复\n" * 40 + "无末尾换行", "word " * 400, "x" * 1600]
)
def test_windows_cover_every_original_character_and_byte(artifact, content):
    _, snapshot, bundle = artifact(content, max_chars=1600)
    backend = SyntheticEmbedding()
    results = embed_bundle(snapshot, bundle, backend)
    assert len(results) == len(bundle.chunks)
    for result, chunk in zip(results, bundle.chunks, strict=True):
        assert "".join(w.text for w in result.windows) == chunk.text
        assert result.windows[0].locator.char_start == chunk.locator.char_start
        assert result.windows[-1].locator.byte_end == chunk.locator.byte_end
        for w in result.windows:
            assert w.token_count <= 128
            assert restore_quote(snapshot, w.locator, w.text) == w.text
        assert len(result.vector) == 384 and sum(x * x for x in result.vector) == pytest.approx(1)


@pytest.mark.parametrize(
    "vector",
    [
        [1.0] * 383,
        [1.0] * 385,
        [[1.0] * 384],
        [0.0] * 384,
        [float("nan")] * 384,
        [float("inf")] * 384,
        ["bad"] * 384,
    ],
)
def test_invalid_vectors(vector):
    with pytest.raises(SourceError, match="invalid_embedding_vector"):
        validate_vector(vector)


@pytest.mark.parametrize("query", ["", " \n", "x" * 513, "\x00", None])
def test_invalid_queries(query):
    with pytest.raises(SourceError, match="invalid_embedding_query"):
        embed_query(query, SyntheticEmbedding())


def test_token_query_limit_and_no_silent_truncation():
    assert len(embed_query("x" * 126, SyntheticEmbedding())) == 384
    with pytest.raises(SourceError, match="embedding_query_too_long"):
        embed_query("x" * 127, SyntheticEmbedding())


def test_missing_and_corrupt_model_fail_closed(tmp_path):
    with pytest.raises(SourceError, match="embedding_model_missing"):
        LocalEmbedding(tmp_path)
    (tmp_path / "config.json").write_bytes(b"corrupt")
    with pytest.raises(SourceError, match="embedding_file_hash_mismatch"):
        LocalEmbedding(tmp_path)


def test_window_inference_failure_not_partial_success(artifact):
    class Failing(SyntheticEmbedding):
        def embed(self, text):
            raise SourceError("synthetic_inference_failure")

    _, snapshot, bundle = artifact("x" * 1600, max_chars=1600)
    with pytest.raises(SourceError, match="synthetic_inference_failure"):
        embed_bundle(snapshot, bundle, Failing())


@pytest.fixture(scope="module")
def real_model():
    root = os.environ.get("local_embedding_dir")
    if not root:
        pytest.skip("UNVERIFIED real local model: set local_embedding_dir; never download")
    return LocalEmbedding(Path(root))


@pytest.mark.local_model
def test_real_local_model_limits_and_full_input(
    real_model, artifact, monkeypatch, record_testsuite_property
):
    def no_network(*args, **kwargs):
        raise AssertionError("local model attempted network access")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    content = "中文资料覆盖测试😀\r\n" * 120
    _, snapshot, bundle = artifact(content, max_chars=1600)
    raw_tokens = real_model.token_count(bundle.chunks[0].text)
    assert raw_tokens > 128  # The old silent-truncation input is genuinely exercised.
    results = embed_bundle(snapshot, bundle, real_model)
    assert "".join(w.text for r in results for w in r.windows) == content
    for result in results:
        assert np.isfinite(result.vector).all()
        for window in result.windows:
            assert window.token_count <= 128
            assert restore_quote(snapshot, window.locator, window.text) == window.text
    with pytest.raises(SourceError, match="embedding_query_too_long"):
        embed_query("中文资料覆盖测试" * 50, real_model)
    assert len(embed_query("如何恢复数据库事务", real_model)) == 384
    # Physical model capacity differs from the sentence-embedding adapter budget.
    import onnxruntime as ort

    inputs = {
        name: np.ones((1, 512), dtype=np.int64)
        for name in ("input_ids", "attention_mask", "token_type_ids")
    }
    assert real_model.session.run(None, inputs)[0].shape == (1, 512, 384)
    with pytest.raises(ort.capi.onnxruntime_pybind11_state.Fail):
        real_model.session.run(None, {name: np.ones((1, 513), dtype=np.int64) for name in inputs})
    record_testsuite_property("embedding_model_config_id", model_config_id(real_model.config))
    record_testsuite_property("embedding_raw_tokens_first_chunk", raw_tokens)
    record_testsuite_property("embedding_windows", sum(len(r.windows) for r in results))
    record_testsuite_property(
        "embedding_limits", "real ONNX: 512 accepts / 513 rejects; adapter: 128 incl special"
    )
