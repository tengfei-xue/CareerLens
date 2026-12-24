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
from urllib.parse import urlencode, urlsplit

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
SQUARE_SEARCH_URL = "https://www.nowcoder.com/np-api/u/job/square-search"
MAX_SITEMAP_PAGES = 5
MAX_LISTINGS = 5000
MAX_RESULTS = 100
MAX_DETAIL_REQUESTS = 600
MAX_DISCOVERY_SECONDS = 1100
MAX_LISTING_PAGES = 5
MAX_LISTING_PAGE_SIZE = 50
REQUEST_TIMEOUT_SECONDS = 15
DETAIL_INTERVAL_SECONDS = 1.0
DETAIL_RETRY_BACKOFF_SECONDS = 1.5
DETAIL_CONCURRENCY = 3
_STATE_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*")
_DETAIL_PATH_RE = re.compile(r"/jobs/detail/([1-9][0-9]{0,11})\Z")
_SITEMAP_PATH_RE = re.compile(r"/nowpick/sitemap[0-9]{1,4}\.xml\Z")
_CITY_SPLIT_RE = re.compile(r"[、，,/／;；|｜]")
_EXPERIENCE_RULES = (
    (re.compile(r"10\s*年以上|十年以上"), "10年以上"),
    (re.compile(r"5\s*[-~～至]\s*10\s*年"), "5-10年"),
    (re.compile(r"3\s*[-~～至]\s*5\s*年"), "3-5年"),
    (re.compile(r"1\s*[-~～至]\s*3\s*年|一至三年"), "1-3年"),
    (re.compile(r"1\s*年以内|一年以内"), "1年以内"),
    (re.compile(r"经验不限|不限经验"), "经验不限"),
    (re.compile(r"应届"), "应届生"),
    (re.compile(r"在校生|实习"), "在校生"),
)
_EDUCATION_RULES = (
    (re.compile(r"博士"), "博士"),
    (re.compile(r"硕士|研究生"), "硕士"),
    (re.compile(r"本科|学士"), "本科"),
    (re.compile(r"大专|专科"), "大专"),
    (re.compile(r"高中"), "高中"),
    (re.compile(r"中专|中技"), "中专/中技"),
    (re.compile(r"初中"), "初中及以下"),
)
_COMPANY_SIZE_RULES = (
    (re.compile(r"10000\s*人以上|万人以上"), "10000人以上"),
    (re.compile(r"1000\s*[-~～至]\s*9999\s*人|1000\s*人以上"), "1000-9999人"),
    (re.compile(r"500\s*[-~～至]\s*999\s*人"), "500-999人"),
    (re.compile(r"100\s*[-~～至]\s*499\s*人"), "100-499人"),
    (re.compile(r"20\s*[-~～至]\s*99\s*人"), "20-99人"),
    (re.compile(r"0\s*[-~～至]\s*20\s*人|20\s*人以下"), "0-20人"),
)
_INDUSTRY_RE = re.compile(r"(?:所属|公司)?行业[：:]\s*([^\n\r，,。；;、：:]{2,16})")
_SALARY_TEXT_RE = re.compile(
    r"(?<![0-9])([0-9]+(?:\.[0-9]+)?)\s*[-~～至]\s*([0-9]+(?:\.[0-9]+)?)\s*[kK]"
    r"(?:\s*[x×]\s*([0-9]{1,2}))?",
)
_SUMMARY_SENTENCE_RE = re.compile(r"^(.{1,160}?[。！？!?；;])")

Fetcher = Callable[[str], Awaitable[str]]
ListingFetcher = Callable[[dict[str, str]], Awaitable[str]]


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


def _salary_values(detail: dict) -> tuple[int | None, int | None, int | None]:
    low, high = detail.get("salaryMin"), detail.get("salaryMax")
    if (
        type(low) in {int, float}
        and type(high) in {int, float}
        and 0 <= low <= high < 9999999
        and not (low == 0 and high == 9999999)
    ):
        low_value = int(low) if float(low).is_integer() else None
        high_value = int(high) if float(high).is_integer() else None
        months = detail.get("salaryMonth")
        months_value = months if type(months) is int and 1 <= months <= 36 else None
        return low_value, high_value, months_value
    shown = _plain_text(detail.get("salaryShow"), 120)
    match = _SALARY_TEXT_RE.search(shown or "")
    if match is None:
        return None, None, None
    low_value = float(match.group(1))
    high_value = float(match.group(2))
    if not low_value.is_integer() or not high_value.is_integer():
        return None, None, None
    months = int(match.group(3)) if match.group(3) and 1 <= int(match.group(3)) <= 36 else None
    return int(low_value), int(high_value), months


def _salary_bucket(low: int | None) -> str | None:
    if low is None:
        return None
    if low < 3:
        return "3K以下"
    if low < 5:
        return "3-5K"
    if low < 10:
        return "5-10K"
    if low < 15:
        return "10-15K"
    if low < 20:
        return "15-20K"
    if low < 30:
        return "20-30K"
    if low < 50:
        return "30-50K"
    return "50K以上"


def _salary(detail: dict) -> str | None:
    low, high, _months = _salary_values(detail)
    if detail.get("salaryType") == 1 and low is not None and high is not None:
        return f"{low:g}-{high:g}元/天"
    shown = _plain_text(detail.get("salaryShow"), 120)
    if shown:
        compact = re.sub(r"\s+", "", shown)
        if not re.fullmatch(r"0(?:\.0+)?[-~～]9999999(?:\.0+)?(?:[kK])?", compact):
            return shown
    low, high, months = _salary_values(detail)
    if low is None or high is None:
        return None
    suffix = f" x{months}" if months is not None else ""
    return f"{low:g}-{high:g}K{suffix}"


def _first_match(text: str, rules) -> str | None:
    best: tuple[int, str] | None = None
    for pattern, label in rules:
        match = pattern.search(text)
        if match is not None and (best is None or match.start() < best[0]):
            best = (match.start(), label)
    return best[1] if best is not None else None


def _job_summary(duties: str) -> str | None:
    first_line = next((line.strip() for line in duties.splitlines() if line.strip()), "")
    cleaned = re.sub(r"^[•·▪◦\-*＊–—]+\s*", "", first_line)
    cleaned = re.sub(r"^\d+[.、)）]\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    sentence = _SUMMARY_SENTENCE_RE.match(cleaned)
    if sentence is not None:
        return sentence.group(1).strip()
    return cleaned if len(cleaned) <= 160 else None


def _job_metadata(detail: dict, requirements: str, duties: str) -> dict:
    text = f"{requirements}\n{duties}"
    normalized = re.sub(r"\s+", " ", text)
    industry_match = _INDUSTRY_RE.search(text)
    daily_salary = detail.get("salaryType") == 1
    salary_min, salary_max, salary_months = _salary_values(detail)
    if daily_salary:
        salary_min, salary_max, salary_months = None, None, None

    company = detail.get("recommendInternCompany")
    company = company if isinstance(company, dict) else {}
    industries = company.get("industryTagNameList")
    structured_industry = next(
        (
            value
            for value in (industries if isinstance(industries, list) else [])
            if isinstance(value, str) and value.strip() and value.strip() != "未知"
        ),
        None,
    )
    person_scales = company.get("personScales")
    structured_size = (
        person_scales.strip()
        if isinstance(person_scales, str)
        and person_scales.strip()
        and not any(value in person_scales for value in ("未知", "暂无"))
        else None
    )
    education_by_level = {5000: "本科", 6000: "硕士"}
    structured_education = education_by_level.get(detail.get("eduLevel"))
    recruit_type = detail.get("recruitType")
    structured_experience = {1: "应届生", 2: "在校生"}.get(
        int(recruit_type)
        if isinstance(recruit_type, (int, str)) and str(recruit_type).isdigit()
        else None
    )
    return {
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_months": salary_months,
        "salary_bucket": _salary_bucket(salary_min),
        "experience": structured_experience or _first_match(normalized, _EXPERIENCE_RULES),
        "education": structured_education or _first_match(normalized, _EDUCATION_RULES),
        "industry": structured_industry
        or (industry_match.group(1).strip() if industry_match else None),
        "company_size": structured_size
        or _first_match(normalized, _COMPANY_SIZE_RULES),
        "summary": _job_summary(duties),
    }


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
        **_job_metadata(detail, requirements, duties),
    )


def _fetch_public(
    url: str,
    *,
    method: str = "GET",
    form: dict[str, str] | None = None,
    accept: str,
    content_types: set[str],
    allow_missing: bool = False,
) -> str:
    try:
        host, address, target = _validate_url(url)
        robots = _read_robots(host, address)
        if not _robots_allows(robots, USER_AGENT, target):
            raise PlatformUnavailable("robots_disallowed")
        body = urlencode(form).encode("utf-8") if form is not None else None
        headers = {
            "Accept": accept,
            "Accept-Encoding": "identity",
            "User-Agent": USER_AGENT,
        }
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection = http.client.HTTPSConnection(host, timeout=REQUEST_TIMEOUT_SECONDS)
        raw_socket = socket.create_connection((address, 443), timeout=REQUEST_TIMEOUT_SECONDS)
        response = None
        try:
            tls_socket = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=host)
            connection.sock = tls_socket
            tls_socket.settimeout(REQUEST_TIMEOUT_SECONDS)
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise PlatformUnavailable("redirect_denied")
            if response.status in {404, 410} and allow_missing:
                return ""
            if response.status != 200:
                raise PlatformUnavailable("source_unavailable")
            if response.getheader("Transfer-Encoding") is not None:
                raise PlatformUnavailable("unsupported_transfer_encoding")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise PlatformUnavailable("unsupported_content_encoding")
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type not in content_types:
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


def _fetch_public_document(url: str) -> str:
    allowed = _valid_nowcoder_url(url)
    if allowed is None:
        raise PlatformUnavailable("unsupported_source_url")
    return _fetch_public(
        url,
        accept="application/xml, text/xml, text/html",
        content_types={"text/html"} if allowed[0] == "detail" else {"application/xml", "text/xml"},
        allow_missing=allowed[0] == "detail",
    )


def _fetch_listing_page(fields: dict[str, str]) -> str:
    return _fetch_public(
        SQUARE_SEARCH_URL,
        method="POST",
        form=fields,
        accept="application/json",
        content_types={"application/json"},
    )


def _listing_record(item: object, fetched_at: datetime) -> JobRecord | None:
    wrapper = item if isinstance(item, dict) else None
    detail = wrapper.get("data") if wrapper is not None else None
    if not isinstance(detail, dict):
        return None
    job_id = detail.get("id")
    if type(job_id) is not int or not 1 <= job_id <= 999999999999:
        # The public square also lists third-party jobs with UUID identifiers and
        # app-only links. They cannot be saved or traced as Nowcoder postings.
        return None
    title = _plain_text(detail.get("jobName"), 120)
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
    company = None
    company_data = detail.get("recommendInternCompany")
    if isinstance(company_data, dict):
        company = _plain_text(company_data.get("companyName"), 120)
    if company is None:
        user = detail.get("user")
        identities = user.get("identity") if isinstance(user, dict) else None
        if isinstance(identities, list) and identities and isinstance(identities[0], dict):
            company = _plain_text(identities[0].get("companyName"), 120)
    if not title or not company or not requirements or not duties:
        return None

    raw_cities = detail.get("jobCityList")
    if not isinstance(raw_cities, list):
        raw = _plain_text(detail.get("jobCity"), 240)
        raw_cities = _CITY_SPLIT_RE.split(raw) if raw else []
    cities = [_plain_text(city, 120) for city in raw_cities]
    cities = [city for city in cities if city]
    if not cities:
        return None
    end_ms = detail.get("deliverEnd")
    try:
        deliver_end = (
            datetime.fromtimestamp(end_ms / 1000, UTC)
            if type(end_ms) is int and end_ms > 0
            else None
        )
    except (OverflowError, OSError, ValueError):
        return None
    status = (
        JobStatus.UNKNOWN
        if deliver_end is None
        else (JobStatus.ACTIVE if deliver_end > fetched_at else JobStatus.EXPIRED)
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
        career=_plain_text(detail.get("careerJobName"), 120),
        source_url=DETAIL_URL.format(job_id=job_id),
        fetched_at=fetched_at.astimezone(UTC),
        deliver_end=deliver_end,
        status=status,
        **_job_metadata(detail, requirements, duties),
    )


def _listing_page(document: str) -> tuple[list[object], int]:
    try:
        payload = json.loads(document)
    except (json.JSONDecodeError, RecursionError):
        raise PlatformUnavailable("source_unavailable") from None
    data = payload.get("data") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("code") != 0
        or not isinstance(data, dict)
        or not isinstance(data.get("datas"), list)
        or type(data.get("totalPage")) is not int
        or data["totalPage"] < 0
    ):
        raise PlatformUnavailable("source_unavailable")
    return data["datas"], max(1, data["totalPage"])


def _search_variants(query: str) -> list[tuple[str, list[str]]]:
    directions = [part.strip() for part in re.split(r"[、，,/／;；|｜]", query) if part.strip()][:4]
    result: list[tuple[str, list[str]]] = []
    generic = re.compile(r"工程师|开发岗|开发者|方向|岗位|校招|校园招聘|实习生|专家|架构师")
    for direction in directions:
        variants = [direction]
        latin = [
            token
            for token in re.findall(r"[a-z0-9+#.]{2,}", direction.casefold())
            if token not in {"ai"} or len(re.findall(r"[a-z0-9+#.]{2,}", direction.casefold())) == 1
        ]
        for token in latin:
            variants.append(token)
        core = re.sub(r"[^a-z\u4e00-\u9fff0-9+#.]+", " ", direction.casefold())
        core = generic.sub(" ", core)
        cjk = [part for part in core.split() if len(part) >= 2 and not part.isascii()]
        if cjk:
            variants.append(cjk[0] if len(cjk) == 1 else max(cjk, key=len))
        unique = []
        seen = set()
        for variant in variants:
            key = variant.casefold()
            if key not in seen and len(variant) <= 120:
                seen.add(key)
                unique.append(variant)
        result.append((direction, unique[:3]))
    return result


def requested_experience(query: str) -> str | None:
    if re.search(r"实习|在校", query):
        return "在校生"
    if re.search(r"校招|校园招聘|应届", query):
        return "应届生"
    return None


def _recruit_type(query: str) -> str:
    return "2" if requested_experience(query) == "在校生" else "1"


class NowcoderJobAdapter:
    def __init__(
        self,
        fetcher: Fetcher | None = None,
        *,
        listing_fetcher: ListingFetcher | None = None,
        concurrency: int | None = None,
    ):
        self._fetcher = fetcher
        self._listing_fetcher = listing_fetcher
        if concurrency is not None and (type(concurrency) is not int or not 1 <= concurrency <= 8):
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

    async def _fetch_listing(self, fields: dict[str, str]) -> str:
        for attempt in range(2):
            try:
                if self._listing_fetcher is not None:
                    return await self._listing_fetcher(fields)
                return await asyncio.to_thread(_fetch_listing_page, fields)
            except (PlatformUnavailable, OSError, TimeoutError):
                if attempt:
                    raise PlatformUnavailable() from None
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
        refresh_index: int = 0,
        progress: Callable[[int, int], None] | None = None,
        recorded: Callable[[JobRecord], None] | None = None,
        skip_job_ids: set[int] | None = None,
    ) -> DiscoveryBatch:
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 120
            or type(limit) is not int
            or not 1 <= limit <= MAX_RESULTS
            or (city is not None and (not isinstance(city, str) or len(city) > 120))
            or type(refresh_index) is not int
            or refresh_index < 0
        ):
            raise ValueError("invalid discovery query")
        if self._listing_fetcher is not None or self._fetcher is None:
            return await self._discover_listing(
                query,
                city,
                limit,
                refresh_index=refresh_index,
                progress=progress,
                recorded=recorded,
                skip_job_ids=skip_job_ids,
            )
        return await self._discover_sitemap(
            query,
            city,
            limit,
            progress=progress,
            recorded=recorded,
            skip_job_ids=skip_job_ids,
        )

    async def _discover_listing(
        self,
        query: str,
        city: str | None,
        limit: int,
        *,
        refresh_index: int,
        progress: Callable[[int, int], None] | None,
        recorded: Callable[[JobRecord], None] | None,
        skip_job_ids: set[int] | None,
    ) -> DiscoveryBatch:
        groups = _search_variants(query)
        recruit_type = _recruit_type(query)
        city_parts = [
            part.strip() for part in _CITY_SPLIT_RE.split(city or "") if part.strip()
        ]
        request_city = city_parts[0] if len(city_parts) == 1 else ""
        target_per_group = max(1, (limit + len(groups) - 1) // len(groups))
        # Each explicit refresh is a bounded page, not the whole matching pool.
        # Page size is capped so the next refresh can move to new postings.
        page_size = min(MAX_LISTING_PAGE_SIZE, max(1, min(target_per_group, 15)))
        fetched_at = datetime.now(UTC)
        known = skip_job_ids or set()
        evaluated: set[int] = set()
        buckets: list[list[JobRecord]] = [[] for _ in groups]
        scanned = 0
        skipped = 0
        truncated = False

        for group_index, (_direction, variants) in enumerate(groups):
            bucket = buckets[group_index]
            for variant in variants:
                if len(bucket) >= target_per_group:
                    break
                found_for_variant = False

                async def fetch_page(page: int) -> tuple[list[object], int]:
                    fields = {
                        "careerJobId": "",
                        "jobCity": request_city,
                        "page": str(page),
                        "query": variant,
                        "random": "false",
                        "recommend": "false",
                        "recruitType": recruit_type,
                        "salaryType": "2",
                        "pageSize": str(page_size),
                        "requestFrom": "1",
                        "order": "0",
                        "pageSource": "5001",
                    }
                    return _listing_page(await self._fetch_listing(fields))

                first_items, total_page = await fetch_page(1)
                usable_pages = max(1, min(total_page, MAX_LISTING_PAGES))
                selected_page = refresh_index % usable_pages + 1
                items = first_items if selected_page == 1 else (await fetch_page(selected_page))[0]
                if total_page > usable_pages:
                    truncated = True
                for item in items:
                    record = _listing_record(item, fetched_at)
                    if record is None:
                        scanned += 1
                        skipped += 1
                        if progress is not None:
                            progress(scanned, skipped)
                        continue
                    job_id = record.platform_job_id
                    if job_id in evaluated or job_id in known:
                        continue
                    evaluated.add(job_id)
                    scanned += 1
                    if (
                        record.status is JobStatus.EXPIRED
                        or not matches_job_search(
                            record.title, record.career, record.city, query, city
                        )
                    ):
                        skipped += 1
                    elif len(bucket) < target_per_group:
                        bucket.append(record)
                        found_for_variant = True
                    if progress is not None:
                        progress(scanned, skipped)
                    if len(bucket) >= target_per_group:
                        break
                if found_for_variant:
                    break

        selected: list[JobRecord] = []
        selected_ids: set[int] = set()
        cursor = 0
        while len(selected) < limit and any(bucket for bucket in buckets):
            added = False
            for bucket in buckets:
                if cursor < len(bucket):
                    record = bucket[cursor]
                    if record.platform_job_id not in selected_ids:
                        selected.append(record)
                        selected_ids.add(record.platform_job_id)
                        added = True
                        if len(selected) >= limit:
                            break
            if not added:
                break
            cursor += 1
        for record in selected:
            if recorded is not None:
                recorded(record)
        return DiscoveryBatch(
            tuple(selected),
            scanned,
            skipped,
            truncated and len(selected) < limit,
        )

    async def _discover_sitemap(
        self,
        query: str,
        city: str | None,
        limit: int,
        *,
        progress: Callable[[int, int], None] | None,
        recorded: Callable[[JobRecord], None] | None,
        skip_job_ids: set[int] | None,
    ) -> DiscoveryBatch:
        job_ids = await self._job_ids()
        if skip_job_ids:
            job_ids = [job_id for job_id in job_ids if job_id not in skip_job_ids]
        records: list[JobRecord] = []
        scanned = 0
        skipped = 0
        unavailable: set[int] = set()
        started_at = time.monotonic()
        stop = asyncio.Event()
        concurrency = self._concurrency or (DETAIL_CONCURRENCY if self._fetcher is None else 1)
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

        async def worker(queue: asyncio.Queue[int], *, retry: bool) -> None:
            nonlocal scanned, skipped
            while not stop.is_set():
                if (
                    len(records) >= limit
                    or (not retry and scanned >= MAX_DETAIL_REQUESTS)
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
                        if retry:
                            skipped += 1
                        else:
                            scanned += 1
                            unavailable.add(job_id)
                        if progress is not None:
                            progress(scanned, skipped)
                    continue
                record = parse_nowcoder_detail(html, job_id)
                found: JobRecord | None = None
                async with count_lock:
                    if not retry:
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
                        found = record
                    if progress is not None:
                        progress(scanned, skipped)
                if found is not None and recorded is not None:
                    recorded(found)

        queue: asyncio.Queue[int] = asyncio.Queue()
        for job_id in job_ids:
            queue.put_nowait(job_id)
        await asyncio.gather(*(worker(queue, retry=False) for _ in range(concurrency)))

        if unavailable and not stop.is_set():
            retry_ids = [job_id for job_id in job_ids if job_id in unavailable]
            retry_queue: asyncio.Queue[int] = asyncio.Queue()
            for job_id in retry_ids:
                retry_queue.put_nowait(job_id)
            await asyncio.sleep(DETAIL_RETRY_BACKOFF_SECONDS)
            await asyncio.gather(*(worker(retry_queue, retry=True) for _ in range(concurrency)))

        return DiscoveryBatch(
            tuple(records),
            scanned,
            skipped,
            stop.is_set() and scanned < len(job_ids) and len(records) < limit,
        )
