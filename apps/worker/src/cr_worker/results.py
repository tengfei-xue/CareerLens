"""Store Celery results with expiring Redis keys and synchronous result polling."""

from functools import cached_property

from celery.backends.base import KeyValueStoreBackend
from redis import Redis

RESULT_BACKEND = "cr_worker.results:RedisKeyBackend"


class RedisKeyBackend(KeyValueStoreBackend):
    """Keep Celery's key format and TTL without requiring Redis Pub/Sub channels."""

    supports_autoexpire = True

    @cached_property
    def client(self) -> Redis:
        config = self.app.conf
        return Redis.from_url(
            config.broker_url,
            socket_connect_timeout=config.redis_socket_connect_timeout or 3,
            socket_timeout=config.redis_socket_timeout or 30,
        )

    def get(self, key):
        return self.client.get(key)

    def mget(self, keys):
        return self.client.mget(keys)

    def set(self, key, value):
        return self.client.set(key, value, ex=int(self.expires) if self.expires else None)

    def delete(self, key):
        return self.client.delete(key)
