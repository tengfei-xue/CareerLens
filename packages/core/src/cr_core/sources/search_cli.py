"""Controlled local lexical/evidence entry point; no identity bootstrap or Web API."""

import argparse
import json
import os
import sys
from pathlib import Path
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from cr_core.config import get_settings
from cr_core.database import create_db_engine, database_health
from cr_core.sources.embedding import create_embedding_backend
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.response import write_response
from cr_core.sources.retrieval import (
    MAX_RESULT_BYTES,
    EvidenceReference,
    read_evidence,
    search_keywords,
)
from cr_core.sources.snapshot import SourceError
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="受控空间关键词检索与证据核验")
    commands = parser.add_subparsers(dest="command", required=True)
    query = commands.add_parser("query")
    query.add_argument("query")
    query.add_argument("--top-k", type=int, default=10)
    hybrid = commands.add_parser("hybrid")
    hybrid.add_argument("query")
    hybrid.add_argument("--top-k", type=int, default=10)
    hybrid.add_argument(
        "--model-dir", type=Path, help="本地模型目录；默认按 CR_EMBEDDING_PROVIDER 选择"
    )
    evidence = commands.add_parser("evidence")
    evidence.add_argument("reference", type=Path)
    args = parser.parse_args(argv)
    engine = client = None
    try:
        identity = WorkspaceContext(
            UUID(os.environ["CR_IMPORT_WORKSPACE_ID"]), UUID(os.environ["CR_IMPORT_ACTOR_ID"])
        )
        settings = get_settings()
        engine = create_db_engine(settings)
        database_health(engine)
        if args.command in {"query", "hybrid"}:
            hits = (
                search_keywords(engine, identity, args.query, top_k=args.top_k)
                if args.command == "query"
                else search_hybrid(
                    engine,
                    identity,
                    args.query,
                    create_embedding_backend(model_dir=args.model_dir),
                    top_k=args.top_k,
                )
            )
            result = {"hits": [hit.model_dump(mode="json") for hit in hits]}
        else:
            with args.reference.open("rb") as stream:
                document = stream.read(MAX_RESULT_BYTES + 1)
            if len(document) > MAX_RESULT_BYTES:
                raise SourceError("evidence_reference_too_large")
            fields = json.loads(document)
            if isinstance(fields, dict):
                for field in (
                    "keyword_score",
                    "cosine_distance",
                    "keyword_rank",
                    "vector_rank",
                    "rrf_score",
                ):
                    fields.pop(field, None)
            reference = EvidenceReference.model_validate_json(json.dumps(fields))
            client = storage_client(settings)
            quote = read_evidence(
                engine, identity, SnapshotObjects(client, settings.s3_bucket), reference
            )
            result = {
                "verified": True,
                "reference": reference.model_dump(mode="json"),
                "restored_text": quote,
            }
        write_response({"success": True, **result}, sys.stdout.buffer)
        return 0
    except (
        SourceError,
        SQLAlchemyError,
        BotoCoreError,
        ClientError,
        PermissionError,
        RuntimeError,
        OSError,
        ValueError,
        KeyError,
    ) as exc:
        code = (
            exc.code
            if isinstance(exc, SourceError)
            else ("permission_denied" if isinstance(exc, PermissionError) else "retrieval_failed")
        )
        write_response({"success": False, "error": code}, sys.stderr.buffer)
        return 1
    finally:
        if client is not None:
            client.close()
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
