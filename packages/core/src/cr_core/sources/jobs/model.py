from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class JobStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class JobRecord:
    platform: str
    platform_job_id: int
    title: str
    company: str
    city: str
    salary: str | None
    requirements: str
    duties: str
    career: str | None
    source_url: str
    fetched_at: datetime
    deliver_end: datetime | None
    status: JobStatus
    salary_min: int | None = None
    salary_max: int | None = None
    salary_months: int | None = None
    salary_bucket: str | None = None
    experience: str | None = None
    education: str | None = None
    industry: str | None = None
    company_size: str | None = None
    summary: str | None = None


@dataclass(frozen=True, slots=True)
class DiscoveryBatch:
    records: tuple[JobRecord, ...]
    scanned_count: int
    skipped_count: int
    partial: bool = False
