"""Cross-role diagnostic aggregation over real comparison rows."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import Engine

from cr_core.preparation import compare_profile_requirements, requirement_sha256
from cr_core.profile import get_profile
from cr_core.requirement_dimensions import (
    DIMENSION_LABELS,
    DIMENSION_SHORTS,
    DIMENSIONS,
)
from cr_core.roles import list_roles
from cr_core.tenancy import WorkspaceContext

_DIMENSION_ORDER = tuple(str(item["id"]) for item in DIMENSIONS)
_DIMENSION_IDS = (*_DIMENSION_ORDER, "other")


def _gap_key(text: str) -> str:
    return "".join(text.split()).casefold()


def _is_practice(requirement: dict) -> bool:
    return not requirement.get("soft_skill") and not requirement.get("constraint")


def aggregate_comparisons(
    role_requirements: Iterable[tuple[dict, list[dict]]],
) -> dict[str, object]:
    """Aggregate per-role requirement rows without inventing ability scores."""
    roles = list(role_requirements)
    dimensions = []
    for dimension_id in _DIMENSION_IDS:
        rows = [
            (role, requirement)
            for role, requirements in roles
            for requirement in requirements
            if requirement.get("dimension") == dimension_id and _is_practice(requirement)
        ]
        requirement_count = len(rows)
        hits = sum(requirement["status"] == "related_background" for _, requirement in rows)
        role_count = len({str(role["id"]) for role, _ in rows})
        dimensions.append(
            {
                "id": dimension_id,
                "label": DIMENSION_LABELS[dimension_id],
                "short": DIMENSION_SHORTS[dimension_id],
                "my_score": round(hits / requirement_count * 100) if requirement_count else None,
                "avg_requirement": (
                    round(role_count / len(roles) * 100) if roles and requirement_count else None
                ),
                "requirement_count": requirement_count,
                "role_count": role_count,
            }
        )
    gaps: dict[str, dict[str, object]] = {}
    for role, requirements in roles:
        role_id = str(role["id"])
        title = str(role.get("title") or "")
        for requirement in requirements:
            if requirement["status"] != "not_mentioned" or not _is_practice(requirement):
                continue
            key = _gap_key(str(requirement["text"]))
            gap = gaps.get(key)
            if gap is None:
                gap = {
                    "key": key,
                    "text": requirement["text"],
                    "dimension": requirement.get("dimension", "other"),
                    "dimension_label": requirement.get("dimension_label", "其他要求"),
                    "role_ids": [],
                    "role_titles": [],
                    "row_keys": [],
                    "evidence_snippet": requirement.get("evidence_snippet"),
                    "prep_suggestion": requirement.get("prep_suggestion"),
                }
                gaps[key] = gap
            if role_id not in gap["role_ids"]:
                gap["role_ids"].append(role_id)
                gap["role_titles"].append(title)
            gap["row_keys"].append(f"{role_id}:{requirement['line']}")
    gap_rows = sorted(
        gaps.values(),
        key=lambda gap: (-len(gap["role_ids"]), str(gap["text"])),
    )
    for gap in gap_rows:
        gap["priority"] = "high" if len(gap["role_ids"]) >= 2 else "medium"
    role_rows = []
    total_hits = 0
    total_requirements = 0
    for role, requirements in roles:
        counted = [item for item in requirements if _is_practice(item)]
        hits = sum(item["status"] == "related_background" for item in counted)
        total = len(counted)
        total_hits += hits
        total_requirements += total
        role_rows.append(
            {
                "role_id": str(role["id"]),
                "title": role.get("title"),
                "company": role.get("company"),
                "location": role.get("location"),
                "score": round(hits / total * 100) if total else None,
                "hits": hits,
                "gaps": total - hits,
                "total": total,
            }
        )
    scored = [row["score"] for row in role_rows if row["score"] is not None]
    return {
        "schema_version": "role-diagnostic-aggregate-v1",
        "role_count": len(roles),
        "dimensions": dimensions,
        "gaps": gap_rows,
        "roles": role_rows,
        "kpis": {
            "score": round(sum(scored) / len(scored)) if scored else None,
            "role_count": len(roles),
            "hits": total_hits,
            "total": total_requirements,
            "coverage": (
                round(total_hits / total_requirements * 100) if total_requirements else None
            ),
        },
    }


def role_diagnostic_aggregate(
    engine: Engine, identity: WorkspaceContext, *, include_requirements: bool = False
) -> dict[str, object]:
    profile = get_profile(engine, identity)
    rows = []
    for role in list_roles(engine, identity):
        requirements, _ = compare_profile_requirements(profile, str(role.get("description") or ""))
        rows.append((role, requirements))
    result = aggregate_comparisons(rows)
    if include_requirements:
        # The matrix, evidence drawer and write commands share these exact comparison rows.
        for summary, (role, requirements) in zip(result["roles"], rows, strict=True):
            summary["role_revision"] = role["revision"]
            summary["requirements"] = [
                {**item, "requirement_sha256": requirement_sha256(item["text"])}
                for item in requirements
            ]
    return {
        **result,
        "profile_revision": profile.get("revision", 0),
        "profile_sha256": profile.get("content_sha256"),
    }
