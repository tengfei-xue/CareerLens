"""Per-test Redis keys, shared by real producers and worker subprocesses."""

import uuid

import pytest
from kombu.transport.redis import PrefixedStrictRedis


@pytest.fixture
def broker_key_prefix(monkeypatch):
    prefix = "cr-broker-test-" + uuid.uuid4().hex + ":"
    monkeypatch.setenv("BROKER_E2E_KEY_PREFIX", prefix)
    return prefix


def broker_client(url, prefix):
    client = PrefixedStrictRedis.from_url(url, socket_connect_timeout=2)
    client.global_keyprefix = prefix
    # Kombu does not use these inspection commands, but the tests do.
    client.PREFIXED_SIMPLE_COMMANDS = [*client.PREFIXED_SIMPLE_COMMANDS, "LINDEX", "LRANGE"]
    return client
