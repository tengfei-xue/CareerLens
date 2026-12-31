"""External data uses explicit fixtures; live provider acceptance is separate."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from cr_core import role_discovery as discovery


def job(**changes):
    return {
        "id": 123,
        "url": "https://jobicy.com/jobs/123-backend-engineer",
        "jobTitle": "Backend Engineer",
        "companyName": "Test Company",
        "jobGeo": "Europe",
        "jobDescription": "<p>Python development</p><script>evil()</script>",
        "pubDate": "2026-11-16T12:00:00+00:00",
        **changes,
    }


def envelope(*rows):
    return json.dumps({"success": True, "statusCode": 200, "jobs": list(rows)}).encode()


def profile(**changes):
    return {
        "revision": 2,
        "content_sha256": "a" * 64,
        "content": {"basics": {"target": "Python 后端工程师", "summary": "Python development"}},
        **changes,
    }


def test_listing_keeps_attribution_identity_and_strips_active_html():
    rows = discovery.parse_jobicy(envelope(job(), job()))
    assert len(rows) == 1
    assert rows[0]["description"] == "Python development"
    assert rows[0]["source_url"] == job()["url"]
    assert rows[0]["published_at"] == job()["pubDate"]
    assert rows[0]["location"] == "Europe"
    digest = discovery.candidate_digest(rows[0])
    assert digest == discovery.candidate_digest(dict(reversed(list(rows[0].items()))))
    for key in ("title", "company", "location", "description", "source_url"):
        assert discovery.candidate_digest({**rows[0], key: "changed"}) != digest


def test_save_candidate_is_resolved_from_validated_feed(monkeypatch):
    async def fetch():
        return envelope(job())

    monkeypatch.setattr(discovery, "_fetch_jobicy", fetch)

    async def scenario():
        provider = discovery.JobicyDiscovery()
        candidate = await provider.candidate("123")
        assert candidate["source_url"] == job()["url"]
        result = await provider.discover(profile())
        assert candidate["fetched_at"] == result["checked_at"]
        assert candidate["provider"] == "jobicy"
        assert candidate["availability"] == "listed_at_fetch"
        assert discovery.candidate_digest(candidate) == result["items"][0]["candidate_sha256"]
        assert discovery.candidate_digest(
            {**candidate, "fetched_at": "2000-01-01T00:00:00Z"}
        ) != discovery.candidate_digest(candidate)
        candidate["title"] = "client changed"
        assert (await provider.candidate("123"))["title"] == "Backend Engineer"
        for value in ("0", "124", "../123"):
            with pytest.raises(discovery.RoleDiscoveryError, match="candidate_not_found"):
                await provider.candidate(value)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "changes",
    [
        {"id": True},
        {"url": "https://jobicy.com.evil/jobs/123-backend-engineer"},
        {"url": "https://jobicy.com/jobs/123-backend-engineer?token=private"},
        {"url": "javascript:alert(1)"},
        {"jobTitle": 42},
        {"companyName": "<script>only()</script>"},
        {"pubDate": "2026-11-16"},
        {"jobTitle": "bad\x00title"},
        {"jobDescription": "bad\ud800description"},
    ],
)
def test_invalid_metadata_never_becomes_a_candidate(changes):
    with pytest.raises(discovery.RoleDiscoveryError, match="invalid_response"):
        discovery.parse_jobicy(envelope(job(**changes)))


def test_incomplete_overlong_description_is_not_truncated_into_a_valid_jd():
    assert discovery.parse_jobicy(envelope(job(jobDescription="x" * 12001))) == []
    for body in [b"[]", b"null", b"{", envelope(*[job()] * 101), b"x" * (discovery.MAX_BYTES + 1)]:
        with pytest.raises(discovery.RoleDiscoveryError, match="invalid_response"):
            discovery.parse_jobicy(body)


def test_profile_comparison_is_local_and_cache_never_contains_private_results(monkeypatch):
    calls = []

    async def fetch():
        calls.append(True)
        return envelope(
            job(),
            job(id=124, url="https://jobicy.com/jobs/124-frontend", jobTitle="Frontend Engineer"),
        )

    monkeypatch.setattr(discovery, "_fetch_jobicy", fetch)

    async def scenario():
        provider = discovery.JobicyDiscovery()
        first, second = await asyncio.gather(
            provider.discover(profile()),
            provider.discover(
                profile(
                    revision=3,
                    content_sha256="b" * 64,
                    content={"basics": {"target": "后端", "summary": "Rust systems"}},
                )
            ),
        )
        assert calls == [True]
        assert len(first["items"]) == 1
        assert first["scope"] == "international_remote_engineering" and first["partial"]
        assert first["items"][0]["recommendation_reasons"] == ["后端"]
        assert first["items"][0]["comparison"]["summary"]["related_background_count"] == 1
        assert second["items"][0]["comparison"]["summary"]["not_mentioned_count"] == 1
        assert first["items"][0]["comparison"]["profile_sha256"] == "a" * 64
        assert second["items"][0]["comparison"]["profile_sha256"] == "b" * 64
        assert "comparison" not in provider._jobs[0]
        assert first["checked_at"] == second["checked_at"]

    asyncio.run(scenario())


def test_missing_or_unsupported_target_has_no_network_side_effect(monkeypatch):
    async def forbidden():
        pytest.fail("network was reached")

    monkeypatch.setattr(discovery, "_fetch_jobicy", forbidden)

    async def scenario():
        provider = discovery.JobicyDiscovery()
        for value in [{"content": None}, {"content": {"basics": {"target": "艺术策展"}}}]:
            with pytest.raises(discovery.RoleDiscoveryError, match="target_"):
                await provider.discover(value)

    asyncio.run(scenario())


@pytest.mark.parametrize("code", ["unavailable", "invalid_response", "rate_limited"])
def test_failed_fetch_is_cooled_down_and_expired_cache_is_not_silently_reused(monkeypatch, code):
    clock = [0]
    calls = []

    async def fetch():
        calls.append(True)
        if len(calls) > 1:
            raise discovery.RoleDiscoveryError("role_discovery_" + code)
        return envelope(job())

    monkeypatch.setattr(discovery, "_fetch_jobicy", fetch)
    monkeypatch.setattr(discovery, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    async def scenario():
        provider = discovery.JobicyDiscovery()
        await provider.feed()
        clock[0] = 3601
        with pytest.raises(discovery.RoleDiscoveryError, match=code):
            await provider.feed()
        with pytest.raises(discovery.RoleDiscoveryError, match=code):
            await provider.feed()
        assert len(calls) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status,headers,body,code",
    [
        (200, {"Content-Type": "application/json"}, envelope(job()), None),
        (302, {}, b"", "unavailable"),
        (429, {}, b"", "rate_limited"),
        (200, {"Content-Type": "text/html"}, b"", "invalid_response"),
        (
            200,
            {"Content-Type": "application/json", "Content-Encoding": "gzip"},
            b"",
            "invalid_response",
        ),
        (
            200,
            {"Content-Type": "application/json"},
            b"x" * (discovery.MAX_BYTES + 1),
            "invalid_response",
        ),
    ],
    ids=["success", "redirect", "rate-limit", "html", "compression", "oversized"],
)
def test_fixed_public_http_transport_has_no_profile_or_credentials(
    monkeypatch, status, headers, body, code
):
    original = httpx.AsyncClient

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield body

    def handler(request):
        assert str(request.url) == "https://jobicy.com/api/jobs?count=100&industry=engineering"
        assert not request.content
        assert "authorization" not in request.headers and "cookie" not in request.headers
        return httpx.Response(status, headers=headers, stream=Stream())

    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(discovery.httpx, "AsyncClient", client)
    if code:
        with pytest.raises(discovery.RoleDiscoveryError, match=code):
            asyncio.run(discovery._fetch_jobicy())
    else:
        assert asyncio.run(discovery._fetch_jobicy()) == body
