import base64
import json
import threading
import time

import pytest
from cr_core import learning_discovery as discovery


def repository(**changes):
    return {
        "full_name": "example/fastapi-guide",
        "description": "Public tutorial",
        "private": False,
        "archived": False,
        "fork": False,
        "language": "Python",
        "updated_at": "2026-11-17T00:00:00Z",
        **changes,
    }


def install_document(monkeypatch, rows):
    monkeypatch.setattr(
        discovery,
        "_read_search",
        lambda _: json.dumps(
            {
                "items": rows,
                "incomplete_results": False,
            }
        ).encode(),
    )


def test_context_only_extracts_public_topics_and_prioritizes_unmentioned_requirements():
    context = {
        "comparison": {
            "requirements": [
                {"status": "related_background", "text": "Python, JavaScript"},
                {
                    "status": "not_mentioned",
                    "text": "Internal Acme project: LangGraph and FastAPI; me@example.com",
                },
            ]
        }
    }
    assert discovery.discovery_topics(context) == ["LangGraph", "FastAPI", "Python", "JavaScript"]
    reasons = discovery.discovery_topic_reasons(context)
    assert reasons["LangGraph"] == {
        "background_status": "not_mentioned",
    }
    assert reasons["Python"]["background_status"] == "mentioned"
    context["comparison"]["requirements"] = [
        {"status": "not_mentioned", "text": "private client experience"}
    ]
    assert discovery.discovery_topics(context) == []


def test_context_uses_role_title_as_a_public_topic_without_exposing_resume_text():
    context = {
        "role": {"title": "Java 后端开发实习生"},
        "comparison": {
            "requirements": [
                {"status": "not_mentioned", "text": "负责内部客户项目"},
            ]
        },
    }
    assert discovery.discovery_topics(context) == ["Java"]


def test_unknown_topic_never_reaches_network(monkeypatch):
    monkeypatch.setattr(discovery, "_read_search", lambda _: pytest.fail("network reached"))
    with pytest.raises(discovery.LearningDiscoveryError, match="learning_topic_invalid"):
        discovery.search_learning_repositories("resume with private details")


def test_topic_order_uses_current_self_reports_but_never_their_private_notes():
    context = {
        "comparison": {
            "requirements": [
                {"line": 1, "status": "not_mentioned", "text": "Python"},
                {"line": 2, "status": "not_mentioned", "text": "FastAPI"},
                {"line": 3, "status": "related_background", "text": "LangGraph"},
                {"line": 4, "status": "not_mentioned", "text": "JavaScript"},
            ]
        },
        "decisions": [
            {"requirement_line": 1, "is_current": True, "status": "has_experience"},
            {
                "requirement_line": 3,
                "is_current": True,
                "status": "no_experience",
                "detail": "Redis",
            },
            {"requirement_line": 4, "is_current": False, "status": "no_experience"},
        ],
    }
    assert discovery.discovery_topics(context) == ["LangGraph", "FastAPI", "JavaScript", "Python"]


def test_provider_failure_keeps_domain_classification(monkeypatch):
    def fail(_):
        raise discovery.LearningDiscoveryError("learning_search_rate_limited")

    monkeypatch.setattr(discovery, "_read_search", fail)
    with pytest.raises(discovery.LearningDiscoveryError, match="learning_search_rate_limited"):
        discovery.search_learning_repositories("Python")


def test_results_are_real_metadata_with_constructed_safe_urls(monkeypatch):
    install_document(
        monkeypatch,
        [
            repository(html_url="javascript:bad()"),
            repository(),
            repository(full_name="other/private", private=True),
            repository(full_name="other/archived", archived=True),
            repository(full_name="other/fork", fork=True),
        ],
    )
    result = discovery.search_learning_repositories("FastAPI")
    assert result["provider"] == "github-public-repositories"
    assert result["topic"] == "FastAPI" and not result["incomplete"]
    assert result["items"] == [
        {
            "title": "example/fastapi-guide",
            "url": "https://github.com/example/fastapi-guide",
            "description": "Public tutorial",
            "language": "Python",
            "updated_at": "2026-11-17T00:00:00Z",
        }
    ]
    assert "stars" not in result["items"][0]


def test_results_rank_topic_relevance_over_raw_popularity(monkeypatch):
    install_document(
        monkeypatch,
        [
            repository(
                full_name="popular/random",
                description="A popular project that merely mentions Java once",
                language="Java",
                stargazers_count=200_000,
            ),
            repository(
                full_name="study/java-interview-guide",
                description="Java backend interview guide with JVM and Spring examples",
                language="Java",
                stargazers_count=20_000,
            ),
            repository(
                full_name="algorithms/java",
                description="All algorithms implemented in Java",
                language="Java",
                stargazers_count=80_000,
            ),
        ],
    )
    titles = [item["title"] for item in discovery.search_learning_repositories("Java")["items"]]
    assert titles[0] == "study/java-interview-guide"
    assert titles[-1] == "popular/random"


def test_readme_preview_returns_complete_markdown(monkeypatch):
    content = (
        b"# Getting started\n\n[Guide](docs/guide.md)\n\n"
        + b"Body paragraph.\n\n" * 230
        + b"## Final section\n"
    )

    def read(path):
        assert path == "/repos/example/fastapi-guide/readme"
        return json.dumps(
            {
                "type": "file",
                "encoding": "base64",
                "size": len(content),
                "content": base64.b64encode(content).decode("ascii"),
                "sha": "a" * 40,
                "html_url": "https://github.com/example/fastapi-guide/blob/main/README.md",
            }
        ).encode()

    monkeypatch.setattr(discovery, "_read_github_json", read)

    preview = discovery.read_learning_preview("example/fastapi-guide")

    assert preview == {
        "repository": "example/fastapi-guide",
        "blob_sha": "a" * 40,
        "content_kind": "original_readme",
        "markdown": content.decode(),
        "source_url": "https://github.com/example/fastapi-guide/blob/main/README.md",
    }


def test_readme_preview_rejects_unbounded_or_untrusted_repository_input(monkeypatch):
    monkeypatch.setattr(discovery, "_read_github_json", lambda _: pytest.fail("network reached"))
    for repository_name in ("../private", "example/../private", "example/repo?token=x"):
        with pytest.raises(discovery.LearningDiscoveryError, match="learning_repository_invalid"):
            discovery.read_learning_preview(repository_name)


def test_readme_preview_rejects_oversized_or_malformed_content(monkeypatch):
    document = {
        "type": "file",
        "encoding": "base64",
        "size": discovery.MAX_README_BYTES + 1,
        "content": "",
        "sha": "a" * 40,
    }
    monkeypatch.setattr(discovery, "_read_github_json", lambda _: json.dumps(document).encode())
    with pytest.raises(discovery.LearningDiscoveryError, match="learning_readme_too_large"):
        discovery.read_learning_preview("example/fastapi-guide")


@pytest.mark.parametrize(
    "changes",
    [
        {"full_name": "../private"},
        {"full_name": "evil/repo/extra"},
        {"description": 42},
        {"private": "false"},
        {"updated_at": "bad"},
        {"updated_at": "2026-01-01"},
        {"language": []},
    ],
)
def test_invalid_external_metadata_is_rejected(monkeypatch, changes):
    install_document(monkeypatch, [repository(**changes)])
    with pytest.raises(discovery.LearningDiscoveryError, match="learning_search_invalid_response"):
        discovery.search_learning_repositories("Python")


def test_one_overlong_description_does_not_discard_the_whole_search(monkeypatch):
    install_document(
        monkeypatch,
        [
            repository(full_name="verbose/repo", description="x" * 4001),
            repository(full_name="example/fastapi-guide"),
        ],
    )
    titles = [item["title"] for item in discovery.search_learning_repositories("FastAPI")["items"]]
    assert sorted(titles) == ["example/fastapi-guide", "verbose/repo"]
    descriptions = {
        item["title"]: item["description"]
        for item in discovery.search_learning_repositories("FastAPI")["items"]
    }
    assert len(descriptions["verbose/repo"]) == 600


def install_transport(monkeypatch, *, status=200, headers=None, blocks=None):
    state = {"closed": False, "response_closed": False, "timer_cancelled": False}

    class Socket:
        def settimeout(self, value):
            assert value == 3

        def close(self):
            state["closed"] = True

    class Response:
        def __init__(self):
            self.status = status
            self.blocks = list(blocks or [])

        def getheader(self, key, default=None):
            return ({"Content-Type": "application/json", **(headers or {})}).get(key, default)

        def read1(self, size):
            return self.blocks.pop(0) if self.blocks else b""

        def close(self):
            state["response_closed"] = True

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.github.com" and timeout == 3

        def request(self, method, path, headers):
            state["request"] = (method, path, headers)

        def getresponse(self):
            return Response()

        def close(self):
            self.sock.close()

    class TLS:
        def wrap_socket(self, raw, *, server_hostname):
            assert server_hostname == "api.github.com"
            return raw

    class Timer:
        def __init__(self, seconds, callback):
            assert seconds == 12
            state["expiry"] = callback

        def start(self):
            pass

        def cancel(self):
            state["timer_cancelled"] = True

    def connect(address, timeout):
        assert address == ("8.8.8.8", 443) and 0 < timeout <= 3
        return Socket()

    monkeypatch.setattr(discovery, "resolve_public_addresses", lambda host: ("8.8.8.8",))
    monkeypatch.setattr(discovery.socket, "create_connection", connect)
    monkeypatch.setattr(discovery.ssl, "create_default_context", lambda: TLS())
    monkeypatch.setattr(discovery.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(discovery.threading, "Timer", Timer)
    return state


def test_dns_deadline_releases_caller_and_caps_pending_resolvers(monkeypatch):
    release = threading.Event()
    slots = threading.BoundedSemaphore(2)
    calls = []

    def stalled(host):
        calls.append(host)
        assert release.wait(2)
        return ("8.8.8.8",)

    monkeypatch.setattr(discovery, "_dns_slots", slots)
    monkeypatch.setattr(discovery, "DNS_SECONDS", 0.03)
    monkeypatch.setattr(discovery, "resolve_public_addresses", stalled)
    started = time.monotonic()
    try:
        for _ in range(4):
            with pytest.raises(discovery.LearningDiscoveryError, match="unavailable"):
                discovery._resolve_addresses()
        assert time.monotonic() - started < 1
        assert calls == [discovery.HOST, discovery.HOST]
    finally:
        release.set()
        assert slots.acquire(timeout=2)
        assert slots.acquire(timeout=2)
        slots.release()
        slots.release()
    monkeypatch.setattr(discovery, "resolve_public_addresses", lambda host: ("8.8.8.8",))
    assert discovery._resolve_addresses() == ("8.8.8.8",)


def test_connections_try_another_public_address_within_shared_budget(monkeypatch):
    calls = []
    sentinel = object()

    def connect(address, timeout):
        calls.append((address, timeout))
        if len(calls) == 1:
            raise OSError("first address unavailable")
        return sentinel

    monkeypatch.setattr(discovery.socket, "create_connection", connect)
    assert discovery._connect_addresses(("8.8.8.8", "1.1.1.1")) is sentinel
    assert calls[0] == (("8.8.8.8", 443), 1)
    assert calls[1][0] == ("1.1.1.1", 443)
    assert 0 < calls[1][1] <= 3


def test_fixed_public_transport_pins_tls_and_accepts_bounded_chunked_json(monkeypatch):
    state = install_transport(monkeypatch, headers={"Transfer-Encoding": "chunked"}, blocks=[b"{}"])
    assert discovery._read_search("FastAPI") == b"{}"
    method, path, headers = state["request"]
    assert method == "GET" and path.startswith("/search/repositories?q=FastAPI")
    assert "Authorization" not in headers and headers["Accept-Encoding"] == "identity"
    assert state["closed"] and state["response_closed"] and state["timer_cancelled"]


@pytest.mark.parametrize(
    "status,headers,blocks,code",
    [
        (429, {}, [], "learning_search_rate_limited"),
        (302, {}, [], "learning_search_unavailable"),
        (200, {"Content-Type": "text/html"}, [], "learning_search_invalid_response"),
        (
            200,
            {"Content-Length": "3", "Transfer-Encoding": "chunked"},
            [],
            "learning_search_invalid_response",
        ),
        (200, {"Content-Encoding": "gzip"}, [], "learning_search_invalid_response"),
        (200, {"Content-Length": "999999"}, [], "learning_search_invalid_response"),
        (200, {"Content-Length": "3"}, [b"{}"], "learning_search_invalid_response"),
        (200, {}, [b"x" * 512001], "learning_search_invalid_response"),
    ],
)
def test_transport_rejects_bad_status_and_bodies(monkeypatch, status, headers, blocks, code):
    state = install_transport(monkeypatch, status=status, headers=headers, blocks=blocks)
    with pytest.raises(discovery.LearningDiscoveryError, match=code):
        discovery._read_search("Python")
    assert state["closed"] and state["response_closed"] and state["timer_cancelled"]
