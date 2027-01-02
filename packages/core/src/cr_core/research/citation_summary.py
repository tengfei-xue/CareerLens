"""Owner-scoped aggregation of claim-bound citations across completed reports."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Engine

from cr_core.research.catalog import list_task_catalog
from cr_core.research.report import ReportError, load_task_report
from cr_core.saved_resources import saved_source_versions
from cr_core.tenancy import WorkspaceContext

MAX_SUMMARY_REPORTS = 200
_CATALOG_PAGE = 100


def _bound_citations(report: dict) -> list[dict]:
    """Keep only citations that their claim actually lists, as the report view does."""
    claims = report.get("body_json", {}).get("claims")
    bindings: dict[str, set[str]] = {}
    for claim in claims if isinstance(claims, list) else []:
        if isinstance(claim, dict) and isinstance(claim.get("citation_ids"), list):
            bindings[str(claim.get("id"))] = {str(item) for item in claim["citation_ids"]}
    return [
        citation
        for citation in report.get("citations", [])
        if str(citation["chunk_id"]) in bindings.get(str(citation["claim_id"]), set())
    ]


def _source_file(citation: dict) -> str:
    locator = citation.get("locator_json")
    source = locator.get("source") if isinstance(locator, dict) else None
    path = source.get("path") if isinstance(source, dict) else None
    return path.strip() if isinstance(path, str) and path.strip() else str(citation["source_id"])


def _reportable_entries(
    engine: Engine, identity: WorkspaceContext, role_id: UUID | None, report_limit: int
) -> tuple[list[dict], bool]:
    entries: list[dict] = []
    cursor: str | None = None
    while True:
        page = list_task_catalog(
            engine,
            identity,
            results_only=True,
            limit=_CATALOG_PAGE,
            cursor=cursor,
            role_id=role_id,
        )
        for item in page["items"]:
            if not item["report_available"]:
                continue
            if len(entries) == report_limit:
                return entries, True
            entries.append(item)
        cursor = page["next_cursor"]
        if cursor is None:
            return entries, False


def summarize_report_citations(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    role_id: UUID | None = None,
    report_limit: int = MAX_SUMMARY_REPORTS,
) -> dict:
    """Group the owner's most recent report citations by source file and version."""
    if type(report_limit) is not int or not 1 <= report_limit <= MAX_SUMMARY_REPORTS:
        raise ReportError("invalid_citation_summary_limit")
    entries, truncated = _reportable_entries(engine, identity, role_id, report_limit)
    groups: dict[tuple[str, str], dict] = {}
    unreadable = 0
    for entry in entries:
        try:
            report = load_task_report(engine, identity, entry["task_id"])
        except ReportError:
            unreadable += 1
            continue
        for citation in _bound_citations(report):
            file = _source_file(citation)
            key = (file, str(citation["source_version_id"]))
            group = groups.get(key)
            if group is None:
                group = groups[key] = {
                    "file": file,
                    "source_id": citation["source_id"],
                    "source_version_id": citation["source_version_id"],
                    "locator_json": citation["locator_json"],
                    "citation_count": 0,
                    "tasks": [],
                }
            group["citation_count"] += 1
            if all(task["task_id"] != entry["task_id"] for task in group["tasks"]):
                group["tasks"].append({"task_id": entry["task_id"], "goal": entry["goal"]})
    versions = {group["source_version_id"] for group in groups.values()}
    saved = {str(version) for version in saved_source_versions(engine, identity, versions)}
    for group in groups.values():
        group["saved"] = str(group["source_version_id"]) in saved
    items = sorted(
        groups.values(),
        key=lambda group: (
            -group["citation_count"],
            group["file"],
            str(group["source_version_id"]),
        ),
    )
    return {
        "items": items,
        "reports_scanned": len(entries) - unreadable,
        "reports_unreadable": unreadable,
        "truncated": truncated,
    }
