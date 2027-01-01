"""Embedding backends with lossless bounded input windows.

The local ONNX backend remains offline and hash-pinned. The remote backend is one
OpenAI-compatible client whose base URL, model, dimension and credential come from
configuration; callers choose a backend through a single factory. Named presets
exist for providers that need extra wire parameters, and any OpenAI-compatible
service can be reached through the ``openai`` provider.
"""

import json
import math
import os
import time
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Protocol
from urllib import request as proxy_settings
from urllib.parse import urlsplit

import httpx
import numpy as np

from cr_core.config import EmbeddingSettings
from cr_core.sources.markdown import ChunkBundle, MarkdownChunk, MarkdownLocator, verify_bundle
from cr_core.sources.snapshot import Snapshot, SourceError, sha256

DIMENSION = 384
MAX_TOKENS = 128
# pgvector's hard limit for the `vector` type; the schema itself is dimension-agnostic.
MAX_DIMENSION = 16_000
REMOTE_TIMEOUT_SECONDS = 60.0
DEFAULT_PROVIDER = "jina"
LOCAL_PROVIDER = "local"


@dataclass(frozen=True)
class RemoteEmbeddingPreset:
    """Provider defaults. Only `passage_params`/`query_params` change model identity."""

    endpoint: str
    model: str
    dimension: int
    max_tokens: int
    batch_size: int
    adapter_version: str
    wire_params: dict = field(default_factory=dict)
    passage_params: dict = field(default_factory=dict)
    query_params: dict = field(default_factory=dict)
    send_dimensions: bool = False
    max_attempts: int = 3
    retry_delays: tuple[float, ...] = (1.0, 2.0)


REMOTE_PRESETS: dict[str, RemoteEmbeddingPreset] = {
    "jina": RemoteEmbeddingPreset(
        endpoint="https://api.jina.ai/v1/embeddings",
        model="jina-embeddings-v5-text-small",
        dimension=1024,
        max_tokens=8192,
        batch_size=8,
        adapter_version="jina-embeddings-v1",
        wire_params={"embedding_type": "float"},
        passage_params={"task": "retrieval.passage", "normalized": True, "truncate": False},
        query_params={"task": "retrieval.query", "normalized": True, "truncate": False},
        send_dimensions=True,
        max_attempts=4,
        retry_delays=(2.0, 10.0, 30.0),
    ),
    "openai": RemoteEmbeddingPreset(
        endpoint="https://api.openai.com/v1/embeddings",
        model="text-embedding-3-small",
        dimension=1536,
        max_tokens=8192,
        batch_size=32,
        adapter_version="openai-compatible-v1",
        max_attempts=3,
        retry_delays=(1.0, 2.0),
    ),
}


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


def validate_dimension(value) -> int:
    if type(value) is not int or not 1 <= value <= MAX_DIMENSION:
        raise SourceError("embedding_dimension_invalid")
    return value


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
            import onnxruntime as ort
            from tokenizers import Tokenizer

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


def _windows_proxy_fallback(endpoint: str) -> str | None:
    # On Windows urllib treats every *_PROXY setting (even EMBEDDING_PROXY)
    # as a proxy scheme. That suppresses the entire system proxy registry.
    registry = getattr(proxy_settings, "getproxies_registry", None)
    if registry is None:
        return None
    env = proxy_settings.getproxies_environment()
    if not env.keys() & {"embedding", "live_embedding"} or env.keys() & {"https", "http", "all"}:
        return None
    host = urlsplit(endpoint).hostname
    if (
        not host
        or proxy_settings.proxy_bypass_environment(host, env)
        or proxy_settings.proxy_bypass_registry(host)
    ):
        return None
    return registry().get("https")


class RemoteEmbedding:
    """Bounded OpenAI-compatible embedding client; the key stays in memory only."""

    def __init__(
        self,
        provider: str,
        api_key: str | None = None,
        *,
        model: str | None = None,
        dimension: int | None = None,
        endpoint: str | None = None,
        proxy: str | None = None,
        timeout: float = REMOTE_TIMEOUT_SECONDS,
        max_attempts: int | None = None,
        retry_delays: tuple[float, ...] | None = None,
        sleep=time.sleep,
    ):
        preset = REMOTE_PRESETS.get(provider)
        if preset is None:
            raise SourceError("embedding_provider_invalid")
        key = api_key if api_key is not None else os.environ.get("embedding_api_key")
        if not key or not key.isascii() or not key.isprintable() or len(key) > 4096:
            raise SourceError("embedding_credentials_missing")
        endpoint = endpoint or preset.endpoint
        if not endpoint.startswith("https://") or "\n" in endpoint or "\r" in endpoint:
            raise SourceError("embedding_endpoint_invalid")
        model = model or preset.model
        if not model.isascii() or not model.isprintable() or len(model) > 200:
            raise SourceError("embedding_model_invalid")
        if proxy not in (None, "system"):
            try:
                address = httpx.URL(proxy)
                if address.scheme not in {"http", "https"} or not address.host:
                    raise ValueError
                httpx.Proxy(address)
            except (ValueError, httpx.InvalidURL):
                raise SourceError("embedding_proxy_invalid") from None
        max_attempts = preset.max_attempts if max_attempts is None else max_attempts
        retry_delays = preset.retry_delays if retry_delays is None else retry_delays
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise SourceError("embedding_retry_config_invalid")
        if len(retry_delays) < max_attempts - 1:
            raise SourceError("embedding_retry_config_invalid")
        self.provider = provider
        self.model = model
        # When no explicit dimension is configured, resolve the model's actual
        # output dimension from the first response instead of trusting the
        # preset (which may not match a custom model/endpoint override).
        self._dimension_resolved = dimension is not None
        self.dimension = validate_dimension(preset.dimension if dimension is None else dimension)
        self.max_tokens = preset.max_tokens
        self.batch_size = preset.batch_size
        self._preset = preset
        self._api_key = key
        self._endpoint = endpoint
        self._trust_env = proxy == "system"
        self._proxy = _windows_proxy_fallback(endpoint) if self._trust_env else proxy
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._retry_delays = retry_delays
        self._sleep = sleep

    def _request_params(self, purpose: str) -> dict:
        preset = self._preset
        params = dict(preset.query_params if purpose == "query" else preset.passage_params)
        if preset.send_dimensions:
            params["dimensions"] = self.dimension
        return params

    @property
    def config(self) -> dict:
        config = {
            "name": self.model,
            "provider": self.provider,
            "endpoint": self._endpoint,
            "dimension": self.dimension,
            "max_tokens": self.max_tokens,
            "batch_size": self.batch_size,
            "input_max_chars": 32_000,
            "adapter_version": self._preset.adapter_version,
            "normalization": "provider-l2",
            "truncation": "reject",
            "windows": "contiguous-codepoint-bisection-v1",
            "max_windows": 100_000,
            "pooling": "char-weighted-window-l2-v1",
            "prefix": "none",
        }
        passage, query = self._request_params("passage"), self._request_params("query")
        if passage or query:
            config.update(passage_params=passage, query_params=query)
        return config

    def token_count(self, text: str) -> int:
        """Conservative upper estimate; remote APIs do not return token counts."""
        if not isinstance(text, str):
            return self.max_tokens + 1
        wide = sum(
            1
            for char in text
            if ord(char) >= 0x2E80 or "\uff00" <= char <= "\uffef" or char.isspace()
        )
        return math.ceil(wide + (len(text) - wide) * 0.25)

    def _post(self, inputs: list[str], purpose: str = "passage") -> list[list[float]]:
        if not 1 <= len(inputs) <= self.batch_size:
            raise SourceError("embedding_batch_invalid")
        payload = {
            "model": self.model,
            "input": inputs,
            **self._preset.wire_params,
            **self._request_params(purpose),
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
                    trust_env=self._trust_env,
                    proxy=self._proxy,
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

    @property
    def needs_dimension(self) -> bool:
        return not self._dimension_resolved

    def bind_dimension(self, dimension: int) -> None:
        if self._dimension_resolved and dimension != self.dimension:
            raise SourceError("embedding_configuration_mismatch")
        self.dimension = validate_dimension(dimension)
        self._dimension_resolved = True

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
            # A malformed first batch must not pin a bogus dimension for retries.
            dimension = (
                self.dimension
                if self._dimension_resolved
                else validate_dimension(len(data[0]["embedding"]))
            )
            vectors = []
            for item in data:
                embedding = item.get("embedding")
                if (
                    not isinstance(embedding, list)
                    or len(embedding) != dimension
                    or any(type(value) not in {int, float} for value in embedding)
                ):
                    raise ValueError
                vectors.append(list(validate_vector(embedding, dimension)))
            self.bind_dimension(dimension)
            return vectors
        except (IndexError, KeyError, TypeError, ValueError, OverflowError, SourceError):
            raise SourceError("embedding_api_invalid_response") from None

    def embed(self, text: str) -> tuple[float, ...]:
        return self.embed_many([text])[0]

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self.embed_many([text], purpose="query")[0]

    def embed_many(self, texts: list[str], purpose: str = "passage") -> list[tuple[float, ...]]:
        if not isinstance(texts, list) or not texts:
            raise SourceError("embedding_input_too_long_or_empty")
        for text in texts:
            if not isinstance(text, str) or not text or "\x00" in text:
                raise SourceError("embedding_input_too_long_or_empty")
            if self.token_count(text) > self.max_tokens:
                raise SourceError("embedding_input_too_long_or_empty")
        vectors = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            vectors.extend(self._post(batch, purpose))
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
        dimension = getattr(backend, "dimension", DIMENSION)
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
    # Providers with asymmetric retrieval tasks embed queries differently from passages.
    embed = getattr(backend, "embed_query", None) or backend.embed
    return validate_vector(embed(query), getattr(backend, "dimension", DIMENSION))


def _embedding_endpoint(base_url: str | None) -> str | None:
    if not base_url:
        return None
    try:
        parsed = urlsplit(base_url)
        port = parsed.port
    except ValueError:
        raise SourceError("embedding_endpoint_invalid") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or port == 0
        or any(c.isspace() for c in base_url)
    ):
        raise SourceError("embedding_endpoint_invalid")
    path = parsed.path.rstrip("/")
    if not path or path.endswith("/v1"):
        return base_url.rstrip("/") + "/embeddings"
    return base_url


def remote_embedding_from_env(
    provider: str, settings: EmbeddingSettings | None = None
) -> RemoteEmbedding:
    settings = settings or EmbeddingSettings()
    dimension = settings.embedding_dimension
    if dimension and (not dimension.isascii() or not dimension.isdigit() or len(dimension) > 5):
        raise SourceError("embedding_dimension_invalid")
    return RemoteEmbedding(
        provider,
        api_key=settings.embedding_api_key.get_secret_value() if settings.embedding_api_key else "",
        model=settings.embedding_model,
        dimension=int(dimension) if dimension else None,
        endpoint=_embedding_endpoint(settings.embedding_base_url),
        proxy=settings.embedding_proxy.get_secret_value() if settings.embedding_proxy else None,
    )


def _embedding_target(
    settings: EmbeddingSettings, provider: str | None = None, model_dir: Path | None = None
) -> RemoteEmbedding | Path:
    if model_dir is not None and provider is None:
        return model_dir
    configured = (provider or settings.embedding_provider or "").strip().lower()
    if configured and configured != LOCAL_PROVIDER and configured not in REMOTE_PRESETS:
        raise SourceError("embedding_provider_invalid")
    if configured in REMOTE_PRESETS or (not configured and settings.embedding_api_key):
        return remote_embedding_from_env(configured or DEFAULT_PROVIDER, settings)
    local_dir = model_dir or settings.research_model_dir
    if local_dir is not None:
        return local_dir
    if configured == LOCAL_PROVIDER:
        raise SourceError("embedding_model_missing")
    raise SourceError("model_unavailable")


def embedding_summary(settings: EmbeddingSettings) -> dict:
    """Describe configuration only, without loading ONNX, resolving DNS or making requests."""
    try:
        target = _embedding_target(settings)
    except SourceError as exc:
        missing = {"model_unavailable", "embedding_credentials_missing", "embedding_model_missing"}
        return {"status": "missing" if exc.code in missing else "invalid", "model": None}
    if isinstance(target, Path):
        return {"status": "configured", "model": "local"}
    return {"status": "configured", "model": target.model}


def create_embedding_backend(
    provider: str | None = None, model_dir: Path | None = None
) -> EmbeddingBackend:
    """Explicit arguments override process settings, which override the project .env."""
    target = _embedding_target(EmbeddingSettings(), provider, model_dir)
    return LocalEmbedding(target) if isinstance(target, Path) else target
