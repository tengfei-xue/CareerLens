"""Normalize BOSS zhipin public search payloads into discovery records.

The browser collector returns raw `joblist.json` pages; this adapter validates
fields, maps them onto the platform-agnostic JobRecord contract, and enforces
the discovery budget. Salary is only presented when the source actually
provides a non-empty value (never synthesized).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from cr_core.sources.jobs.browser import BrowserCollectorError, collect_job_pages
from cr_core.sources.jobs.model import DiscoveryBatch, JobRecord, JobStatus
from cr_core.sources.jobs.nowcoder import PlatformUnavailable

MAX_RESULTS = 100
MAX_PAGES = 3
DEFAULT_PAGE_SIZE = 30
CITY_CODE_RE = re.compile(r"^[1-9][0-9]{3,8}$")

# Known first-tier city codes from the public site; extended per request input.
CITY_CODES: dict[str, str] = {
    "北京": "101010100",
    "上海": "101020100",
    "深圳": "101280600",
    "广州": "101280100",
    "杭州": "101210100",
    "成都": "101270100",
    "南京": "101190100",
    "武汉": "101200100",
    "西安": "101110100",
    "重庆": "101040100",
    "苏州": "101190400",
    "厦门": "101230200",
    "长沙": "101250100",
    "郑州": "101180100",
    "天津": "101030100",
    "合肥": "101220100",
    "济南": "101120100",
    "青岛": "101120200",
    "大连": "101070200",
    "宁波": "101210400",
}

Collector = Callable[..., Awaitable[Any]]


def _plain_text(value: Any, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = "\n".join(line.strip() for line in value.splitlines() if line.strip())
    if not text or len(text) > maximum:
        return None
    return text


def _stable_job_id(payload: dict[str, Any]) -> int | None:
    """Derive a stable numeric identity from the public job payload.

    The list API exposes `encryptJobId`; a deterministic positive bigint is
    derived from it so the existing `(workspace,owner,platform,platform_job_id)`
    upsert key keeps working unchanged.
    """
    encoded = payload.get("encryptJobId") or payload.get("jobId") or payload.get("jobName")
    if not isinstance(encoded, str) or not encoded.strip():
        return None
    digest = hashlib.sha256(encoded.encode("utf-8")).digest()
    value = int.from_bytes(digest[:6], "big") | (1 << 47)
    if value >= (1 << 62):  # keep within PostgreSQL bigint headroom
        value >>= 2
    return value


def parse_search_payload(
    payload: dict[str, Any], fetched_at: datetime | None = None
) -> list[JobRecord]:
    """Validate one joblist.json payload and map every well-formed entry."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("zpData")
    if not isinstance(data, dict):
        return []
    job_list = data.get("jobList")
    if not isinstance(job_list, list):
        return []
    now = fetched_at or datetime.now(UTC)
    if now.tzinfo is None:
        return []
    records: list[JobRecord] = []
    for entry in job_list:
        if not isinstance(entry, dict):
            continue
        title = _plain_text(entry.get("jobName"), 120)
        company = _plain_text(entry.get("brandName"), 120)
        city = _plain_text(entry.get("cityName"), 120)
        requirements = _plain_text(entry.get("postDescription"), 12000)
        if title is None or company is None or city is None or requirements is None:
            continue
        duties = _plain_text(entry.get("jobDescription") or entry.get("postDescription"), 12000)
        if duties is None:
            continue
        job_id = _stable_job_id(entry)
        if job_id is None:
            continue
        salary = _plain_text(entry.get("salaryDesc"), 120)
        career = _plain_text(entry.get("jobKind") or entry.get("careerDirection"), 120)
        encrypt_id = entry.get("encryptJobId")
        source_url = (
            f"https://www.zhipin.com/job_detail/{encrypt_id}.html"
            if isinstance(encrypt_id, str) and encrypt_id.strip()
            else "https://www.zhipin.com/web/geek/jobs"
        )
        records.append(
            JobRecord(
                platform="zhipin",
                platform_job_id=job_id,
                title=title,
                company=company,
                city=city,
                salary=salary,
                requirements=requirements,
                duties=duties,
                career=career,
                source_url=source_url,
                fetched_at=now.astimezone(UTC),
                deliver_end=None,
                status=JobStatus.UNKNOWN,
            )
        )
    return records


def city_code_for(city: str | None) -> str | None:
    if not isinstance(city, str) or not city.strip():
        return None
    trimmed = city.strip()
    if CITY_CODE_RE.fullmatch(trimmed):
        return trimmed
    return CITY_CODES.get(trimmed)


class ZhipinJobAdapter:
    """Browser-backed discovery adapter for public BOSS zhipin searches."""

    def __init__(self, collector: Collector | None = None):
        self._collector = collector

    async def _collect(self, query: str, city_code: str, limit: int) -> Any:
        if self._collector is not None:
            return await self._collector(query=query, city_code=city_code)
        pages = min(-(-limit // DEFAULT_PAGE_SIZE) or 1, MAX_PAGES)
        return await collect_job_pages(query, city_code, pages=pages)

    async def discover(self, query: str, city: str | None, limit: int) -> DiscoveryBatch:
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 120
            or type(limit) is not int
            or not 1 <= limit <= MAX_RESULTS
            or (city is not None and (not isinstance(city, str) or len(city) > 120))
        ):
            raise ValueError("invalid discovery query")
        code = city_code_for(city)
        if code is None and city:
            # Unknown city names cannot be searched; the run fails this platform only.
            raise PlatformUnavailable("unsupported_city")
        try:
            result = await self._collect(query.strip(), code or "101010100", limit)
        except BrowserCollectorError as exc:
            raise PlatformUnavailable(exc.reason) from None
        payloads = result.pages
        records: list[JobRecord] = []
        skipped = 0
        seen: set[int] = set()
        for payload in payloads:
            for record in parse_search_payload(payload):
                if record.platform_job_id in seen:
                    continue
                seen.add(record.platform_job_id)
                records.append(record)
        records = records[:limit]
        scanned = sum(
            len(p.get("zpData", {}).get("jobList", [])) if isinstance(p, dict) else 0
            for p in payloads
        )
        skipped = max(scanned - len(records), 0)
        return DiscoveryBatch(tuple(records), scanned, skipped, bool(result.partial))
