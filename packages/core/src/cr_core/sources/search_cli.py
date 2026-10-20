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
from cr_core.database import create_db_engine
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.response import serialize_response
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
        if args.command == "query":
            hits = search_keywords(engine, identity, args.query, top_k=args.top_k)
            result = {"hits": [hit.model_dump(mode="json") for hit in hits]}
        else:
            with args.reference.open("rb") as stream:
                document = stream.read(MAX_RESULT_BYTES + 1)
            if len(document) > MAX_RESULT_BYTES:
                raise SourceError("evidence_reference_too_large")
            fields = json.loads(document)
            if isinstance(fields, dict):
                fields.pop("keyword_score", None)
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
        sys.stdout.write(serialize_response({"success": True, **result}))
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
        sys.stderr.write(serialize_response({"success": False, "error": code}))
        return 1
    finally:
        if client is not None:
            client.close()
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
