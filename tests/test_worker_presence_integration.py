"""Real worker start/refresh/kill on a disposable broker; no business messages."""

import os
import time

import pytest
from cr_core.worker_presence import PRESENCE_KEY, presence_client, read_worker_presence
from test_database import db as db
from test_model_v2_broker_redelivery import broker as broker
from test_model_v2_broker_redelivery import broker_key_prefix as broker_key_prefix
from test_model_v2_broker_redelivery import start_worker, stop_worker, wait_until, worker_env

pytestmark = pytest.mark.integration


def test_real_worker_refreshes_presence_and_abrupt_exit_expires(db, broker, broker_key_prefix):
    # The external broker fixture supplies the same unique namespace to Celery
    # and its heartbeat reader. Only a disposable local broker uses plain keys.
    external = bool(os.environ.get("BROKER_E2E_REDIS_URL"))
    prefix = broker_key_prefix if external else ""
    if external:
        assert (
            prefix.startswith("cr-broker-test-") and prefix == os.environ["BROKER_E2E_KEY_PREFIX"]
        )
    marker = prefix + PRESENCE_KEY

    def status():
        return read_worker_presence(broker.url, key_prefix=prefix)

    cwd = broker.base / "presence-worker"
    process = None
    with presence_client(broker.url) as client:
        assert status() == "offline"
        try:
            process = start_worker(
                broker,
                cwd,
                worker_env(db, broker, cwd),
                "presence@localhost",
                app_name="broker_redelivery_app" if external else "cr_worker.app:app",
            )
            # Startup dependency: worker+Redis, critical; 30s/.2s; fail+cleanup on timeout.
            wait_until(
                lambda: status() == "ready",
                "worker never published presence",
                timeout=30,
            )
            first_ttl = client.pttl(marker)
            assert 0 < first_ttl <= 20000
            # Wait 7s for the live timer; failure stops the worker without restarting.
            time.sleep(7)
            assert process.poll() is None
            assert client.pttl(marker) > first_ttl - 5000
            stop_worker(process, kill=True)
            # TTL expiry dependency, critical; 22s/.2s; fail+cleanup on timeout.
            wait_until(
                lambda: status() == "offline",
                "dead worker retained presence",
                timeout=22,
            )
            assert not client.exists(marker)
        finally:
            if process is not None:
                stop_worker(process, kill=True)
