"""Protocol-aware loopback proxy that loses a PostgreSQL COMMIT acknowledgement.

The only fault this test double introduces is at the wire level: once the backend
has emitted ``CommandComplete('COMMIT')``, the proxy withholds that frame and the
following ``ReadyForQuery``, then closes the client socket. PostgreSQL emits
``CommandComplete('COMMIT')`` only after ``XLogFlush`` returned, so observing that
frame proves the transaction became durable before the client could confirm it.

Nothing else is simulated. The login is a real ``cr_app`` connection, the
statements are the production ones, and the database is a real isolated
PostgreSQL cluster. This is a synthetic transport fault, not a network outage.

Two boundaries are deliberate and must not be described as product behaviour:

- TLS is disabled for the proxied loopback connection (``sslmode=disable``).
  ``sslmode=prefer`` would open with an SSLRequest that the server answers with a
  bare ``S``/``N`` byte, which is not a v3 frame; the proxy refuses that path
  explicitly rather than misparsing a byte stream. Loopback TLS neither adds nor
  removes anything from COMMIT durability.
- The proxy observes frames, not semantics: it matches the ``COMMIT`` completion
  tag only, and it is armed by the caller before the single START transaction.
"""

import socket
import threading

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

_CHUNK = 65536

# Backend message types the proxy expects before it has parsed anything else.
_BACKEND_TYPES = frozenset(
    {
        b"R",  # Authentication
        b"K",  # BackendKeyData
        b"S",  # ParameterStatus
        b"Z",  # ReadyForQuery
        b"E",  # ErrorResponse
        b"N",  # NoticeResponse
        b"C",  # CommandComplete
        b"T",
        b"D",
        b"1",
        b"2",
        b"3",
        b"n",
        b"s",
        b"I",
        b"A",
        b"v",
        b"t",
        b"G",
        b"H",
        b"W",
        b"d",
        b"c",
    }
)


class PgCommitAckLossProxy:
    """Forward one client to the real server and drop the armed COMMIT ack."""

    def __init__(self, app_url):
        self._app_url = make_url(app_url)
        self.commit_seen = False
        self.frames_forwarded = 0
        self._armed = False
        self._lock = threading.Lock()
        self._accepting = True
        self._threads = []
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(8)
        self._listener.settimeout(0.2)
        self.port = self._listener.getsockname()[1]
        self._acceptor = threading.Thread(target=self._accept_loop, daemon=True)

    def __enter__(self):
        self._acceptor.start()
        return self

    def __exit__(self, *exc_info):
        self._accepting = False
        self._acceptor.join(timeout=5)
        for thread in self._threads:
            thread.join(timeout=5)
        self._listener.close()
        return False

    def engine(self, **kwargs):
        """A cr_app engine pointed at this proxy, armed for the next COMMIT."""

        self._armed = True
        url = self._app_url.set(host="127.0.0.1", port=self.port)
        return create_engine(
            url.update_query_dict({"sslmode": "disable"}),
            hide_parameters=True,
            **kwargs,
        )

    def _accept_loop(self):
        while self._accepting:
            try:
                client, _ = self._listener.accept()
            except (TimeoutError, OSError):
                continue
            server = socket.create_connection(
                (self._app_url.host, self._app_url.port or 5432), timeout=10
            )
            client.settimeout(None)
            server.settimeout(None)
            pair = (
                threading.Thread(target=self._pump_client, args=(client, server), daemon=True),
                threading.Thread(target=self._pump_server, args=(client, server), daemon=True),
            )
            self._threads.extend(pair)
            for thread in pair:
                thread.start()

    def _pump_client(self, client, server):
        """client -> server: opaque passthrough, no frame interpretation."""

        try:
            while True:
                data = client.recv(_CHUNK)
                if not data:
                    break
                server.sendall(data)
        except OSError:
            pass
        finally:
            self._shutdown(client, server)

    def _pump_server(self, client, server):
        """server -> client: forward whole v3 frames, withholding the armed COMMIT."""

        buffer = b""
        try:
            while True:
                data = server.recv(_CHUNK)
                if not data:
                    break
                buffer += data
                while (frame := self._take_frame(buffer)) is not None:
                    buffer = buffer[len(frame) :]
                    if self._withholds(frame):
                        return
                    client.sendall(frame)
                    self.frames_forwarded += 1
        except OSError:
            pass
        finally:
            self._shutdown(client, server)

    @staticmethod
    def _take_frame(buffer):
        if len(buffer) < 5:
            return None
        if buffer[:1] not in _BACKEND_TYPES:
            # A bare SSLRequest answer (single S/N byte) or any unknown leading
            # byte means the byte stream is not a plain v3 frame stream. Fail
            # loudly instead of misparsing and faking a different failure.
            raise RuntimeError(
                "unexpected backend byte 0x%s: is sslmode disabled on the proxied URL?"
                % buffer[:1].hex()
            )
        length = int.from_bytes(buffer[1:5], "big")
        if length < 4:
            raise RuntimeError(f"invalid PostgreSQL frame length {length}")
        total = 1 + length
        return buffer[:total] if len(buffer) >= total else None

    def _withholds(self, frame):
        with self._lock:
            if not self._armed or frame[:1] != b"C" or frame[5:] != b"COMMIT\x00":
                return False
            self.commit_seen = True
            self._armed = False
        return True

    @staticmethod
    def _shutdown(client, server):
        for sock in (client, server):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
