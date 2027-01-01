"""Real Redis proof that abandoned keys cannot leak into the next test."""

import gc
import uuid
import weakref

import pytest
import redis
from broker_test_isolation import broker_client
from celery import Celery
from cr_core.worker_presence import PRESENCE_KEY
from cr_worker.results import RESULT_BACKEND
from test_database import db as db
from test_model_v2_broker_redelivery import broker as broker
from test_model_v2_broker_redelivery import broker_key_prefix as broker_key_prefix
from test_model_v2_broker_redelivery import (
    read_log,
    start_worker,
    stop_worker,
    wait_until,
    worker_env,
)

pytestmark = pytest.mark.integration


def test_broker_namespace_preserves_other_test_keys(broker, broker_key_prefix):
    next_prefix = "cr-broker-test-" + uuid.uuid4().hex + ":"
    next_client = broker_client(broker.url, next_prefix)
    raw = redis.Redis.from_url(broker.url)
    producer = Celery(
        "isolated-producer",
        broker=broker.url,
        broker_transport_options={"global_keyprefix": broker_key_prefix},
    )
    try:
        previous_global_state = (raw.hgetall("unacked"), raw.lrange("cr-infrastructure", 0, -1))
        broker.client.hset("unacked", "abandoned", "evidence")
        message = producer.send_task("cr.research.run", args=[{}], queue="cr-infrastructure")
        assert broker.client.llen("cr-infrastructure") == 1
        assert message.id.encode() in broker.client.lindex("cr-infrastructure", 0)
        assert len(broker.client.lrange("cr-infrastructure", 0, -1)) == 1
        assert next_client.hlen("unacked") == next_client.llen("cr-infrastructure") == 0
        assert raw.hget(broker_key_prefix + "unacked", "abandoned") == b"evidence"
        assert raw.llen(broker_key_prefix + "cr-infrastructure") == 1
        assert (raw.hgetall("unacked"), raw.lrange("cr-infrastructure", 0, -1)) == (
            previous_global_state
        )
    finally:
        producer.close()
        next_client.close()
        raw.close()


def test_worker_result_backend_is_namespaced(db, broker, broker_key_prefix):
    raw = redis.Redis.from_url(broker.url)
    producer = Celery(
        "isolated-result-producer",
        broker=broker.url,
        backend=RESULT_BACKEND,
        broker_transport_options={"global_keyprefix": broker_key_prefix},
        result_backend_transport_options={"global_keyprefix": broker_key_prefix},
    )
    cwd = broker.base / "result-worker-cwd"
    worker = None
    result = None
    try:
        previous_result_keys = set(raw.scan_iter(match="celery-task-meta-*"))
        previous_presence = raw.get(PRESENCE_KEY)
        worker = start_worker(
            broker, cwd, worker_env(db, broker, cwd), "namespaced-result@localhost"
        )
        wait_until(lambda: "ready" in read_log(cwd), "result worker never became ready")
        wait_until(
            lambda: raw.get(broker_key_prefix + PRESENCE_KEY) == b"1",
            "namespaced worker presence missing",
            timeout=15,
        )
        assert 0 < raw.pttl(broker_key_prefix + PRESENCE_KEY) <= 20000
        assert raw.get(PRESENCE_KEY) == previous_presence
        # Invalid payload deliberately fails before any business execution.
        result = producer.send_task("cr.research.run", args=[{}], queue="cr-infrastructure")
        result.get(timeout=30, propagate=False)
        assert result.state == "FAILURE"
        plain_key = "celery-task-meta-" + result.id
        assert not raw.exists(plain_key)
        assert raw.exists(broker_key_prefix + plain_key)
        assert 0 < raw.ttl(broker_key_prefix + plain_key) <= 3600
        assert set(raw.scan_iter(match="celery-task-meta-*")) == previous_result_keys
    finally:
        if worker is not None:
            stop_worker(worker, kill=False)
        if result is not None:
            result.forget()
            # AsyncResult has promise cycles; release them while Redis is still alive.
            result_reference = weakref.ref(result)
            result = None
            gc.collect()
            assert result_reference() is None
        producer.close()
        raw.close()
