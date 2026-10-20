"""Offline, hash-pinned CPU embedding with lossless bounded input windows."""

import json
import math
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Protocol

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from cr_core.sources.markdown import ChunkBundle, MarkdownChunk, MarkdownLocator, verify_bundle
from cr_core.sources.snapshot import Snapshot, SourceError, sha256

DIMENSION = 384
MAX_TOKENS = 128


def model_config() -> dict:
    # This packaged lock is independent of the historical spike installation.
    return json.loads(Path(__file__).with_name("embedding.lock.json").read_text(encoding="utf-8"))


def model_config_id(config: dict) -> str:
    return "embedding-v1:" + sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    )


def validate_vector(value) -> tuple[float, ...]:
    try:
        vector = np.asarray(value, dtype=np.float32)
        if vector.shape != (DIMENSION,) or not np.isfinite(vector).all():
            raise ValueError
        norm = float(np.linalg.norm(vector.astype(np.float64)))
        if not math.isfinite(norm) or norm < 1e-12:
            raise ValueError
        return tuple(float(x) for x in vector / norm)
    except (TypeError, ValueError, OverflowError):
        raise SourceError("invalid_embedding_vector") from None


class EmbeddingBackend(Protocol):
    @property
    def config(self) -> dict: ...
    def token_count(self, text: str) -> int: ...
    def embed(self, text: str) -> tuple[float, ...]: ...


class LocalEmbedding:
    """Loads ONLY explicit local files. There is no downloader or hub client."""

    @property
    def config(self) -> dict:
        return model_config()

    def __init__(self, model_dir: Path):
        config = self.config
        try:
            for name, digest in config["files_sha256"].items():
                with (model_dir / name).open("rb") as stream:
                    import hashlib

                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise SourceError("embedding_file_hash_mismatch")
        except OSError:
            raise SourceError("embedding_model_missing") from None
        if any(
            version(name) != config["runtime"][name]
            for name in ("onnxruntime", "tokenizers", "numpy")
        ):
            raise SourceError("embedding_runtime_mismatch")
        try:
            self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
            self.tokenizer.no_truncation()
            self.tokenizer.no_padding()
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            self.session = ort.InferenceSession(
                str(model_dir / "model_optimized.onnx"),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception:
            raise SourceError("embedding_model_load_failed") from None

    def token_count(self, text: str) -> int:
        return len(self.tokenizer.encode(text, add_special_tokens=True).ids)

    def embed(self, text: str) -> tuple[float, ...]:
        encoded = self.tokenizer.encode(text, add_special_tokens=True)
        if not text or len(encoded.ids) > MAX_TOKENS:
            raise SourceError("embedding_input_too_long_or_empty")
        inputs = {
            "input_ids": np.asarray([encoded.ids], dtype=np.int64),
            "attention_mask": np.asarray([encoded.attention_mask], dtype=np.int64),
            "token_type_ids": np.asarray([encoded.type_ids], dtype=np.int64),
        }
        try:
            output = self.session.run(["last_hidden_state"], inputs)[0]
            if output.shape != (1, len(encoded.ids), DIMENSION) or not np.isfinite(output).all():
                raise ValueError
            # No padding: every token (including special tokens) participates, as in
            # the S0 model's mean pooling. Aggregate/normalize is explicit below.
            return validate_vector(output[0].mean(axis=0, dtype=np.float64))
        except SourceError:
            raise
        except Exception:
            raise SourceError("embedding_inference_failed") from None


@dataclass(frozen=True)
class EmbeddingWindow:
    text: str
    locator: MarkdownLocator
    token_count: int


@dataclass(frozen=True)
class EmbeddedChunk:
    ordinal: int
    vector: tuple[float, ...]
    windows: tuple[EmbeddingWindow, ...]


def window_chunk(chunk: MarkdownChunk, backend: EmbeddingBackend) -> tuple[EmbeddingWindow, ...]:
    text = chunk.text
    start, windows = 0, []
    while start < len(text):
        end = len(text)
        if backend.token_count(text[start:end]) > MAX_TOKENS:
            # Token counts need not be monotonic. Bisection only selects a candidate;
            # every chosen substring is checked again before inference.
            low, high = start + 1, end
            end = start
            while low <= high:
                middle = (low + high) // 2
                if backend.token_count(text[start:middle]) <= MAX_TOKENS:
                    end, low = middle, middle + 1
                else:
                    high = middle - 1
        if end < len(text) and text[end - 1 : end + 1] == "\r\n":
            end -= 1
        if end <= start:
            raise SourceError("embedding_unsplittable_input")
        piece = text[start:end]
        count = backend.token_count(piece)
        if not 1 <= count <= MAX_TOKENS:
            raise SourceError("embedding_token_limit")
        locator = chunk.locator.model_copy(
            update={
                "char_start": chunk.locator.char_start + start,
                "char_end": chunk.locator.char_start + end,
                "byte_start": chunk.locator.byte_start + len(text[:start].encode()),
                "byte_end": chunk.locator.byte_start + len(text[:end].encode()),
                "line_start": chunk.locator.line_start + text[:start].count("\n"),
                "line_end": chunk.locator.line_start + text[: end - 1].count("\n"),
                "chunk_sha256": sha256(piece.encode()),
            }
        )
        windows.append(EmbeddingWindow(piece, locator, count))
        if len(windows) > 100_000:
            raise SourceError("embedding_too_many_windows")
        start = end
    return tuple(windows)


def embed_bundle(
    snapshot: Snapshot, bundle: ChunkBundle, backend: EmbeddingBackend
) -> tuple[EmbeddedChunk, ...]:
    verify_bundle(snapshot, bundle)
    embedded, total = [], 0
    for chunk in bundle.chunks:
        if not chunk.text or chunk.text.isspace():
            continue  # Same explicit DB whitespace policy; raw bundle remains complete.
        windows = window_chunk(chunk, backend)
        total += len(windows)
        if total > 100_000:
            raise SourceError("embedding_too_many_windows")
        vectors = [validate_vector(backend.embed(window.text)) for window in windows]
        # Every original character contributes exactly once, including CRLF/emoji.
        vector = validate_vector(
            np.average(vectors, axis=0, weights=[len(w.text) for w in windows])
        )
        embedded.append(EmbeddedChunk(chunk.ordinal, vector, windows))
    return tuple(embedded)


def embed_query(query: str, backend: EmbeddingBackend) -> tuple[float, ...]:
    if not isinstance(query, str) or not query.strip() or len(query) > 512 or "\x00" in query:
        raise SourceError("invalid_embedding_query")
    if backend.token_count(query) > MAX_TOKENS:
        raise SourceError("embedding_query_too_long")
    return validate_vector(backend.embed(query))
