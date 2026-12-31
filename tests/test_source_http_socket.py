"""Synthetic HTTP over real local sockets; production TLS/IP policy is not bypassed.

Only connection creation is substituted. HTTPConnection/HTTPResponse, socket timeouts,
framing parsing and cleanup run for real. No Internet dependency.
"""

import http.client
import socket
import threading
import time
from contextlib import contextmanager

import pytest
from cr_core.sources import acquire
from cr_core.sources.snapshot import AcquisitionConfig, SourceError

URL = "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a" * 40 + "/README.md"


def test_source_proxy_requires_http_url_and_parses_auth(monkeypatch):
    monkeypatch.setenv("source_proxy", "http://user:p%40ss@127.0.0.1:7897")
    host, port, headers = acquire._source_proxy()
    assert (host, port) == ("127.0.0.1", 7897)
    assert headers["Proxy-Authorization"].startswith("Basic ")

    monkeypatch.setenv("source_proxy", "socks5://127.0.0.1:1080")
    with pytest.raises(SourceError, match="source_proxy_invalid"):
        acquire._source_proxy()

    monkeypatch.delenv("source_proxy")
    assert acquire._source_proxy() is None


@contextmanager
def response_server(monkeypatch, headers, blocks, interval=0.0):
    client, server = socket.socketpair()
    client.settimeout(0.08)
    stop = threading.Event()
    failures = []

    def serve():
        try:
            server.settimeout(1.0)
            request = b""
            while b"\r\n\r\n" not in request:
                request += server.recv(4096)
            server.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n" + headers + b"\r\n")
            for block in blocks:
                if stop.wait(interval):
                    break
                server.sendall(block)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # Expected when the connector rejects framing or times out.
        except Exception as exc:
            failures.append(type(exc).__name__)
        finally:
            server.close()

    connection = http.client.HTTPConnection(acquire.HOST)
    connection.sock = client
    monkeypatch.setattr(acquire, "_open_connection", lambda *args: connection)
    thread = threading.Thread(target=serve)
    thread.start()
    try:
        yield client, connection
        assert client.fileno() == -1
        assert connection.sock is None
    finally:
        stop.set()
        client.close()
        thread.join(timeout=2.0)
        assert not thread.is_alive()
        assert not failures


def test_slow_chunk_metadata_rejected_before_parser_can_exceed_deadline(monkeypatch):
    # Previously one read1 parsed the entire slowly trickling extension for >0.4s,
    # despite body_timeout=0.1 and read_timeout=0.08. Reject TE before consuming it.
    blocks = [b"1;", *([b"x"] * 20), b"\r\nx\r\n0\r\n\r\n"]
    with response_server(monkeypatch, b"Transfer-Encoding: chunked\r\n", blocks, 0.02):
        started = time.monotonic()
        with pytest.raises(SourceError, match="unsupported_transfer_encoding"):
            acquire._read_once(
                URL,
                "test-only",
                AcquisitionConfig(
                    body_timeout=0.1,
                    read_timeout=0.08,
                ),
            )
        assert time.monotonic() - started < 0.25


@pytest.mark.parametrize("framing", ["length", "close"])
def test_normal_real_socket_response_and_cleanup(monkeypatch, framing):
    raw = "中😀\r\n原始字节".encode()
    headers = (
        f"Content-Length: {len(raw)}\r\n".encode()
        if framing == "length"
        else b"Connection: close\r\n"
    )
    with response_server(monkeypatch, headers, [raw[:4], raw[4:]], 0.01):
        assert acquire._read_once(URL, "test-only", AcquisitionConfig()) == raw


def test_truncated_real_socket_body_and_cleanup(monkeypatch):
    with response_server(monkeypatch, b"Content-Length: 20\r\n", [b"short"]):
        with pytest.raises(http.client.IncompleteRead):
            acquire._read_once(URL, "test-only", AcquisitionConfig())


def test_body_deadline_bounds_real_trickling_identity_body(monkeypatch):
    with response_server(monkeypatch, b"Content-Length: 100\r\n", [b"x"] * 100, 0.02):
        started = time.monotonic()
        with pytest.raises((SourceError, TimeoutError)) as caught:
            acquire._read_once(
                URL,
                "test-only",
                AcquisitionConfig(
                    body_timeout=0.1,
                    read_timeout=0.08,
                ),
            )
        assert time.monotonic() - started < 0.25
        if isinstance(caught.value, SourceError):
            assert caught.value.code == "body_timeout"


@pytest.mark.parametrize(
    "headers",
    [
        b"Transfer-Encoding: chunked\r\n",
        b"Transfer-Encoding: identity\r\n",
        b"Transfer-Encoding: gzip, chunked\r\n",
        b"Transfer-Encoding: chunked\r\nContent-Length: 1\r\n",
        b"Transfer-Encoding: identity\r\nTransfer-Encoding: chunked\r\n",
    ],
)
def test_all_transfer_encoding_rejected_without_parsing_body(monkeypatch, headers):
    # Includes ambiguous/multiple framing headers, not just HTTPResponse.chunked.
    with response_server(monkeypatch, headers, [b"0\r\n", b"X-Trailer: slow", b"\r\n\r\n"], 0.02):
        with pytest.raises(SourceError, match="unsupported_transfer_encoding"):
            acquire._read_once(URL, "test-only", AcquisitionConfig())
