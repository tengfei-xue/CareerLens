"""Ephemeral broker-level presence, independent of task leases or task success."""

from typing import Literal

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

PRESENCE_KEY = "cr:operations:task-worker:v1"
PRESENCE_INTERVAL_SECONDS = 5
PRESENCE_TTL_SECONDS = 20
TASK_QUEUE = "cr-infrastructure"
WorkerPresence = Literal["ready", "offline", "unavailable"]


def presence_client(url: str) -> Redis:
    return Redis.from_url(
        url,
        socket_connect_timeout=1,
        socket_timeout=1,
        retry=Retry(NoBackoff(), 0),
    )


def publish_presence(client: Redis, *, key_prefix: str = "") -> bool:
    """One expiring anonymous marker; failure must not stop task consumption."""
    try:
        return client.set(key_prefix + PRESENCE_KEY, b"1", ex=PRESENCE_TTL_SECONDS) is True
    except RedisError:
        return False


def read_worker_presence(url: str) -> WorkerPresence:
    """No key scanning, worker names, task payloads, retries or control broadcast."""
    try:
        with presence_client(url) as client, client.pipeline(transaction=True) as pipe:
            value, ttl = pipe.get(PRESENCE_KEY).pttl(PRESENCE_KEY).execute()
        if value is None and ttl == -2:
            return "offline"
        if value == b"1" and 0 < ttl <= PRESENCE_TTL_SECONDS * 1000:
            return "ready"
    except (RedisError, ValueError):
        pass
    return "unavailable"
