"""Real boto3 against loopback HTTP faults; this is NOT server MinIO evidence."""

import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest
from cr_core.config import Settings
from cr_core.sources.publication import PublicationError, SnapshotObjects
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext
from test_source_publication import artifact as artifact


@pytest.fixture
def wire():
    state = {"mode": "success", "puts": [], "gets": [], "data": {}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_PUT(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state["puts"].append((self.path, self.headers.get("If-None-Match")))
            state["data"][self.path] = body
            if state["mode"] == "lost_ack":
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            if state["mode"] == "redirect" and len(state["puts"]) == 1:
                self.send_response(301)
                self.send_header("x-amz-bucket-region", "eu-west-1")
            elif state["mode"] == "retryable":
                self.send_response(503)
            else:
                self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            state["gets"].append(self.path)
            data = state["data"][self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    settings = Settings(
        _env_file=None,
        database_url="postgresql://synthetic",
        redis_url="redis://127.0.0.1:1",
        minio_endpoint=f"http://127.0.0.1:{server.server_port}",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket="synthetic",
        minio_region="us-east-1",
    )
    client = storage_client(settings)
    try:
        yield state, settings, client
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("fault", ["lost_ack", "retryable", "redirect"])
def test_sdk_fault_never_replays_put_and_retains_unknown_candidate(wire, artifact, fault):
    state, _, client = wire
    state["mode"] = fault
    assert client.meta.config.retries == {"mode": "standard", "total_max_attempts": 1}
    objects = SnapshotObjects(client, "synthetic")
    identity = WorkspaceContext(uuid4(), uuid4())
    with pytest.raises(PublicationError, match="object_stage_failed") as failure:
        objects.stage(identity, *artifact()[1:])
    assert len(state["puts"]) == 1 and state["puts"][0][1] is None
    assert len(state["data"]) == 1 and not state["gets"]
    assert state["puts"][0][0].startswith("/synthetic/" + failure.value.retained_prefix)
    # Guard cleanup: a later explicit attempt gets a fresh key and can succeed.
    state["mode"] = "success"
    ref = objects.stage(identity, *artifact()[1:])
    assert not ref.object_key.startswith(failure.value.retained_prefix)
    assert len(state["puts"]) == 4


def test_region_redirect_control_demonstrates_sdk_budget_alone_is_insufficient(wire):
    state, _, client = wire
    state["mode"] = "redirect"
    # Explicit unguarded synthetic control. Same one-total-attempt SDK config
    # sends twice for a region redirect, proving the stage guard test is meaningful.
    client.put_object(Bucket="synthetic", Key="synthetic-control", Body=b"control")
    assert len(state["puts"]) == 2


def test_put_guards_are_scoped_to_concurrent_calls_and_clients(wire, artifact):
    state, settings, client = wire
    other = storage_client(settings)
    try:
        identity = WorkspaceContext(uuid4(), uuid4())
        _, snapshot, bundle = artifact()
        stores = [SnapshotObjects(client, "synthetic"), SnapshotObjects(other, "synthetic")]
        with ThreadPoolExecutor(3) as pool:
            futures = [
                pool.submit(stores[i % 2].stage, identity, snapshot, bundle) for i in range(3)
            ]
            references = [f.result(timeout=10) for f in futures]
        assert len(state["puts"]) == 9 and len({r.object_key for r in references}) == 3
    finally:
        other.close()
