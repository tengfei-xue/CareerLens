"""Local operator entry point; identities come only from explicit process config.

This is not an authentication API. The operator must be trusted with application
credentials, and must use administrator-provisioned actors/workspaces. No bootstrap,
bucket/policy changes, membership creation or migration occurs here.
"""

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from cr_core.config import get_settings
from cr_core.database import create_db_engine, database_health
from cr_core.sources.embedding import LocalEmbedding
from cr_core.sources.publication import PublicationError, SnapshotObjects, publish_bundle
from cr_core.sources.snapshot import SourceError
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="受控本地 Markdown 来源发布（不初始化身份/权限）")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument(
        "--embedding-model-dir", type=Path, help="显式本地模型目录；启用新混合索引版本"
    )
    args = parser.parse_args(argv)
    engine = client = None
    try:
        identity = WorkspaceContext(
            UUID(os.environ["CR_IMPORT_WORKSPACE_ID"]),
            UUID(os.environ["CR_IMPORT_ACTOR_ID"]),
        )
        settings = get_settings()
        engine = create_db_engine(settings)
        database_health(engine)
        client = storage_client(settings)
        result = publish_bundle(
            args.run_dir,
            engine,
            identity,
            SnapshotObjects(client, settings.s3_bucket),
            embedding=LocalEmbedding(args.embedding_model_dir)
            if args.embedding_model_dir
            else None,
        )
        print(json.dumps({"success": True, **asdict(result)}, default=str))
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
            else ("permission_denied" if isinstance(exc, PermissionError) else "import_failed")
        )
        result = {"success": False, "error": code}
        if isinstance(exc, PublicationError) and exc.retained_prefix:
            result["retained_object_prefix"] = exc.retained_prefix
        # Never echo DB/S3 errors (they can include connection details and parameters).
        print(json.dumps(result), file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
