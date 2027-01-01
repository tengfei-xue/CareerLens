"""Real infrastructure diagnostics. Never uses Celery eager mode or a model API."""

from __future__ import annotations

import argparse
import json
from uuid import uuid4

from botocore.exceptions import ClientError
from cr_core.config import get_settings
from cr_core.database import create_db_engine, database_health
from cr_core.storage import storage_client
from cr_core.worker_presence import read_worker_presence
from redis import Redis
from sqlalchemy import text


def initialize_storage(settings):
    """Compatibility entry point: validate the existing bucket without creating it."""
    check_storage(settings)


def check_storage(settings):
    client = storage_client(settings)
    client.head_bucket(Bucket=settings.minio_bucket)
    try:
        client.get_bucket_policy(Bucket=settings.minio_bucket)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchBucketPolicy":
            raise
    else:
        raise RuntimeError("Diagnostic bucket unexpectedly has a policy")
    print(json.dumps({"storage_check": "private_bucket_ready"}))


def check_health(settings):
    engine = create_db_engine(settings)
    redis = Redis.from_url(
        settings.redis_url.get_secret_value(), socket_connect_timeout=3, socket_timeout=5
    )
    try:
        result = database_health(engine)
        if not redis.ping():
            raise RuntimeError("Redis PING was not acknowledged")
        storage_client(settings).head_bucket(Bucket=settings.minio_bucket)
        if read_worker_presence(settings.redis_url.get_secret_value()) != "ready":
            raise RuntimeError("No recent task worker heartbeat")
        result.update(redis="ok", storage="ok", worker="ok")
        return result
    finally:
        redis.close()
        engine.dispose()


def verify(settings):
    from celery import states
    from cr_worker.app import app

    if app.conf.task_always_eager:
        raise RuntimeError("Eager execution is not an integration test")
    result = {"health": check_health(settings), "queue": []}
    engine = create_db_engine(settings)
    try:
        for mode, expected, attempts in [
            ("success", "succeeded", 1),
            ("retry_once", "succeeded", 2),
            ("fail", "failed", 1),
        ]:
            check_id = str(uuid4())
            task = app.send_task("cr.infrastructure.check", args=[check_id, mode])
            try:
                outcome = task.get(timeout=40, propagate=False)
                with engine.connect() as conn:
                    row = conn.execute(
                        text("SELECT status, attempts FROM infrastructure_checks WHERE id=:id"),
                        {"id": check_id},
                    ).one()
                assert tuple(row) == (expected, attempts), "Database outcome mismatch"
                assert task.state == (states.FAILURE if mode == "fail" else states.SUCCESS)
                if mode != "fail":
                    assert outcome == {"check_id": check_id, "status": expected}
                result["queue"].append(
                    {
                        "mode": mode,
                        "database_status": row.status,
                        "attempts": row.attempts,
                        "celery_state": task.state,
                    }
                )
            finally:
                task.forget()
        client = storage_client(settings)
        storage_roundtrip(client, settings.minio_bucket)
        result["storage_roundtrip"] = "passed"
    finally:
        engine.dispose()
    return result


def storage_roundtrip(client, bucket: str) -> None:
    obj = {"Bucket": bucket, "Key": f"infrastructure-checks/{uuid4()}.txt"}
    data = b"CR synthetic storage check"
    created = client.put_object(**obj, Body=data, IfNoneMatch="*")
    # Deleting a versioned key without the version only adds a delete marker.
    if created.get("VersionId"):
        obj["VersionId"] = created["VersionId"]
    try:
        response = client.get_object(**obj)
        with response["Body"] as body:
            assert body.read() == data
    finally:
        client.delete_object(**obj)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init-storage", "check-storage", "health", "verify"])
    args = parser.parse_args()
    settings = get_settings()
    if args.action == "init-storage":
        initialize_storage(settings)
    elif args.action == "check-storage":
        check_storage(settings)
    else:
        print(
            json.dumps(
                verify(settings) if args.action == "verify" else check_health(settings), indent=2
            )
        )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Exceptions from DB/S3 clients can contain credentials or URLs; do not echo them.
        print(json.dumps({"status": "failed", "error_type": type(exc).__name__}))
        raise SystemExit(1)
