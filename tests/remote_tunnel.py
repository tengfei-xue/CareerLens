"""Read-only SSH helper for this slice: port-forward remote CR test services.

Holds a tunnel from local ports to the CR test PostgreSQL (54341) and the
dedicated boss-discovery Redis (6391) on the authorized test server.
Set TEST_SSH_PASSWORD in the process environment and register the server's
verified host key in the user's SSH known_hosts file before connecting.
"""

from __future__ import annotations

import os
import select
import socket
import threading
import time

import paramiko

REMOTE_HOST = "10.104.0.111"
REMOTE_PORT = 1212
REMOTE_USER = "iiip603"
FORWARDS = {  # local -> remote
    25441: 54341,
    26391: 6391,
}


class ForwardServer(threading.Thread):
    def __init__(self, client: paramiko.SSHClient, local: int, remote: int):
        super().__init__(daemon=True)
        self.client = client
        self.local = local
        self.remote = remote
        self.running = True
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", local))
        self.sock.listen(8)

    def run(self) -> None:
        while self.running:
            readable, _, _ = select.select([self.sock], [], [], 1.0)
            if not readable:
                continue
            client_sock, _ = self.sock.accept()
            threading.Thread(target=self._handle, args=(client_sock,), daemon=True).start()

    def _handle(self, client_sock: socket.socket) -> None:
        try:
            channel = self.client.get_transport().open_channel(
                "direct-tcpip",
                ("127.0.0.1", self.remote),
                client_sock.getpeername(),
            )
        except Exception:
            client_sock.close()
            return
        try:
            while True:
                readable, _, _ = select.select([client_sock, channel], [], [], 60.0)
                if not readable:
                    break
                if client_sock in readable:
                    data = client_sock.recv(65536)
                    if not data:
                        break
                    channel.sendall(data)
                if channel in readable:
                    data = channel.recv(65536)
                    if not data:
                        break
                    client_sock.sendall(data)
        except Exception:
            pass
        finally:
            channel.close()
            client_sock.close()

    def stop(self) -> None:
        self.running = False
        self.sock.close()


class Tunnel:
    def __init__(self):
        password = os.environ.get("TEST_SSH_PASSWORD")
        if not password:
            raise RuntimeError("Set TEST_SSH_PASSWORD for the CR test server")
        self.client = paramiko.SSHClient()
        self.client.load_system_host_keys()
        self.client.connect(
            hostname=REMOTE_HOST,
            port=REMOTE_PORT,
            username=REMOTE_USER,
            password=password,
            look_for_keys=False,
            allow_agent=False,
            timeout=30,
            banner_timeout=30,
        )
        self.servers = [
            ForwardServer(self.client, local, remote) for local, remote in FORWARDS.items()
        ]
        for server in self.servers:
            server.start()

    def wait_ready(self, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        for local, remote in FORWARDS.items():
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", local), timeout=2):
                        break
                except OSError:
                    time.sleep(0.5)
            else:
                raise RuntimeError(f"tunnel port {local} not ready")

    def close(self) -> None:
        for server in self.servers:
            server.stop()
        self.client.close()
