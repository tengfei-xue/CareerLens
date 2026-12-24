"""One allowed HTTPS origin and reviewed sources, immutable Markdown paths, no redirects/proxies.

The socket connects to a validated numeric address, while TLS and Host retain the
allowed hostname. No second DNS resolution can redirect the connection elsewhere.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import os
import re
import socket
import ssl
import time
from datetime import UTC, datetime
from urllib.parse import quote, unquote, urlsplit

from cr_core.learning_catalog import LEARNING_DOCUMENTS
from cr_core.sources.snapshot import (
    AcquisitionConfig,
    Snapshot,
    SnapshotMetadata,
    SourceError,
    SourceIdentity,
    decode_utf8,
    sha256,
)

HOST = "raw.githubusercontent.com"
SOURCE_PROXY_ENV = "CR_SOURCE_PROXY"
FASTAPI_REPOSITORY = ("fastapi", "fastapi")
GITHUB_REPOSITORY = re.compile(r"[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}")
# Keep the existing LangGraph contract. New sources require review at the file and commit level.
_PINNED_DOCUMENTS = frozenset(document.path for document in LEARNING_DOCUMENTS)


def acquisition_version(source: SourceIdentity) -> str:
    if source.repository_uri == "https://github.com/fastapi/fastapi":
        return "github-raw-markdown-v3"
    return "github-raw-markdown-v2"


def parse_github_raw_url(url: str) -> SourceIdentity:
    """Validate the raw-Markdown URL shape; publication policy is enforced separately."""
    # Reject ambiguous URL forms rather than trying to repair untrusted input.
    if not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        raise SourceError("source_not_allowed")
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != HOST
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or "?" in url
            or "#" in url
        ):
            raise SourceError("source_not_allowed")
        path = unquote(parsed.path, encoding="utf-8", errors="strict")
    except ValueError:
        raise SourceError("source_not_allowed") from None
    parts = path.split("/")
    repository = tuple(parts[1:3])
    fastapi_path_allowed = repository != FASTAPI_REPOSITORY or (
        parts[4:7] == ["docs", "en", "docs"]
        and len(parts) >= 8
        and all(re.fullmatch(r"[A-Za-z0-9._~-]+", part) for part in parts[7:])
    )
    if (
        len(parts) < 5
        or not GITHUB_REPOSITORY.fullmatch("/".join(parts[1:3]))
        or repository[1] in {".", ".."}
        or not fastapi_path_allowed
        or not re.fullmatch(r"[0-9a-f]{40}", parts[3])
        or any(p in {"", ".", ".."} for p in parts[1:])
        or any(ord(c) < 32 or ord(c) == 127 or c in "\\%?#" for c in path)
        or not path.endswith(".md")
        or quote(path, safe="/-._~") != parsed.path
    ):
        raise SourceError("source_not_allowed")
    return SourceIdentity(
        repository_uri=f"https://github.com/{parts[1]}/{parts[2]}",
        commit_sha=parts[3],
        path="/".join(parts[4:]),
    )


def validate_url(url: str) -> SourceIdentity:
    source = parse_github_raw_url(url)
    repository_path = source.repository_uri.removeprefix("https://github.com/")
    path = f"/{repository_path}/{source.commit_sha}/{source.path}"
    repository = tuple(repository_path.split("/"))
    if (
        repository not in {("langchain-ai", "langgraph"), FASTAPI_REPOSITORY}
        and path not in _PINNED_DOCUMENTS
    ):
        raise SourceError("source_not_allowed")
    return source


def normalize_public_markdown_urls(urls: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(urls, (list, tuple)) or not 1 <= len(urls) <= 3:
        raise SourceError("source_count_not_allowed")
    normalized = []
    for url in urls:
        if not isinstance(url, str) or len(url) > 2048:
            raise SourceError("source_not_allowed")
        source = parse_github_raw_url(url)
        repository = source.repository_uri.removeprefix("https://github.com/")
        pinned_path = f"/{repository}/{source.commit_sha}/{source.path}"
        # Sealed plans cite the root README unless the exact file was reviewed.
        if (
            source.path != "README.md"
            and source.repository_uri
            not in {
                "https://github.com/langchain-ai/langgraph",
                "https://github.com/fastapi/fastapi",
            }
            and pinned_path not in _PINNED_DOCUMENTS
        ):
            raise SourceError("source_not_allowed")
        normalized.append(
            f"https://{HOST}/{repository}/{source.commit_sha}/{quote(source.path, safe='/-._~')}"
        )
    if len(set(normalized)) != len(normalized):
        raise SourceError("duplicate_source")
    return tuple(normalized)


def resolve_public_addresses(host: str) -> tuple[str, ...]:
    try:
        answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise SourceError("dns_failure") from None
    addresses = tuple(dict.fromkeys(answer[4][0] for answer in answers))
    if not addresses:
        raise SourceError("dns_failure")
    for value in addresses:
        address = ipaddress.ip_address(value)
        # Reject transition/mapped addresses as well as all non-global destinations.
        if (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or (
                isinstance(address, ipaddress.IPv6Address)
                and (address.ipv4_mapped or address.sixtofour or address.teredo)
            )
        ):
            raise SourceError("address_not_allowed")
    return addresses


def _source_proxy() -> tuple[str, int, dict[str, str]] | None:
    """Operator-configured HTTP CONNECT proxy for hosts the local network cannot reach."""
    value = os.environ.get(SOURCE_PROXY_ENV, "").strip()
    if not value:
        return None
    if any(character in value for character in "\r\n\t "):
        raise SourceError("source_proxy_invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise SourceError("source_proxy_invalid") from None
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or port is None
        or not 1 <= port <= 65535
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise SourceError("source_proxy_invalid")
    headers = {}
    if parsed.username is not None:
        credentials = f"{unquote(parsed.username)}:{unquote(parsed.password or '')}"
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(
            credentials.encode("utf-8")
        ).decode("ascii")
    return parsed.hostname, port, headers


def _proxy_tunnel(
    proxy: tuple[str, int, dict[str, str]], config: AcquisitionConfig
) -> socket.socket:
    host, port, headers = proxy
    raw_socket = socket.create_connection((host, port), timeout=config.connect_timeout)
    try:
        raw_socket.settimeout(config.connect_timeout)
        request = [f"CONNECT {HOST}:443 HTTP/1.1", f"Host: {HOST}:443"]
        request.extend(f"{name}: {value}" for name, value in headers.items())
        raw_socket.sendall(("\r\n".join(request) + "\r\n\r\n").encode("ascii"))
        response = bytearray()
        while b"\r\n\r\n" not in response:
            if len(response) >= 16_384:
                raise OSError("proxy response too large")
            block = raw_socket.recv(1)
            if not block:
                raise OSError("proxy closed the tunnel")
            response.extend(block)
        status = bytes(response).split(b"\r\n", 1)[0].split(b" ")
        if len(status) < 2 or status[1] != b"200":
            raise OSError("proxy refused the tunnel")
        return raw_socket
    except BaseException:
        raw_socket.close()
        raise


def _open_connection(
    address: str,
    config: AcquisitionConfig,
    proxy: tuple[str, int, dict[str, str]] | None = None,
) -> http.client.HTTPSConnection:
    connection = http.client.HTTPSConnection(HOST, timeout=config.connect_timeout)
    # A numeric address never re-resolves HOST. TLS verifies HOST using system trust roots.
    raw_socket = (
        _proxy_tunnel(proxy, config)
        if proxy is not None
        else socket.create_connection((address, 443), timeout=config.connect_timeout)
    )
    try:
        connection.sock = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=HOST)
        connection.sock.settimeout(config.read_timeout)
        return connection
    except BaseException:
        raw_socket.close()
        raise


def _read_once(
    url: str,
    address: str,
    config: AcquisitionConfig,
    proxy: tuple[str, int, dict[str, str]] | None = None,
) -> bytes:
    connection = (
        _open_connection(address, config)
        if proxy is None
        else _open_connection(address, config, proxy)
    )
    response = None
    tls_socket = connection.sock
    try:
        connection.request(
            "GET",
            urlsplit(url).path,
            headers={"Accept": "text/plain", "Accept-Encoding": "identity", "User-Agent": "CR/0.1"},
        )
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise SourceError("redirect_denied")
        if response.status != 200:
            raise SourceError(f"http_status_{response.status}")
        # read1's one-underlying-read guarantee does not cover chunk framing:
        # stdlib may readline() extensions/trailers indefinitely on trickling input.
        # Reject every TE value (and TE+CL ambiguity) before parsing any body bytes.
        if response.getheader("Transfer-Encoding") is not None:
            raise SourceError("unsupported_transfer_encoding")
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise SourceError("unsupported_content_encoding")
        content_type = response.getheader("Content-Type", "").lower()
        if content_type.split(";", 1)[0].strip() not in {"text/plain", "text/markdown"}:
            raise SourceError("unsupported_content_type")
        charset = re.search(r"charset\s*=\s*([^;\s]+)", content_type)
        if charset and charset[1].strip('"') not in {"utf-8", "utf8"}:
            raise SourceError("unsupported_charset")
        size = response.getheader("Content-Length")
        if size is not None:
            if not re.fullmatch(r"[0-9]+", size) or len(size) > 12:
                raise SourceError("invalid_content_length")
            if int(size) > config.max_bytes:
                raise SourceError("content_too_large")
        raw = bytearray()
        deadline = time.monotonic() + config.body_timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SourceError("body_timeout")
            # read1 makes at most one underlying read so trickling bodies cannot keep
            # read(n) alive indefinitely by sending less than n bytes each interval.
            tls_socket.settimeout(min(config.read_timeout, remaining))
            try:
                block = response.read1(min(65_536, config.max_bytes + 1 - len(raw)))
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise SourceError("body_timeout") from None
                raise
            if time.monotonic() > deadline:
                raise SourceError("body_timeout")
            raw.extend(block)
            if len(raw) > config.max_bytes:
                raise SourceError("content_too_large")
            if not block or response.isclosed():
                break
        if size is not None and len(raw) != int(size):
            raise http.client.IncompleteRead(bytes(raw))
        return bytes(raw)
    finally:
        if response is not None:
            response.close()
        connection.close()


def acquire_markdown(url: str, config: AcquisitionConfig | None = None) -> Snapshot:
    source = parse_github_raw_url(url)
    version = acquisition_version(source)
    config = config or AcquisitionConfig(version=version)
    if config.version != version:
        raise SourceError("unsupported_acquisition_config")
    proxy = _source_proxy()
    for attempt in range(config.max_attempts):
        addresses = ("proxy",) if proxy is not None else resolve_public_addresses(HOST)
        try:
            address = addresses[attempt % len(addresses)]
            raw = (
                _read_once(url, address, config)
                if proxy is None
                else _read_once(url, address, config, proxy)
            )
        except ssl.SSLError:
            raise SourceError("tls_failure") from None
        except (TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
            code = "network_timeout" if isinstance(exc, TimeoutError) else "read_failure"
            if attempt + 1 < config.max_attempts:
                time.sleep(0.1 * (2**attempt))
                continue
            raise SourceError(code) from None
        except http.client.HTTPException:
            raise SourceError("http_protocol_failure") from None
        except OSError:
            raise SourceError("connection_failure") from None
        decode_utf8(raw)
        snapshot = Snapshot(
            raw=raw,
            metadata=SnapshotMetadata(
                source=source,
                request_url=url,
                final_url=url,
                fetched_at=datetime.now(UTC),
                content_sha256=sha256(raw),
                byte_count=len(raw),
                acquisition=config,
            ),
        )
        snapshot.verify()
        return snapshot
    raise AssertionError("validated max_attempts must be positive")
