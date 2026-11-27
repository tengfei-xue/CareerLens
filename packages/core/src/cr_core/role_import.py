from __future__ import annotations

import http.client
import json
import re
import socket
import ssl
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit

from cr_core.sources.acquire import resolve_public_addresses
from cr_core.sources.snapshot import SourceError

ALLOWED_HOSTS = frozenset({"www.nowcoder.com", "nowcoder.com"})
MAX_RESPONSE_BYTES = 1_000_000
MAX_ROBOTS_BYTES = 512_000
USER_AGENT = "CR-PersonalAgent/0.1"
ROBOTS_CACHE_SECONDS = 3600
_robots_cache: dict[str, tuple[float, str]] = {}


class RoleImportError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class _JobPageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.text_parts: list[str] = []
        self._skip_depth = 0
        self._json_ld = False
        self._script_parts: list[str] = []
        self.documents: list[object] = []
        self.fields: dict[str, list[str]] = {}
        self._stack: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        if tag == "meta":
            key = (values.get("property") or values.get("name") or "").lower()
            if key and values.get("content"):
                self.meta[key] = values["content"].strip()
        if tag == "script":
            self._json_ld = values.get("type", "").lower() == "application/ld+json"
            self._script_parts = []
        if tag in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
        if self._skip_depth:
            return
        classes = set(values.get("class", "").split())
        field = next(
            (
                name
                for name, css in (
                    ("title", "job-name"),
                    ("description", "job-sec-text"),
                    ("company", "company-name"),
                    ("location", "job-location"),
                )
                if css in classes
            ),
            None,
        )
        if tag not in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }:
            self._stack.append((tag, field))
        if tag in {"p", "div", "li", "br"}:
            self._append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._json_ld:
            try:
                self.documents.append(json.loads("".join(self._script_parts)))
            except (ValueError, RecursionError):
                pass  # Malformed structured data does not become a job preview.
            self._json_ld = False
        if tag in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag in {"p", "div", "li"}:
            self._append("\n")
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break

    def _append(self, text: str) -> None:
        self.text_parts.append(text)
        for field in {field for _, field in self._stack if field}:
            self.fields.setdefault(field, []).append(text)

    def handle_data(self, data: str) -> None:
        if self._json_ld:
            self._script_parts.append(data)
        value = re.sub(r"[^\S\n]+", " ", data).strip(" \t\r")
        if not value:
            return
        if not self._skip_depth:
            self._append(value + " ")


def _plain_text(value: str) -> str:
    parser = _JobPageParser()
    parser.feed(value)
    return "\n".join(
        line.strip() for line in "".join(parser.text_parts).splitlines() if line.strip()
    )


def _job_postings(documents: list[object]) -> list[dict]:
    queue = list(documents)
    jobs = []
    while queue:
        value = queue.pop()
        if isinstance(value, list):
            queue.extend(value)
        elif isinstance(value, dict):
            kind = value.get("@type", [])
            if kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind:
                jobs.append(value)
            graph = value.get("@graph")
            if isinstance(graph, list):
                queue.extend(graph)
    return jobs


def _extract_job(html: str) -> dict[str, str | None]:
    parser = _JobPageParser()
    parser.feed(html)
    jobs = _job_postings(parser.documents)
    if len(jobs) > 1:
        raise RoleImportError("multiple_jobs_found")
    if jobs:
        job = jobs[0]
        title, description = job.get("title"), job.get("description")
        company = job.get("hiringOrganization")
        company = company.get("name") if isinstance(company, dict) else None
        location = job.get("jobLocation")
        if isinstance(location, list):
            location = location[0] if len(location) == 1 else None
        address = location.get("address") if isinstance(location, dict) else None
        location = address.get("addressLocality") if isinstance(address, dict) else None
    else:
        title = "".join(parser.fields.get("title", [])) or parser.meta.get("job:title")
        description = "".join(parser.fields.get("description", [])) or parser.meta.get(
            "job:description"
        )
        company = "".join(parser.fields.get("company", [])) or parser.meta.get("job:company")
        location = "".join(parser.fields.get("location", [])) or parser.meta.get("job:location")
    if not isinstance(title, str) or not isinstance(description, str):
        raise RoleImportError("job_details_not_found")
    title, description = _plain_text(title), _plain_text(description)
    if not title or not description:
        raise RoleImportError("job_details_not_found")
    if len(title) > 120 or len(description) > 12000:
        raise RoleImportError("job_details_too_long")
    return {
        "title": title,
        "company": _plain_text(company)[:120]
        if isinstance(company, str) and company.strip()
        else None,
        "location": _plain_text(location)[:120]
        if isinstance(location, str) and location.strip()
        else None,
        "description": description,
    }


def _validate_url(url: str) -> tuple[str, str, str]:
    if not url.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise RoleImportError("invalid_url")
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError as exc:
        raise RoleImportError("invalid_url") from exc
    if (
        parsed.scheme != "https"
        or host not in ALLOWED_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.netloc != host
        or port is not None
        or parsed.fragment
        or not parsed.path.startswith("/")
        or len(url) > 2048
    ):
        raise RoleImportError("unsupported_url")
    try:
        addresses = resolve_public_addresses(host)
    except SourceError as exc:
        code = "host_unavailable" if exc.code == "dns_failure" else "unsafe_address"
        raise RoleImportError(code) from exc
    if not addresses:
        raise RoleImportError("host_unavailable")
    return host, addresses[0], parsed.path + (("?" + parsed.query) if parsed.query else "")


def _robots_groups(document: str):
    groups = []
    agents = []
    rules = []
    has_rules = False
    for raw in document.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        name, value = (part.strip() for part in line.split(":", 1))
        name = name.lower()
        if name == "user-agent" and value:
            if has_rules:
                groups.append((agents, rules))
                agents, rules, has_rules = [], [], False
            agents.append(value.lower())
        elif name in {"allow", "disallow"} and agents:
            has_rules = True
            if value:
                rules.append((name == "allow", value))
    if agents:
        groups.append((agents, rules))
    return groups


def _robots_allows(document: str, user_agent: str, target: str) -> bool:
    agent = user_agent.split("/", 1)[0].lower()
    groups = _robots_groups(document)
    matching = [
        (len(name), rules)
        for names, rules in groups
        for name in names
        if name == "*" or name in agent
    ]
    if not matching:
        return True
    specificity = max(score for score, _ in matching)
    candidates = []
    for score, rules in matching:
        if score != specificity:
            continue
        for allowed, pattern in rules:
            terminal = pattern.endswith("$")
            expression = "^" + re.escape(pattern[:-1] if terminal else pattern).replace(r"\*", ".*")
            expression += "$" if terminal else ".*"
            if re.match(expression, target):
                rule_specificity = len(pattern.rstrip("$")) - pattern.count("*")
                candidates.append((rule_specificity, allowed))
    if not candidates:
        return True
    longest = max(score for score, _ in candidates)
    return any(allowed for score, allowed in candidates if score == longest)


def _read_robots(host: str, address: str) -> str:
    cached = _robots_cache.get(host)
    now = time.monotonic()
    if cached and now - cached[0] < ROBOTS_CACHE_SECONDS:
        return cached[1]
    connection = http.client.HTTPSConnection(host, timeout=5)
    raw_socket = socket.create_connection((address, 443), timeout=5)
    response = None
    try:
        connection.sock = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=host)
        connection.sock.settimeout(5)
        connection.request(
            "GET",
            "/robots.txt",
            headers={
                "Accept": "text/plain",
                "Accept-Encoding": "identity",
                "User-Agent": USER_AGENT,
            },
        )
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise RoleImportError("robots_unavailable")
        if response.status in {404, 410}:
            document = ""
        elif response.status != 200:
            raise RoleImportError("robots_unavailable")
        elif (
            response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() != "text/plain"
        ):
            raise RoleImportError("robots_unavailable")
        elif response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise RoleImportError("robots_unavailable")
        else:
            size = response.getheader("Content-Length")
            if size is not None and (
                not re.fullmatch(r"[0-9]{1,12}", size) or int(size) > MAX_ROBOTS_BYTES
            ):
                raise RoleImportError("robots_unavailable")
            body = response.read(MAX_ROBOTS_BYTES + 1)
            if len(body) > MAX_ROBOTS_BYTES:
                raise RoleImportError("robots_unavailable")
            document = body.decode("utf-8", errors="strict")
        _robots_cache[host] = (time.monotonic(), document)
        return document
    except RoleImportError:
        raise
    except (UnicodeDecodeError, OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise RoleImportError("robots_unavailable") from exc
    finally:
        if response is not None:
            response.close()
        connection.close()
        raw_socket.close()


def _read_html(host: str, address: str, target: str) -> bytes:
    connection = http.client.HTTPSConnection(host, timeout=5)
    raw_socket = socket.create_connection((address, 443), timeout=5)
    response = None
    try:
        connection.sock = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=host)
        tls_socket = connection.sock
        tls_socket.settimeout(5)
        connection.request(
            "GET",
            target,
            headers={
                "Accept": "text/html",
                "Accept-Encoding": "identity",
                "User-Agent": USER_AGENT,
            },
        )
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise RoleImportError("redirect_denied")
        if response.status in {404, 410}:
            raise RoleImportError("job_unavailable")
        if response.status != 200:
            raise RoleImportError("source_unavailable")
        if response.getheader("Transfer-Encoding") is not None:
            raise RoleImportError("unsupported_transfer_encoding")
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise RoleImportError("unsupported_content_encoding")
        content_type = response.getheader("Content-Type", "").lower()
        if content_type.split(";", 1)[0].strip() != "text/html":
            raise RoleImportError("not_html")
        size = response.getheader("Content-Length")
        if size is not None and (
            not re.fullmatch(r"[0-9]{1,12}", size) or int(size) > MAX_RESPONSE_BYTES
        ):
            raise RoleImportError("response_too_large")
        body = bytearray()
        deadline = time.monotonic() + 8
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RoleImportError("source_timeout")
            tls_socket.settimeout(min(5, remaining))
            block = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - len(body)))
            if time.monotonic() > deadline:
                raise RoleImportError("source_timeout")
            body.extend(block)
            if len(body) > MAX_RESPONSE_BYTES:
                raise RoleImportError("response_too_large")
            if not block or response.isclosed():
                break
        if size is not None and len(body) != int(size):
            raise RoleImportError("source_unavailable")
        return bytes(body)
    finally:
        if response is not None:
            response.close()
        connection.close()
        raw_socket.close()


def parse_role_url(url: str) -> dict[str, str | None]:
    host, address, target = _validate_url(url)
    path, separator, query = target.partition("?")
    from cr_core.sources.jobs.nowcoder import _DETAIL_PATH_RE

    nowcoder_detail = host == "www.nowcoder.com" and _DETAIL_PATH_RE.fullmatch(path)
    if nowcoder_detail and not separator:
        target += "?urlSource=sitemap"
    try:
        if not _robots_allows(_read_robots(host, address), USER_AGENT, target):
            raise RoleImportError("robots_disallowed")
        html = _read_html(host, address, target).decode("utf-8", errors="strict")
    except RoleImportError:
        raise
    except (TimeoutError, socket.timeout) as exc:
        raise RoleImportError("source_timeout") from exc
    except ssl.SSLError as exc:
        raise RoleImportError("tls_failure") from exc
    except UnicodeDecodeError as exc:
        raise RoleImportError("invalid_encoding") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise RoleImportError("source_unavailable") from exc

    # The discovery adapter shares this module's guarded transport.
    from cr_core.sources.jobs.nowcoder import parse_nowcoder_detail

    detail = _DETAIL_PATH_RE.fullmatch(path)
    if nowcoder_detail and detail and (record := parse_nowcoder_detail(html, int(detail.group(1)))):
        description = f"岗位职责\n{record.duties}\n\n任职要求\n{record.requirements}"
        if len(description) > 12000:
            raise RoleImportError("job_details_too_long")
        return {
            "title": record.title,
            "company": record.company,
            "location": record.city[:120] or None,
            "description": description,
        }
    return _extract_job(html)
