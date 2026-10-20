"""Versioned lexical contract; original source text is never normalized or replaced."""

import io
import re
import threading
from functools import lru_cache
from pathlib import Path

import jieba

from cr_core.sources.snapshot import SourceError, sha256

KEYWORD_VERSION = "markdown-keyword-v1"
DICTIONARY_SHA256 = "7197c3211ddd98962b036cdf40324d1ea2bfaa12bd028e68faa70111a88e12a8"
RETRIEVAL_CONFIG = {
    "version": KEYWORD_VERSION,
    "tokenizer": "jieba-0.42.1-hmm-false-identifiers-v1",
    "dictionary_sha256": DICTIONARY_SHA256,
    "ts_config": "simple",
    "query": "or-v1",
    "rank": "ts_rank_cd-normalization-0",
}
_LOCK = threading.Lock()
_SPANS = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*|[\u3400-\u9fff]+|[0-9]+")
_PARTS = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|[0-9]+")


@lru_cache(maxsize=1)
def _tokenizer() -> jieba.Tokenizer:
    raw = Path(jieba.__file__).with_name("dict.txt").read_bytes()
    if jieba.__version__ != "0.42.1" or sha256(raw) != DICTIONARY_SHA256:
        raise SourceError("tokenizer_configuration_mismatch")
    tokenizer = jieba.Tokenizer()
    # Load the pinned dictionary directly, bypassing mutable shared temp caches.
    tokenizer.FREQ, tokenizer.total = tokenizer.gen_pfdict(io.BytesIO(raw))
    tokenizer.initialized = True
    return tokenizer


def tokenize(text: str) -> tuple[str, ...]:
    """Sorted unique terms: CJK dictionary words; full ASCII identifiers + subwords.

    Dots/underscores and case folding affect only the index. HMM, user dictionaries,
    stemming, stopword removal and content instruction execution are not enabled.
    """
    with _LOCK:
        tokenizer = _tokenizer()
    words = []
    for span in _SPANS.findall(text):
        if "\u3400" <= span[0] <= "\u9fff":
            words.extend(tokenizer.cut(span, HMM=False))
        else:
            words.append(span.lower())
            words.extend(
                w.lower() for w in _PARTS.findall(span.replace("_", " ").replace(".", " "))
            )
    return tuple(sorted(set(w for w in words if w.strip())))


def index_text(text: str) -> str:
    return " ".join(tokenize(text))


def query_expression(query: str) -> str:
    if not isinstance(query, str) or not 1 <= len(query) <= 512 or "\x00" in query:
        raise SourceError("invalid_keyword_query")
    terms = tokenize(query)
    if len(terms) > 64 or any(len(t.encode("utf-8")) > 256 for t in terms):
        raise SourceError("keyword_query_too_large")
    # Terms contain only the explicit span alphabet, never tsquery operators/quotes.
    # SQL still binds the resulting expression as data, not statement text.
    return " | ".join("'" + term + "'" for term in terms)
