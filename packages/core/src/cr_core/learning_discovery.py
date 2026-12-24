"""Public GitHub repository discovery and README previews."""

import base64
import http.client
import json
import re
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from urllib.parse import urlencode, urlsplit

from cr_core.sources.acquire import resolve_public_addresses
from cr_core.sources.snapshot import SourceError

HOST = "api.github.com"
MAX_BYTES = 512_000
MAX_README_BYTES = 128_000
REPOSITORY = re.compile(r"[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}")
_SEARCH_PAGE_CONTEXT: ContextVar[int] = ContextVar("learning_search_page", default=1)


def normalize_learning_url(url: str) -> str:
    """Canonicalize a public GitHub repository URL for dismissal matching.

    Case, a trailing slash and a ``.git`` suffix are normalized away; anything
    with a query, fragment or non-github host stays invalid so it is rejected
    rather than silently stored under a wrong key.
    """
    if not isinstance(url, str):
        raise LearningDiscoveryError("learning_url_invalid")
    candidate = url.strip()
    if candidate.endswith("/"):
        candidate = candidate[:-1]
    if candidate.lower().endswith(".git"):
        candidate = candidate[:-4]
    if not re.fullmatch(
        r"https://github\.com/[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}", candidate
    ):
        raise LearningDiscoveryError("learning_url_invalid")
    if candidate.rsplit("/", 1)[-1] in {".", ".."}:
        raise LearningDiscoveryError("learning_url_invalid")
    return candidate.lower()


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
# A repo whose primary subject is the topic, described as a study resource,
# in the topic's usual language is more useful for interview preparation than
# a popular but unrelated project that merely mentions the topic.
_TOPIC_LANGUAGES = {
    "Java": "Java",
    "Spring": "Java",
    "Kafka": "Java",
    "FastAPI": "Python",
    "LangGraph": "Python",
    "LangChain": "Python",
    "Django": "Python",
    "Flask": "Python",
    "Python": "Python",
    "RAG": "Python",
    "PyTorch": "Python",
    "TensorFlow": "Python",
    "React": "TypeScript",
    "Next.js": "TypeScript",
    "Vue": "TypeScript",
    "TypeScript": "TypeScript",
    "Node.js": "JavaScript",
    "JavaScript": "JavaScript",
    "Golang": "Go",
    "Docker": "Go",
    "Kubernetes": "Go",
    "Rust": "Rust",
    "PostgreSQL": "C",
    "Redis": "C",
    "MySQL": "C++",
}
_STUDY_WORDS = re.compile(
    r"(guide|tutorial|best[- ]practices?|interview|awesome|examples?|learn|handbook|"
    r"cheat[- ]?sheet|面试|教程|指南|实战|手册|笔记|进阶)",
    re.IGNORECASE,
)
_UNRELATED_WORDS = re.compile(
    r"(algorithms?\b|leetcode|decompiler|cheat[- ]?engine|wallpaper|douyin|tiktok|"
    r"download|game|music)",
    re.IGNORECASE,
)
_MAX_RESULTS = 8
_SEARCH_PAGE = 15


def _relevance(topic: str, row: dict) -> int:
    name = row["full_name"].rsplit("/", 1)[-1]
    description = row.get("description") or ""
    language = row.get("language") or ""
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(topic) + r"(?![A-Za-z0-9_])"
    score = 0
    if re.search(pattern, name, re.IGNORECASE):
        score += 3
    elif topic.casefold() in name.casefold():
        score += 3
    if re.search(pattern, description, re.IGNORECASE):
        score += 3
    if language and language.casefold() == _TOPIC_LANGUAGES.get(topic, "").casefold():
        score += 2
    if _STUDY_WORDS.search(description):
        score += 2
    if _UNRELATED_WORDS.search(description) or _UNRELATED_WORDS.search(name):
        score -= 2
    return score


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

    def collect(text: str, background_status: str) -> None:
        for topic in TOPICS:
            if topic not in result and re.search(
                r"(?<![A-Za-z0-9_])" + re.escape(topic) + r"(?![A-Za-z0-9_])",
                text,
                re.IGNORECASE,
            ):
                result[topic] = {"background_status": background_status}
                if len(result) == 6:
                    return

    title = (context.get("role") or {}).get("title")
    if isinstance(title, str):
        collect(title, "not_mentioned")
        if len(result) == 6:
            return result

    for row in ordered:
        collect(
            row["text"],
            "not_mentioned" if row["status"] == "not_mentioned" else "mentioned",
        )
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
    language = _TOPIC_LANGUAGES.get(topic)
    page = _SEARCH_PAGE_CONTEXT.get()
    target = "/search/repositories?" + urlencode(
        {
            "q": f"{topic} in:name,description archived:false fork:false stars:>500"
            + (f" language:{language}" if language else ""),
            "per_page": _SEARCH_PAGE,
            "page": page,
            "sort": "stars",
            "order": "desc",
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
    page = _SEARCH_PAGE_CONTEXT.get()
    try:
        document = json.loads(_read_search(topic))
        if (
            not isinstance(document, dict)
            or not isinstance(document.get("items"), list)
            or len(document["items"]) > _SEARCH_PAGE
            or type(document.get("incomplete_results")) is not bool
            or (
                document.get("total_count") is not None
                and (
                    type(document["total_count"]) is not int
                    or document["total_count"] < 0
                )
            )
        ):
            raise ValueError()
        search_pages = 1
        if document.get("total_count") is not None:
            search_pages = min(
                1000 // _SEARCH_PAGE,
                max(1, (document["total_count"] + _SEARCH_PAGE - 1) // _SEARCH_PAGE),
            )
        ranked = []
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
                and not isinstance(description, str)
                or language is not None
                and (not isinstance(language, str) or len(language) > 80)
                or not isinstance(updated, str)
                or len(updated) > 40
            ):
                raise ValueError()
            # A single repository with an over-long description must not fail the
            # whole search; its metadata is still valid, the text is just trimmed.
            if isinstance(description, str) and len(description) > 4000:
                description = description[:4000]
            parsed = datetime.fromisoformat(updated.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError()
            seen.add(name.lower())
            stars = row.get("stargazers_count")
            if stars is None:
                stars = 0
            if type(stars) is not int or stars < 0:
                raise ValueError()
            ranked.append(
                (
                    _relevance(topic, row),
                    stars,
                    {
                        "title": name,
                        "url": "https://github.com/" + name,
                        "description": (description or "")[:600],
                        "language": language,
                        "updated_at": updated,
                    },
                )
            )
        ranked.sort(key=lambda entry: (-entry[0], -entry[1], entry[2]["title"].lower()))
        items = [entry[2] for entry in ranked[:_MAX_RESULTS]]
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": datetime.now(UTC).isoformat(),
            "incomplete": document["incomplete_results"],
            "items": items,
            "_search_page": page,
            "_search_pages": search_pages,
        }
    except LearningDiscoveryError:
        raise
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise LearningDiscoveryError("learning_search_invalid_response") from None


@contextmanager
def learning_search_page(page: int):
    if type(page) is not int or page < 1:
        raise LearningDiscoveryError("learning_search_invalid_response")
    token = _SEARCH_PAGE_CONTEXT.set(page)
    try:
        yield
    finally:
        _SEARCH_PAGE_CONTEXT.reset(token)


def read_learning_preview(repository: str) -> dict:
    if not REPOSITORY.fullmatch(repository) or repository.rsplit("/", 1)[-1] in {".", ".."}:
        raise LearningDiscoveryError("learning_repository_invalid")
    raw = _read_github_json(f"/repos/{repository}/readme")
    try:
        data = json.loads(raw)
        if (
            isinstance(data, dict)
            and data.get("type") == "file"
            and data.get("encoding") == "base64"
            and type(data.get("size")) is int
            and data["size"] > MAX_README_BYTES
        ):
            raise LearningDiscoveryError("learning_readme_too_large")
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
        source_url = data["html_url"] if "html_url" in data else None
        if not isinstance(source_url, str) or len(source_url) > 2048:
            raise ValueError()
        source = urlsplit(source_url)
        if (
            source.scheme != "https"
            or source.netloc != "github.com"
            or not source.path.casefold().startswith(f"/{repository.casefold()}/blob/")
            or source.query
            or source.fragment
            or "\\" in source_url
        ):
            raise ValueError()
        content = base64.b64decode(data["content"].replace("\n", ""), validate=True)
        if len(content) != data["size"]:
            raise ValueError()
        value = content.decode("utf-8-sig").replace("\r\n", "\n")
        if any(ord(char) < 32 and char not in "\n\t" for char in value):
            raise ValueError()
        if not value.strip():
            raise LearningDiscoveryError("learning_readme_missing")
        return {
            "repository": repository,
            "blob_sha": data["sha"],
            "content_kind": "original_readme",
            "markdown": value,
            "source_url": source_url,
        }
    except LearningDiscoveryError:
        raise
    except (ValueError, TypeError, RecursionError):
        raise LearningDiscoveryError("learning_search_invalid_response") from None
