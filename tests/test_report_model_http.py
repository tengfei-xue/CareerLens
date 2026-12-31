"""Actual loopback HTTP boundary, synthetic responses and fake key; never DeepSeek."""

import asyncio
import importlib
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from cr_core.research import generation, model_http
from cr_core.research.generation import (
    TOOL_NAME,
    DeepSeekReportGenerator,
    GenerationConfig,
    GenerationError,
)
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.research.model_providers import route_for_provider
from cr_core.research.model_v2 import _envelope
from model_loopback import loopback_route
from test_model_decode_leakage import evidence
from test_report_generation import budget, encoded, envelope, output
from test_research_graph import reference


@pytest.fixture
def wire(monkeypatch):
    state = {"mode": "success", "requests": [], "headers": [], "result": output(reference())}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            state["requests"].append((self.path, data))
            # Do not retain even a synthetic Authorization header in test evidence.
            assert self.headers.get("Authorization") == "Bearer synthetic-not-real"
            state["headers"].append(self.headers.get("Accept-Encoding"))
            mode = state["mode"]
            if mode == "disconnect":
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            if mode == "headers_timeout":
                time.sleep(0.8)
            elif mode == "headers_slow":
                time.sleep(0.55)
            data = encoded(envelope(state["result"]))
            if mode == "invalid_json":
                data = b"not json"
            elif mode == "declared_large":
                data = b"x" * 2048
            status = int(mode) if mode.isdecimal() else 200
            try:
                self.send_response(status)
                self.send_header(
                    "Content-Type", "text/html" if mode == "type" else "application/json"
                )
                if status in {301, 307}:
                    self.send_header("Location", "/must-never-follow")
                if mode == "encoding":
                    self.send_header("Content-Encoding", "gzip")
                if mode in {"chunked_large", "slow_body"}:
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for _ in range(32):
                        part = b"x" * (256 if mode == "chunked_large" else 1)
                        self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                        self.wfile.flush()
                        if mode == "slow_body":
                            time.sleep(0.03)
                    self.wfile.write(b"0\r\n\r\n")
                else:
                    self.send_header(
                        "Content-Length", str(len(data) + (10 if mode == "truncated" else 0))
                    )
                    self.end_headers()
                    self.wfile.write(data)
                    if mode == "truncated":
                        self.wfile.flush()
                        self.connection.shutdown(socket.SHUT_RDWR)
                        self.connection.close()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass  # Expected server-side consequence of client cancellation/size refusal.

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    # Endpoint is NOT configurable by users/models. Test alone patches the constant.
    monkeypatch.setattr(model_http, "_route", loopback_route(server.server_port))
    # An environment proxy must not receive the request or secret.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def live_config(**updates):
    # Explicit fake credential supplied only to loopback service, no env key read.
    return GenerationConfig(**{"allow_network": True, "api_key": "synthetic-not-real", **updates})


def test_real_transport_to_evidence_gated_draft(wire):
    ref = reference("合成真实HTTP边界😀")
    wire["result"] = output(ref, kind="synthesis")
    generator = DeepSeekReportGenerator(DeepSeekHTTPTransport(), live_config(), budget())
    draft = asyncio.run(generator.generate("合成目标", (ref,), lambda item: item.text))
    assert draft.claims[0].review_status == "unverified"
    assert draft.claims[0].citations == (ref,)
    assert len(wire["requests"]) == 1 and wire["headers"] == ["identity"]
    path, payload = wire["requests"][0]
    assert path == "/beta/chat/completions"
    assert json.loads(payload)["thinking"] == {"type": "disabled"}


@pytest.mark.parametrize(
    ("provider", "path", "thinking"),
    [
        ("zhipu", "/api/paas/v4/chat/completions", {"type": "enabled"}),
        ("qiniu", "/v1/chat/completions", {"type": "disabled"}),
    ],
)
def test_provider_uses_its_registered_endpoint_and_forced_tool_choice(
    wire, provider, path, thinking
):
    model = route_for_provider(provider).model
    config = live_config(model=model)
    payload = _envelope({"goal": "合成目标"}, config)

    asyncio.run(DeepSeekHTTPTransport().send(payload, config))

    [(sent_path, transmitted)] = wire["requests"]
    assert sent_path == path
    assert transmitted == payload
    document = json.loads(transmitted)
    assert document["model"] == model
    assert document["thinking"] == thinking
    assert document["tool_choice"]["function"]["name"] == TOOL_NAME
    assert document["tools"][0]["function"]["strict"] is True


@pytest.mark.parametrize("mode", ["429", "disconnect", "headers_timeout"])
def test_provider_http_failures_do_not_retain_key_or_prompt(wire, mode):
    wire["mode"] = mode
    config = live_config(model="glm-5.3-flash", io_timeout=0.4, total_timeout=0.65)
    payload = b'{"messages":[{"content":"SYNTHETIC_PRIVATE_PROMPT"}]}'
    with pytest.raises(GenerationError) as error:
        asyncio.run(DeepSeekHTTPTransport().send(payload, config))
    trace = evidence(error.value)
    assert "synthetic-not-real" not in trace
    assert "SYNTHETIC_PRIVATE_PROMPT" not in trace
    assert error.value.__context__ is None
    assert len(wire["requests"]) == 1


def test_initial_response_wait_uses_total_deadline_not_short_io_timeout(wire):
    wire["mode"] = "headers_slow"
    ref = reference()
    wire["result"] = output(ref)
    config = live_config(io_timeout=0.2, total_timeout=0.9)

    draft = asyncio.run(
        DeepSeekReportGenerator(DeepSeekHTTPTransport(), config, budget()).generate(
            "合成目标", (ref,), lambda item: item.text
        )
    )

    assert draft.claims[0].citations == (ref,)
    assert len(wire["requests"]) == 1


def test_connect_timeout_is_classified_not_sent(monkeypatch):
    class RefusingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def stream(self, *args, **kwargs):
            raise httpx.ConnectTimeout("synthetic connect timeout")

    monkeypatch.setattr(model_http.httpx, "AsyncClient", RefusingClient)
    config = live_config(connect_timeout=0.1)
    with pytest.raises(GenerationError, match="model_connect_timeout") as error:
        asyncio.run(DeepSeekHTTPTransport().send(b"{}", config))
    assert error.value.outcome == "not_sent"


@pytest.mark.parametrize(
    "mode,code,outcome",
    [
        ("301", "model_http_error", "rejected"),
        ("307", "model_http_error", "rejected"),
        ("429", "model_http_error", "rejected"),
        ("500", "model_http_error", "unknown"),
        ("disconnect", "model_result_unknown", "unknown"),
        ("truncated", "model_result_unknown", "unknown"),
        ("headers_timeout", "model_timeout_unknown", "unknown"),
        ("slow_body", "model_timeout_unknown", "unknown"),
        ("declared_large", "model_response_too_large", "rejected"),
        ("chunked_large", "model_response_too_large", "rejected"),
        ("type", "model_response_type", "rejected"),
        ("encoding", "model_response_encoding", "rejected"),
        ("invalid_json", "model_output_rejected", "rejected"),
    ],
)
def test_http_faults_do_not_retry_redirect_or_echo(wire, mode, code, outcome, caplog):
    wire["mode"] = mode
    ref = reference()
    wire["result"] = output(ref)
    config = live_config(max_response_bytes=1024, io_timeout=0.4, total_timeout=0.65)
    generator = DeepSeekReportGenerator(DeepSeekHTTPTransport(), config, budget())
    started = time.monotonic()
    with pytest.raises(GenerationError, match=code) as error:
        asyncio.run(generator.generate("合成目标", (ref,), lambda item: item.text))
    assert time.monotonic() - started < 1.5
    assert error.value.outcome == outcome
    assert len(wire["requests"]) == 1
    expected_stage = {"headers_timeout": "before_headers", "slow_body": "response_body"}
    if mode in expected_stage:
        assert f"stage={expected_stage[mode]}" in caplog.text
    assert "synthetic-not-real" not in str(error.value) + caplog.text
    assert ref.text not in str(error.value) + caplog.text
    with pytest.raises(GenerationError, match="model_call_consumed"):
        asyncio.run(generator.generate("合成目标", (ref,), lambda item: item.text))
    assert len(wire["requests"]) == 1


@pytest.mark.parametrize(
    "config,code",
    [
        (GenerationConfig(), "model_network_disabled"),
        (GenerationConfig(allow_network=True), "model_key_required"),
        (GenerationConfig(allow_network=True, api_key="bad\r\nheader"), "model_key_invalid"),
        (GenerationConfig(allow_network=True, api_key=""), "model_key_invalid"),
    ],
)
def test_default_and_bad_config_never_construct_http_client(monkeypatch, config, code):
    def forbidden(*args, **kwargs):
        pytest.fail("HTTP client must not be constructed")

    monkeypatch.setattr(model_http.httpx, "AsyncClient", forbidden)
    with pytest.raises(GenerationError, match=code) as error:
        asyncio.run(DeepSeekHTTPTransport().send(b"{}", config))
    assert error.value.outcome == "not_sent"


def test_imports_do_not_read_provider_environment_or_create_clients(monkeypatch):
    import os

    original = os.getenv

    def guarded(name, *args):
        if "DEEPSEEK" in name or name.startswith("S0"):
            pytest.fail("historical credential/budget environment read")
        return original(name, *args)

    monkeypatch.setattr(os, "getenv", guarded)
    monkeypatch.setattr(
        model_http.httpx, "AsyncClient", lambda *a, **k: pytest.fail("import connected")
    )
    # Reload HTTP module only; reloading generation would change exception identity
    # in other tests. Its pure request/schema API is separately tested with no key.
    importlib.reload(model_http)
    assert generation.GenerationConfig().allow_network is False


def test_transport_rejects_oversize_before_client(monkeypatch):
    monkeypatch.setattr(
        model_http.httpx, "AsyncClient", lambda *a, **k: pytest.fail("client created")
    )
    with pytest.raises(GenerationError, match="model_input_too_large") as error:
        asyncio.run(DeepSeekHTTPTransport().send(b" " * 1025, live_config(max_request_bytes=1024)))
    assert error.value.outcome == "not_sent"
