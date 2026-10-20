"""Deterministic lossless Markdown windows and independently checked locators.

Lines end at LF (including the LF of CRLF). A standalone CR remains content.
No AST, link following, rendering, instruction evaluation or normalization occurs.
"""

from __future__ import annotations

from array import array
from bisect import bisect_right
from pathlib import Path
from typing import Literal

from pydantic import Field

from cr_core.sources.snapshot import (
    Contract,
    Snapshot,
    SourceError,
    SourceIdentity,
    load_snapshot,
    sha256,
)

PARSER_VERSION = "lossless-utf8-v1"
CHUNKER_VERSION = "line-window-v1"


class MarkdownConfig(Contract):
    parser_version: Literal["lossless-utf8-v1"] = PARSER_VERSION
    chunker_version: Literal["line-window-v1"] = CHUNKER_VERSION
    max_chars: int = Field(default=1600, ge=2, le=16_000)


class MarkdownLocator(Contract):
    source: SourceIdentity
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    chunk_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parser_version: Literal["lossless-utf8-v1"] = PARSER_VERSION
    chunker_version: Literal["line-window-v1"] = CHUNKER_VERSION
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    byte_start: int = Field(ge=0)
    byte_end: int = Field(ge=0)


class MarkdownChunk(Contract):
    ordinal: int = Field(ge=0)
    text: str
    locator: MarkdownLocator


class ChunkBundle(Contract):
    schema_version: Literal["markdown-chunks-v1"] = "markdown-chunks-v1"
    source: SourceIdentity
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    config: MarkdownConfig
    chunks: tuple[MarkdownChunk, ...]


def load_bundle(run: Path) -> tuple[Snapshot, ChunkBundle]:
    """Read bounded artifacts and verify independently of verification.json."""
    snapshot = load_snapshot(run)
    with (run / "chunks.json").open("rb") as stream:
        document = stream.read(67_108_865)
    if len(document) > 67_108_864:
        raise SourceError("chunk_artifact_too_large")
    bundle = ChunkBundle.model_validate_json(document)
    verify_bundle(snapshot, bundle)
    return snapshot, bundle


class _SnapshotIndex:
    """Validate once per operation and index in linear time with compact integer arrays."""

    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot
        self.text = snapshot.verify()
        self.byte_offsets = array("Q", [0])
        self.line_starts = array("Q", [0])
        for position, character in enumerate(self.text):
            self.byte_offsets.append(self.byte_offsets[-1] + len(character.encode("utf-8")))
            if character == "\n":
                self.line_starts.append(position + 1)

    def lines(self, start: int, end: int) -> tuple[int, int]:
        return bisect_right(self.line_starts, start), bisect_right(self.line_starts, end - 1)

    def restore(self, locator: MarkdownLocator, quoted_text: str) -> str:
        meta = self.snapshot.metadata
        if locator.source != meta.source:
            raise SourceError("locator_identity_mismatch")
        if locator.snapshot_sha256 != meta.content_sha256:
            raise SourceError("locator_snapshot_hash_mismatch")
        if locator.parser_version != PARSER_VERSION or locator.chunker_version != CHUNKER_VERSION:
            raise SourceError("locator_config_mismatch")
        start, end = locator.char_start, locator.char_end
        if not (0 <= start < end <= len(self.text)):
            raise SourceError("locator_char_range")
        if not (0 <= locator.byte_start < locator.byte_end <= len(self.snapshot.raw)):
            raise SourceError("locator_byte_range")
        if (locator.byte_start, locator.byte_end) != (
            self.byte_offsets[start],
            self.byte_offsets[end],
        ):
            raise SourceError("locator_byte_mismatch")
        if (locator.line_start, locator.line_end) != self.lines(start, end):
            raise SourceError("locator_line_mismatch")
        restored = self.text[start:end]
        raw = self.snapshot.raw[locator.byte_start : locator.byte_end]
        if raw != restored.encode("utf-8") or sha256(raw) != locator.chunk_sha256:
            raise SourceError("locator_chunk_hash_mismatch")
        if restored != quoted_text:
            raise SourceError("locator_quote_mismatch")
        return restored


def chunk_markdown(snapshot: Snapshot, config: MarkdownConfig | None = None) -> ChunkBundle:
    config = config or MarkdownConfig()
    index = _SnapshotIndex(snapshot)
    text = index.text
    chunks = []
    start = 0
    while start < len(text):
        if len(chunks) >= 20_000:
            raise SourceError("too_many_chunks")
        end = min(start + config.max_chars, len(text))
        # Prefer a complete line within the window, except for the final window.
        if end < len(text):
            newline = text.rfind("\n", start, end)
            if newline >= start:
                end = newline + 1
            elif text[end - 1 : end + 1] == "\r\n":
                end -= 1
        piece = text[start:end]
        line_start, line_end = index.lines(start, end)
        locator = MarkdownLocator(
            source=snapshot.metadata.source,
            snapshot_sha256=snapshot.metadata.content_sha256,
            chunk_sha256=sha256(piece.encode("utf-8")),
            line_start=line_start,
            line_end=line_end,
            char_start=start,
            char_end=end,
            byte_start=index.byte_offsets[start],
            byte_end=index.byte_offsets[end],
        )
        chunks.append(MarkdownChunk(ordinal=len(chunks), text=piece, locator=locator))
        start = end
    return ChunkBundle(
        source=snapshot.metadata.source,
        snapshot_sha256=snapshot.metadata.content_sha256,
        config=config,
        chunks=tuple(chunks),
    )


def restore_quote(snapshot: Snapshot, locator: MarkdownLocator, quoted_text: str) -> str:
    """Restore one quote from its immutable snapshot; no search or active-version fallback."""
    return _SnapshotIndex(snapshot).restore(locator, quoted_text)


def verify_saved_locator(run: Path, locator: MarkdownLocator, quoted_text: str) -> str:
    return restore_quote(load_snapshot(run), locator, quoted_text)


def verify_bundle(snapshot: Snapshot, bundle: ChunkBundle) -> int:
    index = _SnapshotIndex(snapshot)
    if bundle.source != snapshot.metadata.source:
        raise SourceError("bundle_identity_mismatch")
    if bundle.snapshot_sha256 != snapshot.metadata.content_sha256:
        raise SourceError("bundle_snapshot_hash_mismatch")
    char_end = byte_end = 0
    for ordinal, chunk in enumerate(bundle.chunks):
        if chunk.ordinal != ordinal:
            raise SourceError("bundle_ordinal_mismatch")
        if (chunk.locator.char_start, chunk.locator.byte_start) != (char_end, byte_end):
            raise SourceError("bundle_coverage_mismatch")
        index.restore(chunk.locator, chunk.text)
        char_end, byte_end = chunk.locator.char_end, chunk.locator.byte_end
    if char_end != len(index.text) or byte_end != len(snapshot.raw):
        raise SourceError("bundle_coverage_mismatch")
    # Recompute boundaries as well: edited max_chars/config or valid but different
    # partitioning must not silently claim this deterministic chunker configuration.
    if chunk_markdown(snapshot, bundle.config) != bundle:
        raise SourceError("bundle_chunking_mismatch")
    return len(bundle.chunks)
