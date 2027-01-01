"""Presence semantics and consumer lifecycle, without a model or business task."""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from cr_core import worker_presence as presence
from cr_worker.presence import TaskWorkerPresence
from redis.exceptions import ConnectionError


def test_presence_uses_bounded_connections_and_anonymous_expiring_marker(monkeypatch):
    client = Mock()
    client.set.return_value = True

    def connect(url, **kwargs):
        assert url == "redis://synthetic"
        assert kwargs["socket_connect_timeout"] == kwargs["socket_timeout"] == 1
        assert kwargs["retry"].get_retries() == 0
        return client

    monkeypatch.setattr(presence.Redis, "from_url", connect)
    assert presence.presence_client("redis://synthetic") is client
    assert presence.publish_presence(client)
    client.set.assert_called_once_with(presence.PRESENCE_KEY, b"1", ex=20)
    client.set.side_effect = ConnectionError("sensitive URL")
    assert presence.publish_presence(client) is False


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ([None, -2], "offline"),
        ([b"1", 20000], "ready"),
        ([b"1", 1], "ready"),
        ([b"1", -1], "unavailable"),
        ([b"1", 20001], "unavailable"),
        ([b"1", 0], "unavailable"),
        ([b"private", 100], "unavailable"),
    ],
)
def test_presence_validates_marker_and_redis_expiration(monkeypatch, result, expected):
    client = MagicMock()
    client.__enter__.return_value = client
    pipe = client.pipeline.return_value.__enter__.return_value
    pipe.get.return_value.pttl.return_value.execute.return_value = result
    monkeypatch.setattr(presence, "presence_client", lambda url: client)
    assert presence.read_worker_presence("redis://synthetic") == expected
    client.pipeline.assert_called_once_with(transaction=True)
    pipe.get.assert_called_once_with(presence.PRESENCE_KEY)
    pipe.get.return_value.pttl.assert_called_once_with(presence.PRESENCE_KEY)
    client.__exit__.assert_called_once()


def test_named_worker_uses_same_namespace_for_read_and_write(monkeypatch):
    client = MagicMock()
    client.set.return_value = True
    client.__enter__.return_value = client
    pipe = client.pipeline.return_value.__enter__.return_value
    pipe.get.return_value.pttl.return_value.execute.return_value = [b"1", 12000]
    monkeypatch.setattr(presence, "presence_client", lambda url: client)
    assert presence.publish_presence(client, key_prefix="isolated:", worker_name="jobs")
    marker = client.set.call_args.args[0]
    assert marker.startswith("isolated:cr:operations:consumer:")
    assert (
        presence.read_worker_presence(
            "redis://synthetic", key_prefix="isolated:", worker_name="jobs"
        )
        == "ready"
    )
    pipe.get.assert_called_once_with(marker)
    pipe.get.return_value.pttl.assert_called_once_with(marker)


def test_presence_connection_failure_is_unavailable(monkeypatch):
    def fail(url):
        raise ConnectionError("private credentials")

    monkeypatch.setattr(presence, "presence_client", fail)
    assert presence.read_worker_presence("redis://synthetic") == "unavailable"


def test_consumer_only_publishes_for_dispatcher_queue_and_stops_timer(monkeypatch):
    client = Mock()
    consumer = Mock()
    consumer.hostname = "jobs@synthetic"
    consumer.app.conf.broker_url = "redis://synthetic"
    consumer.app.conf.broker_transport_options = {"global_keyprefix": "isolated:"}
    consumer.task_consumer.queues = [SimpleNamespace(name="another-queue")]
    consumer.task_consumer.consuming_from.return_value = False
    monkeypatch.setattr("cr_worker.presence.presence_client", lambda url: client)
    step = TaskWorkerPresence(consumer)
    step.start(consumer)
    client.set.assert_not_called()
    consumer.task_consumer.queues = [SimpleNamespace(name=presence.TASK_QUEUE)]
    step.publish()
    client.set.assert_not_called()
    consumer.task_consumer.consuming_from.return_value = True
    step.publish()
    assert client.set.call_count == 2
    client.set.assert_any_call("isolated:" + presence.PRESENCE_KEY, b"1", ex=20)
    consumer.task_consumer.queues = [SimpleNamespace(name="cr-job-discovery")]
    consumer.task_consumer.consuming_from.side_effect = lambda name: name == "cr-job-discovery"
    step.publish()
    assert client.set.call_count == 3
    key = client.set.call_args.args[0]
    assert key == "isolated:" + presence._marker(consumer.hostname)
    assert consumer.hostname not in key
    assert key != "isolated:" + presence._marker("other@synthetic")
    consumer.task_consumer = None
    step.publish()
    assert client.set.call_count == 3
    step.stop(consumer)
    consumer.timer.cancel.assert_called_once_with(consumer.timer.call_repeatedly.return_value)
    client.close.assert_called_once()
    client.delete.assert_not_called()
