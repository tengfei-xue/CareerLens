from __future__ import annotations

import asyncio
import http.client
import json
import re
import socket
import ssl
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit

from cr_core.role_import import (
    MAX_RESPONSE_BYTES,
    USER_AGENT,
    RoleImportError,
    _read_robots,
    _robots_allows,
    _validate_url,
)
from cr_core.sources.jobs.model import DiscoveryBatch, JobRecord, JobStatus

NOWPICK_SITEMAP_URL = "https://www.nowcoder.com/sitemap/nowpick/sitemap.xml"
DETAIL_URL = "https://www.nowcoder.com/jobs/detail/{job_id}"
MAX_SITEMAP_PAGES = 5
MAX_LISTINGS = 5000
MAX_RESULTS = 100
MAX_DETAIL_REQUESTS = 600
MAX_DISCOVERY_SECONDS = 1100
REQUEST_TIMEOUT_SECONDS = 15
DETAIL_INTERVAL_SECONDS = 1.0
DETAIL_RETRY_BACKOFF_SECONDS = 1.5
DETAIL_CONCURRENCY = 3
_STATE_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*")
_DETAIL_PATH_RE = re.compile(r"/jobs/detail/([1-9][0-9]{0,11})\Z")
_SITEMAP_PATH_RE = re.compile(r"/nowpick/sitemap[0-9]{1,4}\.xml\Z")
_CITY_SPLIT_RE = re.compile(r"[、，,/／;；|｜]")

Fetcher = Callable[[str], Awaitable[str]]


class PlatformUnavailable(RuntimeError):
    def __init__(self, reason: str = "platform_unavailable"):
        self.reason = reason
        super().__init__(reason)


def _direction_patterns(query: str) -> list[list[re.Pattern[str]]]:
    directions = []
    for direction in re.split(r"[/／、;；|｜]", query.casefold()):
        terms = []
        for token in direction.split():
            # CJK job titles run words together ("Java后端工程师"); split latin
            # skills from CJK phrases and drop generic role suffixes so
            # "后端开发工程师" still matches the direction term "后端".
            for part in re.findall(r"[a-z0-9+#.]+|[\u4e00-\u9fff]+|\S", token):
                if part.isascii():
                    terms.append(part)
                    continue
                pieces = [
                    piece
                    for piece in re.split(
                        r"开发岗|工程师|岗位|方向|管培生|实习生|专家|架构师|开发", part
                    )
                    if len(piece) >= 2
                ]
                terms.extend(pieces)
        # "AI" is too broad to stand alone once the direction carries a more
        # specific term: "AI Agent开发" must not match every AI-adjacent role.
        if len(terms) > 1:
            terms = [term for term in terms if term != "ai"]
        if terms:
            directions.append(
                [
                    re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")
                    if term.isascii() and term.isalnum()
                    else re.compile(re.escape(term))
                    for term in terms
                ]
            )
    return directions


def matches_job_search(
    title: str,
    career: str | None,
    city: str,
    query: str,
    city_filter: str | None,
) -> bool:
    """Apply the same direction and city rules to stored and freshly fetched jobs."""

    identity = f"{title}\n{career or ''}".casefold()
    if not any(
        any(term.search(identity) for term in direction) for direction in _direction_patterns(query)
    ):
        return False
    city_keys = (
        {part.strip().casefold() for part in _CITY_SPLIT_RE.split(city_filter) if part.strip()}
        if isinstance(city_filter, str)
        else set()
    )
    if not city_keys:
        return True
    return bool(city_keys.intersection(value.strip().casefold() for value in city.split("/")))


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip += 1
        elif not self._skip and tag in {"br", "p", "div", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1
        elif not self._skip and tag in {"p", "div", "li"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _plain_text(value: object, maximum: int = 12000) -> str | None:
    if not isinstance(value, str):
        return None
    parser = _TextParser()
    try:
        parser.feed(value)
        parser.close()
    except (ValueError, RecursionError):
        return None
    text = "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
    if (
        not text
        or len(text) > maximum
        or any(ord(char) == 0 or 0xD800 <= ord(char) <= 0xDFFF for char in text)
    ):
        return None
    return text


def _valid_nowcoder_url(url: str) -> tuple[str, int] | None:
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "www.nowcoder.com"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or parsed.fragment
            or parsed.netloc != "www.nowcoder.com"
        ):
            return None
        detail = _DETAIL_PATH_RE.fullmatch(parsed.path)
        if detail:
            if parsed.query not in {"", "urlSource=sitemap"}:
                return None
            return "detail", int(detail.group(1))
        if parsed.query:
            return None
        if _SITEMAP_PATH_RE.fullmatch(parsed.path) or parsed.path == "/sitemap/nowpick/sitemap.xml":
            return "sitemap", 0
    except ValueError:
        return None
    return None


def _sitemap_targets(document: str) -> tuple[list[str], list[int]]:
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", document, re.IGNORECASE):
        raise PlatformUnavailable("invalid_sitemap")
    try:
        root = ET.fromstring(document)
    except (ET.ParseError, RecursionError, ValueError):
        raise PlatformUnavailable("invalid_sitemap") from None
    local_root = root.tag.rsplit("}", 1)[-1]
    if local_root not in {"urlset", "sitemapindex"}:
        raise PlatformUnavailable("invalid_sitemap")
    sitemap_urls: list[str] = []
    job_ids: list[int] = []
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] != "loc" or not node.text:
            continue
        target = node.text.strip()
        valid = _valid_nowcoder_url(target)
        if valid is None:
            continue
        kind, identifier = valid
        if kind == "detail":
            job_ids.append(identifier)
        else:
            sitemap_urls.append(target)
    return sitemap_urls, job_ids


def _embedded_state(html: str) -> dict | None:
    match = _STATE_RE.search(html)
    if match is None:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(html, match.end())
    except (json.JSONDecodeError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _salary(detail: dict) -> str | None:
    shown = _plain_text(detail.get("salaryShow"), 120)
    if shown:
        compact = re.sub(r"\s+", "", shown)
        if not re.fullmatch(r"0(?:\.0+)?[-~～]9999999(?:\.0+)?(?:[kK])?", compact):
            return shown
    low, high = detail.get("salaryMin"), detail.get("salaryMax")
    if (
        type(low) not in {int, float}
        or type(high) not in {int, float}
        or low < 0
        or high < low
        or (low == 0 and high == 9999999)
        or high >= 9999999
    ):
        return None
    months = detail.get("salaryMonth")
    suffix = f" x{months}" if type(months) is int and 1 <= months <= 36 else ""
    return f"{low:g}-{high:g}K{suffix}"


def parse_nowcoder_detail(
    html: str,
    job_id: int,
    fetched_at: datetime | None = None,
) -> JobRecord | None:
    state = _embedded_state(html)
    store = state.get("store") if isinstance(state, dict) else None
    job_detail = store.get("jobDetail") if isinstance(store, dict) else None
    detail = job_detail.get("detail") if isinstance(job_detail, dict) else None
    if not isinstance(detail, dict) or type(detail.get("id")) is not int or detail["id"] != job_id:
        return None

    title = _plain_text(detail.get("jobName"), 120)
    company = _plain_text(detail.get("companyName"), 120)
    if not company:
        title_tag = re.search(r"<title>(.*?)_牛客网</title>", html, re.IGNORECASE | re.DOTALL)
        if title_tag:
            company = _plain_text(title_tag.group(1).rsplit("_", 1)[-1].replace("校招", ""), 120)
    ext = detail.get("ext")
    if isinstance(ext, str):
        try:
            ext = json.loads(ext)
        except (json.JSONDecodeError, RecursionError):
            ext = None
    if not isinstance(ext, dict):
        return None
    requirements = _plain_text(ext.get("requirements"))
    duties = _plain_text(ext.get("infos"))
    if not title or not company or not requirements or not duties:
        return None

    raw_cities = detail.get("jobCityList")
    if not isinstance(raw_cities, list):
        raw_cities = [detail.get("jobCity")]
    cities = [_plain_text(city, 120) for city in raw_cities]
    cities = [city for city in cities if city]
    career = _plain_text(detail.get("careerJobName"), 120)
    end_ms = detail.get("deliverEnd")
    try:
        deliver_end = (
            datetime.fromtimestamp(end_ms / 1000, UTC)
            if type(end_ms) is int and end_ms > 0
            else None
        )
    except (OverflowError, OSError, ValueError):
        return None
    now = fetched_at or datetime.now(UTC)
    if now.tzinfo is None:
        return None
    status = (
        JobStatus.UNKNOWN
        if deliver_end is None
        else (JobStatus.ACTIVE if deliver_end > now else JobStatus.EXPIRED)
    )
    return JobRecord(
        platform="nowcoder",
        platform_job_id=job_id,
        title=title,
        company=company,
        city="/".join(cities),
        salary=_salary(detail),
        requirements=requirements,
        duties=duties,
        career=career,
        source_url=DETAIL_URL.format(job_id=job_id),
        fetched_at=now.astimezone(UTC),
        deliver_end=deliver_end,
        status=status,
    )


def _fetch_public_document(url: str) -> str:
    allowed = _valid_nowcoder_url(url)
    if allowed is None:
        raise PlatformUnavailable("unsupported_source_url")
    try:
        host, address, target = _validate_url(url)
        robots = _read_robots(host, address)
        if not _robots_allows(robots, USER_AGENT, target):
            raise PlatformUnavailable("robots_disallowed")
        connection = http.client.HTTPSConnection(host, timeout=REQUEST_TIMEOUT_SECONDS)
        raw_socket = socket.create_connection((address, 443), timeout=REQUEST_TIMEOUT_SECONDS)
        response = None
        try:
            tls_socket = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=host)
            connection.sock = tls_socket
            tls_socket.settimeout(REQUEST_TIMEOUT_SECONDS)
            connection.request(
                "GET",
                target,
                headers={
                    "Accept": "application/xml, text/xml, text/html",
                    "Accept-Encoding": "identity",
                    "User-Agent": USER_AGENT,
                },
            )
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise PlatformUnavailable("redirect_denied")
            if response.status in {404, 410} and allowed[0] == "detail":
                return ""
            if response.status != 200:
                raise PlatformUnavailable("source_unavailable")
            if response.getheader("Transfer-Encoding") is not None:
                raise PlatformUnavailable("unsupported_transfer_encoding")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise PlatformUnavailable("unsupported_content_encoding")
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            accepted = {"text/html"} if allowed[0] == "detail" else {"application/xml", "text/xml"}
            if content_type not in accepted:
                raise PlatformUnavailable("invalid_content_type")
            size = response.getheader("Content-Length")
            if size is not None and (
                not re.fullmatch(r"[0-9]{1,12}", size) or int(size) > MAX_RESPONSE_BYTES
            ):
                raise PlatformUnavailable("response_too_large")
            body = bytearray()
            deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PlatformUnavailable("source_timeout")
                tls_socket.settimeout(min(REQUEST_TIMEOUT_SECONDS, remaining))
                chunk = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - len(body)))
                if time.monotonic() > deadline:
                    raise PlatformUnavailable("source_timeout")
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise PlatformUnavailable("response_too_large")
                if not chunk or response.isclosed():
                    break
            if size is not None and len(body) != int(size):
                raise PlatformUnavailable("source_unavailable")
            return bytes(body).decode("utf-8", errors="strict")
        finally:
            if response is not None:
                response.close()
            connection.close()
            raw_socket.close()
    except PlatformUnavailable:
        raise
    except RoleImportError as exc:
        raise PlatformUnavailable(exc.code) from None
    except (
        TimeoutError,
        socket.timeout,
        ssl.SSLError,
        OSError,
        http.client.HTTPException,
        UnicodeError,
    ):
        raise PlatformUnavailable("source_unavailable") from None


class NowcoderJobAdapter:
    def __init__(self, fetcher: Fetcher | None = None, *, concurrency: int | None = None):
        self._fetcher = fetcher
        if concurrency is not None and (
            type(concurrency) is not int or not 1 <= concurrency <= 8
        ):
            raise ValueError("invalid discovery concurrency")
        self._concurrency = concurrency

    async def _fetch(self, url: str) -> str:
        if self._fetcher is not None:
            return await self._fetcher(url)
        return await asyncio.to_thread(_fetch_public_document, url)

    async def _fetch_with_retry(self, url: str, *, detail: bool = False) -> str:
        for attempt in range(2):
            try:
                return await self._fetch(url)
            except (PlatformUnavailable, OSError, TimeoutError):
                if attempt:
                    raise PlatformUnavailable() from None
                if detail:
                    await asyncio.sleep(DETAIL_RETRY_BACKOFF_SECONDS)
        raise PlatformUnavailable()

    async def _job_ids(self) -> list[int]:
        pending = [NOWPICK_SITEMAP_URL]
        seen_sitemaps: set[str] = set()
        seen_jobs: set[int] = set()
        ordered_jobs: list[int] = []
        while (
            pending and len(seen_sitemaps) < MAX_SITEMAP_PAGES and len(ordered_jobs) < MAX_LISTINGS
        ):
            url = pending.pop(0)
            if url in seen_sitemaps:
                continue
            seen_sitemaps.add(url)
            document = await self._fetch_with_retry(url)
            sitemap_urls, job_ids = _sitemap_targets(document)
            pending.extend(target for target in sitemap_urls if target not in seen_sitemaps)
            for job_id in job_ids:
                if job_id not in seen_jobs:
                    seen_jobs.add(job_id)
                    ordered_jobs.append(job_id)
        if not seen_sitemaps or not ordered_jobs:
            raise PlatformUnavailable("empty_sitemap")
        return ordered_jobs[:MAX_LISTINGS]

    async def discover(
        self,
        query: str,
        city: str | None,
        limit: int,
        *,
        progress: Callable[[int, int], None] | None = None,
        skip_job_ids: set[int] | None = None,
    ) -> DiscoveryBatch:
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 120
            or type(limit) is not int
            or not 1 <= limit <= MAX_RESULTS
            or (city is not None and (not isinstance(city, str) or len(city) > 120))
        ):
            raise ValueError("invalid discovery query")
        job_ids = await self._job_ids()
        if skip_job_ids:
            job_ids = [job_id for job_id in job_ids if job_id not in skip_job_ids]
        records: list[JobRecord] = []
        scanned = 0
        skipped = 0
        started_at = time.monotonic()
        stop = asyncio.Event()
        queue: asyncio.Queue[int] = asyncio.Queue()
        for job_id in job_ids:
            queue.put_nowait(job_id)
        concurrency = self._concurrency or (
            DETAIL_CONCURRENCY if self._fetcher is None else 1
        )
        pace_lock = asyncio.Lock()
        count_lock = asyncio.Lock()
        next_request_at = 0.0

        async def pace() -> None:
            nonlocal next_request_at
            async with pace_lock:
                now = time.monotonic()
                wait = max(0.0, next_request_at - now)
                next_request_at = max(now, next_request_at) + DETAIL_INTERVAL_SECONDS
            if wait:
                await asyncio.sleep(wait)

        async def worker() -> None:
            nonlocal scanned, skipped
            while not stop.is_set():
                if (
                    len(records) >= limit
                    or scanned >= MAX_DETAIL_REQUESTS
                    or time.monotonic() - started_at >= MAX_DISCOVERY_SECONDS
                ):
                    stop.set()
                    return
                try:
                    job_id = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                await pace()
                if stop.is_set():
                    return
                url = DETAIL_URL.format(job_id=job_id)
                try:
                    html = await self._fetch_with_retry(url, detail=True)
                except PlatformUnavailable:
                    async with count_lock:
                        scanned += 1
                        skipped += 1
                        if progress is not None:
                            progress(scanned, skipped)
                    continue
                record = parse_nowcoder_detail(html, job_id)
                async with count_lock:
                    scanned += 1
                    if (
                        record is None
                        or record.status is JobStatus.EXPIRED
                        or not matches_job_search(
                            record.title, record.career, record.city, query, city
                        )
                    ):
                        skipped += 1
                    elif len(records) < limit:
                        # 岗位名称与职类决定是否相关；JD 正文几乎都会提到 Java 等通用技能，
                        # 不能作为"算法工程师""AI 应用开发"进入 Java 后端结果集的理由。
                        records.append(record)
                    if progress is not None:
                        progress(scanned, skipped)

        await asyncio.gather(*(worker() for _ in range(concurrency)))
        return DiscoveryBatch(
            tuple(records),
            scanned,
            skipped,
            stop.is_set() and scanned < len(job_ids) and len(records) < limit,
        )
