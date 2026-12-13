"""Lossless local snapshots and contracts for the first public Markdown connector."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class SourceError(Exception):
    """Stable, safe-to-log error code; never includes response bodies or credentials."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class AcquisitionConfig(Contract):
    # v1 stays readable; LangGraph acquisition uses v2 and FastAPI documentation uses v3.
    version: Literal[
        "github-raw-markdown-v1",
        "github-raw-markdown-v2",
        "github-raw-markdown-v3",
        "github-contents-readme-v1",
        "github-contents-file-v1",
    ] = "github-raw-markdown-v2"
    connect_timeout: float = Field(default=5.0, gt=0, le=30)
    read_timeout: float = Field(default=5.0, gt=0, le=30)
    body_timeout: float = Field(default=30.0, gt=0, le=120)
    max_bytes: int = Field(default=2_097_152, gt=0, le=8_388_608)
    max_attempts: int = Field(default=2, ge=1, le=3)
    encoding: Literal["utf-8"] = "utf-8"
    redirects: Literal["deny"] = "deny"


class SourceIdentity(Contract):
    repository_uri: str
    path: str
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")


class SnapshotMetadata(Contract):
    schema_version: Literal["markdown-snapshot-v1"] = "markdown-snapshot-v1"
    source: SourceIdentity
    request_url: str
    final_url: str
    fetched_at: AwareDatetime
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    byte_count: int = Field(ge=0)
    acquisition: AcquisitionConfig


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def decode_utf8(raw: bytes) -> str:
    try:
        # Deliberately preserve BOM, CRLF, combining characters and all whitespace.
        return raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise SourceError("invalid_utf8") from None


class Snapshot(Contract):
    metadata: SnapshotMetadata
    raw: bytes

    def verify(self) -> str:
        # Late import keeps policy as the single authority for identities on reload too.
        from cr_core.sources.acquire import acquisition_version, parse_github_raw_url

        meta = self.metadata
        if (
            acquisition_version(meta.source) == "github-raw-markdown-v3"
            and meta.acquisition.version != "github-raw-markdown-v3"
        ):
            raise SourceError("unsupported_acquisition_config")
        expected_url = meta.request_url
        if meta.acquisition.version in {
            "github-contents-readme-v1",
            "github-contents-file-v1",
        }:
            if (
                meta.acquisition.version == "github-contents-readme-v1"
                and meta.source.path != "README.md"
            ):
                raise SourceError("snapshot_identity_mismatch")
            repository = meta.source.repository_uri.removeprefix("https://github.com/")
            expected_url = (
                "https://api.github.com/repos/"
                + repository
                + "/contents/"
                + meta.source.path
                + "?ref="
                + meta.source.commit_sha
            )
        if parse_github_raw_url(meta.request_url) != meta.source or meta.final_url != expected_url:
            raise SourceError("snapshot_identity_mismatch")
        if len(self.raw) != meta.byte_count or len(self.raw) > meta.acquisition.max_bytes:
            raise SourceError("snapshot_size_mismatch")
        if sha256(self.raw) != meta.content_sha256:
            raise SourceError("snapshot_hash_mismatch")
        return decode_utf8(self.raw)


def save_snapshot(snapshot: Snapshot, root: Path) -> Path:
    """Create a fresh run directory; never derive filesystem paths from source content."""
    snapshot.verify()
    root.mkdir(parents=True, exist_ok=True)
    run = root / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex)
    run.mkdir(exist_ok=False)
    with (run / "snapshot.bin").open("xb") as stream:
        stream.write(snapshot.raw)
    with (run / "snapshot.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(snapshot.metadata.model_dump_json(indent=2))
    # An incomplete run (e.g. disk full) is retained for diagnosis and fails on reload.
    return run


def load_snapshot(run: Path) -> Snapshot:
    try:
        # Bound local reads too; metadata cannot request an unlimited snapshot allocation.
        with (run / "snapshot.json").open("rb") as stream:
            document = stream.read(65_537)
        if len(document) > 65_536:
            raise SourceError("invalid_snapshot_metadata")
        metadata = SnapshotMetadata.model_validate_json(document)
        with (run / "snapshot.bin").open("rb") as stream:
            raw = stream.read(metadata.acquisition.max_bytes + 1)
        snapshot = Snapshot(metadata=metadata, raw=raw)
        snapshot.verify()
        return snapshot
    except (OSError, ValueError, json.JSONDecodeError):
        raise SourceError("invalid_snapshot_artifact") from None
