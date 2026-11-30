"""Embedding backends with lossless bounded input windows.

The local ONNX backend remains offline and hash-pinned. The SiliconFlow backend
uses an explicit remote API; callers choose one through a single factory.
"""

import json
import math
import os
import time
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from cr_core.sources.markdown import ChunkBundle, MarkdownChunk, MarkdownLocator, verify_bundle
from cr_core.sources.snapshot import Snapshot, SourceError, sha256

DIMENSION = 384
MAX_TOKENS = 128

SILICONFLOW_ENDPOINT = "https://api.siliconflow.cn/v1/embeddings"
SILICONFLOW_MODEL = "Qwen/Qwen3-Embedding-8B"
SILICONFLOW_DIMENSION = 4096
SILICONFLOW_MAX_TOKENS = 2048
SILICONFLOW_BATCH_SIZE = 16
SILICONFLOW_TIMEOUT_SECONDS = 60.0
SILICONFLOW_MAX_ATTEMPTS = 3
SILICONFLOW_RETRY_DELAYS = (1.0, 2.0)


def model_config() -> dict:
    # This packaged lock is independent of the historical spike installation.
    return json.loads(Path(__file__).with_name("embedding.lock.json").read_text(encoding="utf-8"))


def model_config_id(config: dict) -> str:
    return "embedding-v1:" + sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    )


def validate_vector(value, dimension: int = DIMENSION) -> tuple[float, ...]:
    try:
        vector = np.asarray(value, dtype=np.float32)
        if vector.shape != (dimension,) or not np.isfinite(vector).all():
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
    @property
    def dimension(self) -> int: ...
    @property
    def max_tokens(self) -> int: ...
    def token_count(self, text: str) -> int: ...
    def embed(self, text: str) -> tuple[float, ...]: ...


class LocalEmbedding:
    """Loads ONLY explicit local files. There is no downloader or hub client."""

    dimension = DIMENSION
    max_tokens = MAX_TOKENS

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
        if not text or len(encoded.ids) > self.max_tokens:
            raise SourceError("embedding_input_too_long_or_empty")
        inputs = {
            "input_ids": np.asarray([encoded.ids], dtype=np.int64),
            "attention_mask": np.asarray([encoded.attention_mask], dtype=np.int64),
            "token_type_ids": np.asarray([encoded.type_ids], dtype=np.int64),
        }
        try:
            output = self.session.run(["last_hidden_state"], inputs)[0]
            if (
                output.shape != (1, len(encoded.ids), self.dimension)
                or not np.isfinite(output).all()
            ):
                raise ValueError
            # No padding: every token (including special tokens) participates, as in
            # the S0 model's mean pooling. Aggregate/normalize is explicit below.
            return validate_vector(output[0].mean(axis=0, dtype=np.float64), self.dimension)
        except SourceError:
            raise
        except Exception:
            raise SourceError("embedding_inference_failed") from None


def siliconflow_config() -> dict:
    return {
        "name": SILICONFLOW_MODEL,
        "provider": "siliconflow",
        "endpoint": SILICONFLOW_ENDPOINT,
        "dimension": SILICONFLOW_DIMENSION,
        "max_tokens": SILICONFLOW_MAX_TOKENS,
        "batch_size": SILICONFLOW_BATCH_SIZE,
        "input_max_chars": 32_000,
        "adapter_version": "siliconflow-openai-embeddings-v1",
        "normalization": "provider-l2",
        "truncation": "reject",
        "windows": "contiguous-codepoint-bisection-v1",
        "max_windows": 100_000,
        "pooling": "char-weighted-window-l2-v1",
        "prefix": "none",
    }


class SiliconFlowEmbedding:
    """Bounded OpenAI-compatible embedding client; the key stays in memory only."""

    dimension = SILICONFLOW_DIMENSION
    max_tokens = SILICONFLOW_MAX_TOKENS

    def __init__(
        self,
        api_key: str | None = None,
        *,
        endpoint: str = SILICONFLOW_ENDPOINT,
        timeout: float = SILICONFLOW_TIMEOUT_SECONDS,
        max_attempts: int = SILICONFLOW_MAX_ATTEMPTS,
        retry_delays: tuple[float, ...] = SILICONFLOW_RETRY_DELAYS,
        sleep=time.sleep,
    ):
        key = os.environ.get("SILICONFLOW_API_KEY") if api_key is None else api_key
        if not key or not key.isascii() or not key.isprintable() or len(key) > 4096:
            raise SourceError("embedding_credentials_missing")
        if not endpoint.startswith("https://") or "\n" in endpoint or "\r" in endpoint:
            raise SourceError("embedding_endpoint_invalid")
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise SourceError("embedding_retry_config_invalid")
        if not retry_delays or len(retry_delays) < max_attempts - 1:
            raise SourceError("embedding_retry_config_invalid")
        self._api_key = key
        self._endpoint = endpoint
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._retry_delays = retry_delays
        self._sleep = sleep
        self._tls = None

    @property
    def config(self) -> dict:
        return {**siliconflow_config(), "endpoint": self._endpoint}

    def token_count(self, text: str) -> int:
        """Conservative upper estimate; remote APIs do not return token counts."""
        if not isinstance(text, str):
            return SILICONFLOW_MAX_TOKENS + 1
        wide = sum(
            1
            for char in text
            if ord(char) >= 0x2E80 or "\uff00" <= char <= "\uffef" or char.isspace()
        )
        return math.ceil(wide + (len(text) - wide) * 0.25)

    def _post(self, inputs: list[str]) -> list[list[float]]:
        if not 1 <= len(inputs) <= SILICONFLOW_BATCH_SIZE:
            raise SourceError("embedding_batch_invalid")
        payload = {
            "model": SILICONFLOW_MODEL,
            "input": inputs,
            "encoding_format": "float",
        }
        headers = {
            "Authorization": "Bearer " + self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        last_error = None
        for attempt in range(self._max_attempts):
            try:
                response = httpx.post(
                    self._endpoint,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                    follow_redirects=False,
                    trust_env=False,
                )
            except (httpx.TimeoutException, httpx.HTTPError, OSError):
                last_error = SourceError("embedding_api_unavailable")
            else:
                status = response.status_code
                if status == 200:
                    try:
                        document = response.json()
                    except ValueError:
                        raise SourceError("embedding_api_invalid_response") from None
                    return self._parse(document, len(inputs))
                if status == 429:
                    last_error = SourceError("embedding_rate_limited")
                elif 400 <= status < 500:
                    raise SourceError("embedding_api_rejected") from None
                else:
                    last_error = SourceError("embedding_api_unavailable")
            if attempt + 1 < self._max_attempts:
                self._sleep(self._retry_delays[attempt])
        raise last_error or SourceError("embedding_api_unavailable") from None

    def _parse(self, document, expected: int) -> list[list[float]]:
        try:
            data = document["data"]
            if (
                not isinstance(document, dict)
                or not isinstance(data, list)
                or len(data) != expected
                or any(
                    not isinstance(item, dict) or item.get("index") != index
                    for index, item in enumerate(data)
                )
            ):
                raise ValueError
            vectors = []
            for item in data:
                embedding = item.get("embedding")
                if (
                    not isinstance(embedding, list)
                    or len(embedding) != self.dimension
                    or any(type(value) not in {int, float} for value in embedding)
                ):
                    raise ValueError
                vectors.append(list(validate_vector(embedding, self.dimension)))
            return vectors
        except (KeyError, TypeError, ValueError, OverflowError, SourceError):
            raise SourceError("embedding_api_invalid_response") from None

    def embed(self, text: str) -> tuple[float, ...]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[tuple[float, ...]]:
        if not isinstance(texts, list) or not texts:
            raise SourceError("embedding_input_too_long_or_empty")
        for text in texts:
            if not isinstance(text, str) or not text or "\x00" in text:
                raise SourceError("embedding_input_too_long_or_empty")
            if self.token_count(text) > self.max_tokens:
                raise SourceError("embedding_input_too_long_or_empty")
        vectors = []
        for start in range(0, len(texts), SILICONFLOW_BATCH_SIZE):
            batch = texts[start : start + SILICONFLOW_BATCH_SIZE]
            vectors.extend(self._post(batch))
        return [tuple(vector) for vector in vectors]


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
    max_tokens = getattr(backend, "max_tokens", MAX_TOKENS)
    start, windows = 0, []
    while start < len(text):
        end = len(text)
        if backend.token_count(text[start:end]) > max_tokens:
            # Token counts need not be monotonic. Bisection only selects a candidate;
            # every chosen substring is checked again before inference.
            low, high = start + 1, end
            end = start
            while low <= high:
                middle = (low + high) // 2
                if backend.token_count(text[start:middle]) <= max_tokens:
                    end, low = middle, middle + 1
                else:
                    high = middle - 1
        if end < len(text) and text[end - 1 : end + 1] == "\r\n":
            end -= 1
        if end <= start:
            raise SourceError("embedding_unsplittable_input")
        piece = text[start:end]
        count = backend.token_count(piece)
        if not 1 <= count <= max_tokens:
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
    dimension = getattr(backend, "dimension", DIMENSION)
    embedded, total = [], 0
    for chunk in bundle.chunks:
        if not chunk.text or chunk.text.isspace():
            continue  # Same explicit DB whitespace policy; raw bundle remains complete.
        windows = window_chunk(chunk, backend)
        total += len(windows)
        if total > 100_000:
            raise SourceError("embedding_too_many_windows")
        texts = [window.text for window in windows]
        embed_many = getattr(backend, "embed_many", None)
        raw_vectors = (
            embed_many(texts) if embed_many is not None else [backend.embed(text) for text in texts]
        )
        vectors = [validate_vector(vector, dimension) for vector in raw_vectors]
        # Every original character contributes exactly once, including CRLF/emoji.
        vector = validate_vector(
            np.average(vectors, axis=0, weights=[len(w.text) for w in windows]),
            dimension,
        )
        embedded.append(EmbeddedChunk(chunk.ordinal, vector, windows))
    return tuple(embedded)


def embed_query(query: str, backend: EmbeddingBackend) -> tuple[float, ...]:
    if not isinstance(query, str) or not query.strip() or len(query) > 512 or "\x00" in query:
        raise SourceError("invalid_embedding_query")
    if backend.token_count(query) > getattr(backend, "max_tokens", MAX_TOKENS):
        raise SourceError("embedding_query_too_long")
    return validate_vector(backend.embed(query), getattr(backend, "dimension", DIMENSION))


def create_embedding_backend(
    provider: str | None = None, model_dir: Path | None = None
) -> EmbeddingBackend:
    """Single provider selection used by research and both operator CLIs."""
    selected = (provider or os.environ.get("CR_EMBEDDING_PROVIDER") or "auto").strip().lower()
    if selected not in {"auto", "siliconflow", "local"}:
        raise SourceError("embedding_provider_invalid")
    if selected in {"auto", "siliconflow"} and os.environ.get("SILICONFLOW_API_KEY"):
        return SiliconFlowEmbedding()
    if selected == "siliconflow":
        raise SourceError("embedding_credentials_missing")
    local_dir = model_dir or (
        Path(os.environ["CR_RESEARCH_MODEL_DIR"])
        if os.environ.get("CR_RESEARCH_MODEL_DIR")
        else None
    )
    if selected in {"auto", "local"} and local_dir is not None:
        return LocalEmbedding(local_dir)
    if selected == "local":
        raise SourceError("embedding_model_missing")
    raise SourceError("model_unavailable")
