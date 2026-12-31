from __future__ import annotations

import json
import ssl
from pathlib import Path

import pytest
from cr_core import role_import
from cr_core.role_import import (
    RoleImportError,
    _extract_job,
    _read_html,
    _validate_url,
    parse_role_url,
)
from cr_core.sources.snapshot import SourceError


@pytest.mark.parametrize(
    "url",
    [
        "https://www.zhipin.com/job_detail/123.html",
        "http://www.nowcoder.com/jobs/detail/123",
        "https://evil.example/?next=www.zhipin.com",
        "https://user:secret@www.zhipin.com/job_detail/123",
        "https://www.zhipin.com:444/jobs/1",
        "https://www.zhipin.com.evil.example/job_detail/123",
        "https://www.zhipin.com/jobs/1#fragment",
        "https://www.zhipin.com/\r\nHost:evil.example",
        "https://www.zhipin.com/岗位",
    ],
)
def test_invalid_urls_never_resolve_dns(monkeypatch, url):
    def forbidden(*_args):
        pytest.fail("invalid URL reached DNS")

    monkeypatch.setattr(role_import, "resolve_public_addresses", forbidden)
    with pytest.raises(RoleImportError):
        _validate_url(url)


def test_supported_url_retains_query_and_pins_address(monkeypatch):
    monkeypatch.setattr(role_import, "resolve_public_addresses", lambda _host: ("8.8.8.8",))
    assert _validate_url("https://www.nowcoder.com/jobs/detail/123?from=search") == (
        "www.nowcoder.com",
        "8.8.8.8",
        "/jobs/detail/123?from=search",
    )


@pytest.mark.parametrize(
    "robots,target,allowed",
    [
        ("User-agent: *\nDisallow: /search\n", "/jobs/1", True),
        ("User-agent: *\nDisallow: /search\n", "/search?q=engineer", False),
        ("User-agent: *\nDisallow: /*?from=*\n", "/job_detail/1?from=search", False),
        ("User-agent: *\nDisallow: /*?from=*\n", "/job_detail/1", True),
        ("User-agent: *\nDisallow: /\nAllow: /jobs/public\n", "/jobs/public/1", True),
    ],
)
def test_robots_matching_respects_literal_query_wildcards_and_allow_precedence(
    robots, target, allowed
):
    assert role_import._robots_allows(robots, "CR-PersonalAgent/0.1", target) is allowed


def test_parse_role_url_refuses_robots_disallowed_target_before_page_fetch(monkeypatch):
    monkeypatch.setattr(
        role_import,
        "_validate_url",
        lambda _url: ("www.zhipin.com", "8.8.8.8", "/search?query=engineer"),
    )
    monkeypatch.setattr(
        role_import,
        "_read_robots",
        lambda *_args: "User-agent: *\nDisallow: /search?query=*\n",
        raising=False,
    )
    monkeypatch.setattr(
        role_import,
        "_read_html",
        lambda *_args: pytest.fail("robots-disallowed page reached the HTTP fetch"),
    )
    with pytest.raises(RoleImportError, match="robots_disallowed"):
        parse_role_url("https://www.zhipin.com/search?query=engineer")


def test_parses_public_nowcoder_detail_from_page_state(monkeypatch):
    fixture = Path(__file__).resolve().parents[1] / "spikes/s2/fixture_detail_475531.html"
    monkeypatch.setattr(role_import, "resolve_public_addresses", lambda _host: ("8.8.8.8",))
    monkeypatch.setattr(role_import, "_read_robots", lambda *_args: "User-agent: *\nAllow: /\n")

    def fetch(host, address, target):
        assert (host, address, target) == (
            "www.nowcoder.com",
            "8.8.8.8",
            "/jobs/detail/475531?from=search",
        )
        return fixture.read_bytes()

    monkeypatch.setattr(role_import, "_read_html", fetch)
    draft = parse_role_url("https://www.nowcoder.com/jobs/detail/475531?from=search")
    assert draft["title"] == "测试开发工程师-软件方向"
    assert draft["company"] == "传音控股"
    assert draft["location"] == "重庆"
    assert "岗位职责" in draft["description"]
    assert "任职要求" in draft["description"]


def test_parses_bare_nowcoder_url_with_the_server_rendered_variant(monkeypatch):
    fixture = Path(__file__).resolve().parents[1] / "spikes/s2/fixture_detail_475531.html"
    monkeypatch.setattr(role_import, "resolve_public_addresses", lambda _host: ("8.8.8.8",))
    monkeypatch.setattr(role_import, "_read_robots", lambda *_args: "User-agent: *\nAllow: /\n")

    def fetch(_host, _address, target):
        assert target == "/jobs/detail/475531?urlSource=sitemap"
        return fixture.read_bytes()

    monkeypatch.setattr(role_import, "_read_html", fetch)
    draft = parse_role_url("https://www.nowcoder.com/jobs/detail/475531")
    assert draft["company"] == "传音控股"


def test_parse_role_url_fails_closed_when_robots_policy_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        role_import, "_validate_url", lambda _url: ("www.nowcoder.com", "8.8.8.8", "/jobs/1")
    )

    def unavailable(*_args):
        raise RoleImportError("robots_unavailable")

    monkeypatch.setattr(role_import, "_read_robots", unavailable, raising=False)
    monkeypatch.setattr(
        role_import,
        "_read_html",
        lambda *_args: pytest.fail("job page fetched without a readable robots policy"),
    )
    with pytest.raises(RoleImportError, match="robots_unavailable"):
        parse_role_url("https://www.nowcoder.com/jobs/1")


@pytest.mark.parametrize(
    "cause,expected",
    [
        ("dns_failure", "host_unavailable"),
        ("address_not_allowed", "unsafe_address"),
    ],
)
def test_dns_errors_are_safe_domain_errors(monkeypatch, cause, expected):
    def fail(_host):
        raise SourceError(cause)

    monkeypatch.setattr(role_import, "resolve_public_addresses", fail)
    with pytest.raises(RoleImportError, match=expected):
        _validate_url("https://www.nowcoder.com/jobs/1")


def test_jsonld_job_extracts_actual_company_location_and_plain_text():
    document = {
        "@graph": [
            {"@type": "WebSite", "name": "招聘平台"},
            {
                "@type": "JobPosting",
                "title": "Python 后端工程师",
                "hiringOrganization": {"@type": "Organization", "name": "招聘公司"},
                "jobLocation": {"address": {"addressLocality": "杭州"}},
                "description": "<p>开发 FastAPI 接口</p><p>维护 PostgreSQL</p><script>bad()</script>",
            },
        ]
    }
    html = '<meta property="og:site_name" content="招聘平台">' + (
        '<script type="application/ld+json">'
        + json.dumps(document).replace("</", "<\\/")
        + "</script>"
    )
    assert _extract_job(html) == {
        "title": "Python 后端工程师",
        "company": "招聘公司",
        "location": "杭州",
        "description": "开发 FastAPI 接口\n维护 PostgreSQL",
    }


def test_job_dom_extracts_complete_text_instead_of_marketing_metadata():
    html = """<meta name="description" content="宣传摘要">
        <div class="job-name"><h1>Python 工程师</h1></div>
        <a class="company-name">招聘公司</a><span class="job-location">上海</span>
        <div class="job-sec-text"><p>开发接口</p><p>维护数据库</p></div>"""
    assert _extract_job(html) == {
        "title": "Python 工程师",
        "company": "招聘公司",
        "location": "上海",
        "description": "开发接口\n维护数据库",
    }


@pytest.mark.parametrize(
    "html",
    [
        '<title>登录 - BOSS直聘</title><meta name="description" content="查找好工作"><body>登录</body>',
        "<title>首页</title><div>招聘广告</div>",
        '<script type="application/ld+json">{"@type":"JobPosting","title":"不完整"}</script>',
        '<script type="application/ld+json">invalid json</script>',
    ],
)
def test_non_job_pages_never_become_successful_previews(html):
    with pytest.raises(RoleImportError, match="job_details_not_found"):
        _extract_job(html)


def test_multiple_jobs_and_oversized_descriptions_require_manual_selection():
    job = {"@type": "JobPosting", "title": "后端", "description": "岗位要求"}
    with pytest.raises(RoleImportError, match="multiple_jobs_found"):
        _extract_job('<script type="application/ld+json">' + json.dumps([job, job]) + "</script>")
    with pytest.raises(RoleImportError, match="job_details_too_long"):
        _extract_job(
            '<div class="job-name">后端</div><div class="job-sec-text">' + "a" * 12001 + "</div>"
        )


def install_transport(monkeypatch, *, status=200, headers=None, blocks=None, handshake_error=None):
    state = {"targets": [], "closed": False, "raw_closed": False, "response_closed": False}

    class FakeSocket:
        def settimeout(self, _timeout):
            pass

        def close(self):
            state["raw_closed"] = True

    class FakeResponse:
        def __init__(self):
            self.status = status
            self.blocks = list(blocks or [])

        def getheader(self, key, default=None):
            return (headers or {"Content-Type": "text/html"}).get(key, default)

        def read1(self, _size):
            return self.blocks.pop(0) if self.blocks else b""

        def read(self, size):
            body = b"".join(self.blocks)
            self.blocks.clear()
            return body[:size]

        def isclosed(self):
            return not self.blocks

        def close(self):
            state["response_closed"] = True

    class FakeConnection:
        def __init__(self, host, timeout):
            state["host"] = host

        def request(self, method, target, headers):
            state["targets"].append((method, target, headers))

        def getresponse(self):
            response = FakeResponse()
            self.sock = None
            return response

        def close(self):
            state["closed"] = True

    class FakeSSL:
        def wrap_socket(self, sock, server_hostname):
            state["server_hostname"] = server_hostname
            if handshake_error:
                raise handshake_error
            return sock

    def connect(address, timeout):
        state["address"] = address
        return FakeSocket()

    monkeypatch.setattr(role_import.http.client, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr(role_import.socket, "create_connection", connect)
    monkeypatch.setattr(role_import.ssl, "create_default_context", FakeSSL)
    return state


def test_https_uses_numeric_address_tls_hostname_and_closes_connection(monkeypatch):
    state = install_transport(monkeypatch, blocks=[b"job page"])
    assert _read_html("www.zhipin.com", "8.8.8.8", "/jobs/1") == b"job page"
    assert state["address"] == ("8.8.8.8", 443)
    assert state["server_hostname"] == "www.zhipin.com"
    assert state["targets"][0][1] == "/jobs/1"
    assert state["closed"] and state["raw_closed"] and state["response_closed"]


def test_robots_fetch_uses_pinned_ip_and_caches_only_plain_text(monkeypatch):
    monkeypatch.setattr(role_import, "_robots_cache", {})
    state = install_transport(
        monkeypatch,
        headers={"Content-Type": "text/plain; charset=utf-8", "Content-Length": "30"},
        blocks=[b"User-agent: *\nDisallow: /search\n"],
    )
    document = role_import._read_robots("www.nowcoder.com", "8.8.8.8")
    assert document == "User-agent: *\nDisallow: /search\n"
    assert state["address"] == ("8.8.8.8", 443)
    assert state["targets"][0][1] == "/robots.txt"
    assert state["targets"][0][2]["User-Agent"] == "CR-PersonalAgent/0.1"
    assert role_import._read_robots("www.nowcoder.com", "8.8.8.8") == document
    assert len(state["targets"]) == 1


def test_robots_fetch_fails_closed_on_policy_server_error(monkeypatch):
    monkeypatch.setattr(role_import, "_robots_cache", {})
    state = install_transport(monkeypatch, status=403, headers={"Content-Type": "text/plain"})
    with pytest.raises(RoleImportError, match="robots_unavailable"):
        role_import._read_robots("www.zhipin.com", "8.8.8.8")
    assert state["targets"][0][1] == "/robots.txt"
    assert state["closed"] and state["raw_closed"] and state["response_closed"]


@pytest.mark.parametrize(
    "status,headers,blocks,error",
    [
        (302, {"Location": "https://127.0.0.1/"}, [], "redirect_denied"),
        (404, {}, [], "job_unavailable"),
        (403, {}, [], "source_unavailable"),
        (200, {"Content-Type": "application/pdf"}, [], "not_html"),
        (200, {"Transfer-Encoding": "chunked"}, [], "unsupported_transfer_encoding"),
        (200, {"Content-Encoding": "gzip"}, [], "unsupported_content_encoding"),
        (200, {"Content-Type": "text/html", "Content-Length": "1000001"}, [], "response_too_large"),
        (200, {"Content-Type": "text/html", "Content-Length": "bad"}, [], "response_too_large"),
        (200, {"Content-Type": "text/html", "Content-Length": "10"}, [b"a"], "source_unavailable"),
        (200, {"Content-Type": "text/html"}, [b"a" * 1000001], "response_too_large"),
    ],
)
def test_transport_failures_do_not_follow_redirects_or_leave_sockets_open(
    monkeypatch, status, headers, blocks, error
):
    state = install_transport(monkeypatch, status=status, headers=headers, blocks=blocks)
    with pytest.raises(RoleImportError, match=error):
        _read_html("www.zhipin.com", "8.8.8.8", "/jobs/1")
    assert len(state["targets"]) == 1
    assert state["closed"] and state["raw_closed"] and state["response_closed"]


def test_tls_failure_closes_raw_socket(monkeypatch):
    state = install_transport(monkeypatch, handshake_error=ssl.SSLError("synthetic"))
    with pytest.raises(ssl.SSLError):
        _read_html("www.zhipin.com", "8.8.8.8", "/jobs/1")
    assert state["raw_closed"] and state["closed"]


def test_body_deadline_stops_a_trickling_response(monkeypatch):
    state = install_transport(monkeypatch, blocks=[b"part", b"more"])
    times = iter([0, 1, 9])
    monkeypatch.setattr(role_import.time, "monotonic", lambda: next(times))
    with pytest.raises(RoleImportError, match="source_timeout"):
        _read_html("www.zhipin.com", "8.8.8.8", "/jobs/1")
    assert state["closed"] and state["raw_closed"]


@pytest.mark.parametrize(
    "failure,error",
    [
        (TimeoutError("synthetic"), "source_timeout"),
        (OSError("synthetic"), "source_unavailable"),
        (ssl.SSLError("synthetic"), "tls_failure"),
    ],
)
def test_parser_exposes_stable_errors_without_upstream_details(monkeypatch, failure, error):
    monkeypatch.setattr(
        role_import, "_validate_url", lambda _url: ("www.zhipin.com", "8.8.8.8", "/jobs/1")
    )
    monkeypatch.setattr(role_import, "_read_robots", lambda *_args: "")

    def fail(*_args):
        raise failure

    monkeypatch.setattr(role_import, "_read_html", fail)
    with pytest.raises(RoleImportError, match=error):
        parse_role_url("https://www.zhipin.com/jobs/1")
