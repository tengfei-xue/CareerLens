"""Jobicy public engineering listings, cached globally and compared locally."""

import asyncio
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx

from cr_core.preparation import compare_role_to_profile
from cr_core.role_import import _plain_text
from cr_core.roles import RoleError, SaveRole, get_role, save_role
from cr_core.tenancy import personal_data_operation

ENDPOINT = "https://jobicy.com/api/jobs"
MAX_BYTES = 4_000_000
CACHE_SECONDS = 3600

# Public role families only; all profile text stays within this process.
FAMILIES = (
    ("后端", ("backend", "back-end", "back end", "后端")),
    ("前端", ("frontend", "front-end", "front end", "前端")),
    ("全栈", ("fullstack", "full-stack", "full stack", "全栈")),
    ("软件开发", ("software", "developer", "engineer", "软件", "开发", "工程师")),
    ("数据", ("data", "数据")),
    ("人工智能", ("machine learning", "artificial intelligence", "人工智能", "算法", "ai")),
    ("运维", ("devops", "sre", "运维")),
)


class RoleDiscoveryError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def candidate_digest(candidate: dict) -> str:
    content = {
        key: candidate.get(key)
        for key in (
            "source_url",
            "title",
            "company",
            "location",
            "description",
            "provider",
            "provider_id",
            "published_at",
            "fetched_at",
            "availability",
        )
    }
    return hashlib.sha256(
        json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _matches(text: str, term: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text.lower()) is not None


def _required_text(row: dict, key: str, limit: int) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("invalid field")
    plain = _plain_text(value).strip()
    if not plain:
        raise ValueError("empty field")
    if any(char == "\x00" or 0xD800 <= ord(char) <= 0xDFFF for char in plain):
        raise ValueError("invalid text")
    return plain


def parse_jobicy(body: bytes) -> list[dict]:
    try:
        if len(body) > MAX_BYTES:
            raise ValueError("oversized response")
        document = json.loads(body)
        if (
            not isinstance(document, dict)
            or document.get("success") is not True
            or document.get("statusCode") != 200
            or not isinstance(document.get("jobs"), list)
            or len(document["jobs"]) > 100
        ):
            raise ValueError("invalid envelope")
        jobs = []
        seen = set()
        for row in document["jobs"]:
            if not isinstance(row, dict):
                raise ValueError("invalid listing")
            key = row.get("id")
            url = row.get("url")
            if (
                type(key) is not int
                or key <= 0
                or not isinstance(url, str)
                or not re.fullmatch(
                    r"https://jobicy\.com/jobs/" + str(key) + r"-[a-zA-Z0-9-]+", url
                )
            ):
                raise ValueError("invalid listing identity")
            if key in seen:
                continue
            title = _required_text(row, "jobTitle", 500)
            company = _required_text(row, "companyName", 500)
            location = _required_text(row, "jobGeo", 500)
            description = _required_text(row, "jobDescription", 100000)
            published = _required_text(row, "pubDate", 40)
            date = datetime.fromisoformat(published.replace("Z", "+00:00"))
            if date.tzinfo is None:
                raise ValueError("timezone required")
            # Never truncate requirements to make an incomplete JD look complete.
            if (
                not description
                or len(description) > 12000
                or max(map(len, (title, company, location))) > 120
            ):
                continue
            seen.add(key)
            jobs.append(
                {
                    "provider_id": str(key),
                    "source_url": url,
                    "title": title,
                    "company": company,
                    "location": location,
                    "description": description,
                    "published_at": published,
                }
            )
        return jobs
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise RoleDiscoveryError("role_discovery_invalid_response") from None


async def _fetch_jobicy() -> bytes:
    try:
        async with asyncio.timeout(15):
            async with httpx.AsyncClient(
                timeout=5, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(
                    "GET",
                    ENDPOINT,
                    params={"count": 100, "industry": "engineering"},
                    headers={
                        "User-Agent": "CR-PersonalAgent",
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    if response.status_code == 429:
                        raise RoleDiscoveryError("role_discovery_rate_limited")
                    if response.status_code != 200:
                        raise RoleDiscoveryError("role_discovery_unavailable")
                    if (
                        response.headers.get("content-type", "").split(";")[0].strip()
                        != "application/json"
                        or response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise RoleDiscoveryError("role_discovery_invalid_response")
                    chunks = bytearray()
                    async for chunk in response.aiter_raw():
                        chunks.extend(chunk)
                        if len(chunks) > MAX_BYTES:
                            raise RoleDiscoveryError("role_discovery_invalid_response")
                    return bytes(chunks)
    except (httpx.HTTPError, TimeoutError):
        raise RoleDiscoveryError("role_discovery_unavailable") from None


def _jobicy_candidate(job: dict, fetched_at: str) -> dict:
    return {
        **job,
        "provider": "jobicy",
        "fetched_at": fetched_at,
        "availability": "listed_at_fetch",
    }


class JobicyDiscovery:
    """One bounded public cache per process; no private recommendations are cached."""

    def __init__(self):
        self._lock = asyncio.Lock()
        self._jobs: list[dict] | None = None
        self._checked_at: str | None = None
        self._expires = 0.0
        self._retry_after = 0.0
        self._failure = "role_discovery_unavailable"

    async def feed(self) -> tuple[list[dict], str]:
        async with self._lock:
            if self._jobs is not None and time.monotonic() < self._expires:
                return self._jobs, self._checked_at
            if time.monotonic() < self._retry_after:
                raise RoleDiscoveryError(self._failure)
            self._retry_after = time.monotonic() + 60
            try:
                jobs = parse_jobicy(await _fetch_jobicy())
            except RoleDiscoveryError as exc:
                self._failure = exc.code
                raise
            self._jobs = jobs
            self._checked_at = datetime.now(UTC).isoformat()
            self._expires = time.monotonic() + CACHE_SECONDS
            return self._jobs, self._checked_at

    async def discover(self, profile: dict) -> dict:
        content = profile.get("content")
        basics = content.get("basics", {}) if isinstance(content, dict) else {}
        target = basics.get("target") if isinstance(basics, dict) else None
        if not isinstance(target, str) or not target.strip():
            raise RoleDiscoveryError("role_discovery_target_required")
        families = [
            (label, terms)
            for label, terms in FAMILIES
            if any(_matches(target, term) for term in terms)
        ]
        # Specific families should not expand into every engineering role.
        if len(families) > 1:
            families = [(label, terms) for label, terms in families if label != "软件开发"]
        if not families:
            raise RoleDiscoveryError("role_discovery_target_unsupported")
        jobs, checked_at = await self.feed()
        items = []
        for job in jobs:
            related = [
                label for label, terms in families if any(_matches(job["title"], t) for t in terms)
            ]
            if not related:
                continue
            role = {
                **job,
                "id": str(uuid5(NAMESPACE_URL, job["source_url"])),
                "revision": 1,
                "content_sha256": hashlib.sha256(job["description"].encode()).hexdigest(),
            }
            comparison = compare_role_to_profile(profile, role)
            candidate = _jobicy_candidate(job, checked_at)
            items.append(
                {
                    **candidate,
                    "candidate_sha256": candidate_digest(candidate),
                    "recommendation_reasons": related,
                    "comparison": comparison,
                }
            )
        items.sort(
            key=lambda item: (
                -item["comparison"]["summary"]["related_background_count"],
                item["provider_id"],
            )
        )
        return {
            "provider": "jobicy",
            "source_name": "Jobicy",
            "source_url": "https://jobicy.com",
            "checked_at": checked_at,
            "profile_revision": profile.get("revision", 0),
            "scope": "international_remote_engineering",
            "items": items[:20],
            "partial": True,
        }

    async def candidate(self, provider_id: str) -> dict:
        if not re.fullmatch(r"[1-9][0-9]{0,11}", provider_id):
            raise RoleDiscoveryError("role_discovery_candidate_not_found")
        jobs, checked_at = await self.feed()
        for job in jobs:
            if job["provider_id"] == provider_id:
                return _jobicy_candidate(job, checked_at)
        raise RoleDiscoveryError("role_discovery_candidate_not_found")


@personal_data_operation()
def save_discovered_role(engine, identity, candidate: dict, request_id: UUID) -> dict:
    """Accept only a candidate retrieved from the server provider cache."""
    role_id = uuid5(NAMESPACE_URL, candidate["source_url"])
    existing = get_role(engine, identity, role_id)
    if existing is not None:
        return existing
    published_at = candidate.get("published_at")
    fetched_at = candidate["fetched_at"]
    request = SaveRole(
        request_id=request_id,
        role_id=role_id,
        expected_revision=0,
        title=candidate["title"],
        company=candidate["company"],
        location=candidate["location"],
        source_kind="platform",
        source_url=candidate["source_url"],
        discovery_provider=candidate["provider"],
        provider_job_id=candidate["provider_id"],
        published_at=datetime.fromisoformat(published_at) if published_at else None,
        fetched_at=datetime.fromisoformat(fetched_at),
        availability=candidate["availability"],
        description=candidate["description"],
    )
    try:
        return save_role(engine, identity, request)
    except RoleError as exc:
        # Another request may have saved or edited it after the initial read.
        # Never overwrite that latest snapshot, including an archived one.
        if exc.code == "role_revision_conflict":
            existing = get_role(engine, identity, role_id)
            if existing is not None:
                return existing
        raise
