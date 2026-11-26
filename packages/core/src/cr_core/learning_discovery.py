"""Public GitHub repository discovery and bounded README excerpts."""

import base64
import http.client
import json
import re
import socket
import ssl
import threading
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urlencode

from cr_core.sources.acquire import resolve_public_addresses
from cr_core.sources.snapshot import SourceError

HOST = "api.github.com"
MAX_BYTES = 512_000
MAX_README_BYTES = 128_000
PREVIEW_CHARS = 2000
REPOSITORY = re.compile(r"[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}")
REQUEST_SECONDS = 12
DNS_SECONDS = 3
CONNECT_SECONDS = 3
_dns_slots = threading.BoundedSemaphore(2)
# Only public technical topics leave the service. Role/resume prose never does.
TOPICS = (
    "LangGraph",
    "LangChain",
    "FastAPI",
    "Django",
    "Flask",
    "Python",
    "PostgreSQL",
    "MySQL",
    "Redis",
    "Kafka",
    "Docker",
    "Kubernetes",
    "TypeScript",
    "JavaScript",
    "React",
    "Vue",
    "Next.js",
    "Node.js",
    "Spring",
    "Java",
    "Golang",
    "Rust",
    "PyTorch",
    "TensorFlow",
    "RAG",
)


class LearningDiscoveryError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def discovery_topic_reasons(context: dict) -> dict[str, dict[str, str]]:
    requirements = context["comparison"]["requirements"]
    decisions = {
        decision["requirement_line"]: decision["status"]
        for decision in context.get("decisions", [])
        if decision["is_current"]
    }

    def priority(row: dict) -> int:
        match decisions.get(row.get("line")):
            case "no_experience":
                return 0
            case "has_experience":
                return 3
            case "unsure":
                return 1
        return 1 if row["status"] == "not_mentioned" else 2

    ordered = sorted(requirements, key=priority)
    result = {}
    for row in ordered:
        for topic in TOPICS:
            if topic not in result and re.search(
                r"(?<![A-Za-z0-9_])" + re.escape(topic) + r"(?![A-Za-z0-9_])",
                row["text"],
                re.IGNORECASE,
            ):
                result[topic] = {
                    "background_status": (
                        "not_mentioned" if row["status"] == "not_mentioned" else "mentioned"
                    ),
                }
                if len(result) == 6:
                    return result
    return result


def discovery_topics(context: dict) -> list[str]:
    return list(discovery_topic_reasons(context))


def _resolve_addresses() -> tuple[str, ...]:
    # OS DNS cannot be cancelled. At most two daemon resolvers may remain pending;
    # callers stop waiting after three seconds and never accumulate more threads.
    if not _dns_slots.acquire(blocking=False):
        raise LearningDiscoveryError("learning_search_unavailable")
    done = threading.Event()
    outcome = []

    def resolve():
        try:
            outcome.append(resolve_public_addresses(HOST))
        except (SourceError, OSError, ValueError):
            pass
        finally:
            _dns_slots.release()
            done.set()

    try:
        threading.Thread(target=resolve, daemon=True, name="learning-dns").start()
    except RuntimeError:
        _dns_slots.release()
        raise LearningDiscoveryError("learning_search_unavailable") from None
    if not done.wait(DNS_SECONDS) or not outcome:
        raise LearningDiscoveryError("learning_search_unavailable")
    return outcome[0]


def _connect_addresses(addresses: tuple[str, ...]) -> socket.socket:
    deadline = time.monotonic() + CONNECT_SECONDS
    for index, address in enumerate(addresses):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            return socket.create_connection(
                (address, 443),
                timeout=min(1, remaining) if index < len(addresses) - 1 else remaining,
            )
        except OSError:
            continue
    raise LearningDiscoveryError("learning_search_unavailable")


def _read_search(topic: str) -> bytes:
    target = "/search/repositories?" + urlencode(
        {
            "q": f"{topic} in:name,description,readme archived:false fork:false",
            "per_page": 8,
            "page": 1,
        }
    )
    return _read_github_json(target)


def _read_github_json(target: str) -> bytes:
    raw = _connect_addresses(_resolve_addresses())
    connection = http.client.HTTPSConnection(HOST, timeout=3)
    sockets = [raw]

    def expire():
        for active in tuple(sockets):
            try:
                active.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            active.close()

    # Bounds headers and chunk framing too, including a peer that trickles bytes.
    timer = threading.Timer(REQUEST_SECONDS, expire)
    timer.daemon = True
    timer.start()
    response = None
    try:
        connection.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=HOST)
        sockets.append(connection.sock)
        connection.sock.settimeout(3)
        connection.request(
            "GET",
            target,
            headers={
                "Accept": "application/vnd.github+json",
                "Accept-Encoding": "identity",
                "User-Agent": "CR-PersonalAgent",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        response = connection.getresponse()
        if response.status in {403, 429}:
            raise LearningDiscoveryError("learning_search_rate_limited")
        if response.status == 404 and target.endswith("/readme"):
            raise LearningDiscoveryError("learning_readme_missing")
        if response.status != 200:
            raise LearningDiscoveryError("learning_search_unavailable")
        if (
            response.getheader("Content-Type", "").split(";")[0].strip() != "application/json"
            or response.getheader("Content-Encoding", "identity").lower() != "identity"
        ):
            raise LearningDiscoveryError("learning_search_invalid_response")
        length = response.getheader("Content-Length")
        transfer = response.getheader("Transfer-Encoding")
        if transfer is not None and (transfer.lower() != "chunked" or length is not None):
            raise LearningDiscoveryError("learning_search_invalid_response")
        if length is not None and (
            not re.fullmatch(r"[0-9]{1,9}", length) or int(length) > MAX_BYTES
        ):
            raise LearningDiscoveryError("learning_search_invalid_response")
        body = bytearray()
        while block := response.read1(min(65536, MAX_BYTES + 1 - len(body))):
            body.extend(block)
            if len(body) > MAX_BYTES:
                raise LearningDiscoveryError("learning_search_invalid_response")
        if length is not None and len(body) != int(length):
            raise LearningDiscoveryError("learning_search_invalid_response")
        return bytes(body)
    except (OSError, http.client.HTTPException):
        raise LearningDiscoveryError("learning_search_unavailable") from None
    finally:
        timer.cancel()
        if response is not None:
            response.close()
        connection.close()
        raw.close()


def search_learning_repositories(topic: str) -> dict:
    if topic not in TOPICS:
        raise LearningDiscoveryError("learning_topic_invalid")
    try:
        document = json.loads(_read_search(topic))
        if (
            not isinstance(document, dict)
            or not isinstance(document.get("items"), list)
            or len(document["items"]) > 8
            or type(document.get("incomplete_results")) is not bool
        ):
            raise ValueError()
        items = []
        seen = set()
        for row in document["items"]:
            if not isinstance(row, dict):
                raise ValueError()
            name = row.get("full_name")
            if (
                not isinstance(name, str)
                or not REPOSITORY.fullmatch(name)
                or name.split("/")[-1] in {".", ".."}
            ):
                raise ValueError()
            if any(type(row.get(key)) is not bool for key in ("private", "archived", "fork")):
                raise ValueError()
            if row["private"] or row["archived"] or row["fork"] or name.lower() in seen:
                continue
            description = row.get("description")
            language = row.get("language")
            updated = row.get("updated_at")
            if (
                description is not None
                and (not isinstance(description, str) or len(description) > 4000)
                or language is not None
                and (not isinstance(language, str) or len(language) > 80)
                or not isinstance(updated, str)
                or len(updated) > 40
            ):
                raise ValueError()
            parsed = datetime.fromisoformat(updated.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError()
            seen.add(name.lower())
            items.append(
                {
                    "title": name,
                    "url": "https://github.com/" + name,
                    "description": (description or "")[:600],
                    "language": language,
                    "updated_at": updated,
                }
            )
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": datetime.now(UTC).isoformat(),
            "incomplete": document["incomplete_results"],
            "items": items,
        }
    except LearningDiscoveryError:
        raise
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise LearningDiscoveryError("learning_search_invalid_response") from None


class _ReadmeText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = True
        elif tag in {"br", "p", "div", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def read_learning_preview(repository: str) -> dict:
    if not REPOSITORY.fullmatch(repository) or repository.rsplit("/", 1)[-1] in {".", ".."}:
        raise LearningDiscoveryError("learning_repository_invalid")
    raw = _read_github_json(f"/repos/{repository}/readme")
    try:
        data = json.loads(raw)
        if (
            not isinstance(data, dict)
            or data.get("type") != "file"
            or data.get("encoding") != "base64"
            or type(data.get("size")) is not int
            or not 0 < data["size"] <= MAX_README_BYTES
            or not isinstance(data.get("content"), str)
            or len(data["content"]) > MAX_README_BYTES * 2
            or not isinstance(data.get("sha"), str)
            or not re.fullmatch(r"[a-f0-9]{40}", data["sha"])
        ):
            raise ValueError()
        content = base64.b64decode(data["content"].replace("\n", ""), validate=True)
        if len(content) != data["size"]:
            raise ValueError()
        value = content.decode("utf-8-sig").replace("\r\n", "\n")
        if any(ord(char) < 32 and char not in "\n\t" for char in value):
            raise ValueError()
        value = re.sub(r"!?\[([^\]\n]{0,200})\]\([^()\n]{0,1000}\)", r"\1", value)
        value = re.sub(r"(?m)^#{1,6}[ \t]+", "", value)
        parser = _ReadmeText()
        parser.feed(value)
        parser.close()
        excerpt = "".join(parser.parts).strip()
        if not excerpt:
            raise LearningDiscoveryError("learning_readme_missing")
        return {
            "repository": repository,
            "blob_sha": data["sha"],
            "excerpt": excerpt[:PREVIEW_CHARS],
            "truncated": len(excerpt) > PREVIEW_CHARS,
        }
    except LearningDiscoveryError:
        raise
    except (ValueError, TypeError, RecursionError):
        raise LearningDiscoveryError("learning_search_invalid_response") from None
