"""Deterministic, version-bound comparisons for one role and a saved profile."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.requirement_dimensions import (
    classify_dimension,
    dimension_label,
    is_constraint_requirement,
    is_soft_skill_requirement,
)
from cr_core.sources.keywords import tokenize
from cr_core.tenancy import WorkspaceContext, workspace_session


class PreparationError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


_REQUIREMENT_HEADINGS = frozenset(
    {
        "岗位职责",
        "工作职责",
        "工作内容",
        "任职要求",
        "任职资格",
        "岗位要求",
        "职位要求",
        "职位资格",
        "requirements",
        "qualifications",
        "responsibilities",
        "what you will do",
        "what you will be doing",
    }
)
_NON_REQUIREMENT_HEADINGS = frozenset(
    {
        "公司介绍",
        "公司简介",
        "企业介绍",
        "企业简介",
        "关于我们",
        "团队介绍",
        "企业文化",
        "福利",
        "福利待遇",
        "薪酬福利",
        "薪资福利",
        "company introduction",
        "company overview",
        "about us",
        "about the company",
        "our company",
        "team introduction",
        "benefits",
        "what we offer",
        "compensation",
        "perks",
    }
)
_REQUIRED_PRIORITY_HEADINGS = frozenset(
    {
        "must have",
        "minimum requirements",
        "minimum qualifications",
        "required qualifications",
    }
)
_PREFERRED_PRIORITY_HEADINGS = frozenset(
    {
        "preferred",
        "preferred qualifications",
        "preferred requirements",
        "nice to have",
        "加分项",
        "加分条件",
        "优先条件",
        "优先资格",
        "优先要求",
    }
)
_SKILL_ALIASES = {
    "python": ("python", "python3"),
    "javascript": ("javascript", "js"),
    "java": ("java",),
    "typescript": ("typescript", "ts"),
    "kubernetes": ("kubernetes", "k8s"),
    "postgresql": ("postgresql", "postgres"),
    "mysql": ("mysql",),
    "redis": ("redis",),
    "docker": ("docker",),
    "react": ("react",),
    "nodejs": ("node.js", "nodejs"),
    "golang": ("golang",),
    "cpp": ("c++", "cpp"),
    "csharp": ("c#", "csharp"),
    "dotnet": (".net", "dotnet"),
    "fastapi": ("fastapi",),
    "django": ("django",),
    "flask": ("flask",),
    "spring": ("spring",),
}
_SKILL_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(
        re.escape(alias)
        for alias in sorted(
            (alias for aliases in _SKILL_ALIASES.values() for alias in aliases),
            key=len,
            reverse=True,
        )
    )
    + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_SKILL_CANONICAL = {
    alias.casefold(): canonical
    for canonical, aliases in _SKILL_ALIASES.items()
    for alias in aliases
}
_REQUIRED_LANGUAGE = re.compile(
    r"(?i)(?:\brequired?\b|\bmust\b|\bminimum\b|\bat least\b|必须|至少|不少于)"
)
_PREFERRED_LANGUAGE = re.compile(
    r"(?i)(?:\bpreferred\b|\bpreferably\b|\bnice[ -]to[ -]have\b|\bbonus\b|"
    r"\badvantage\b|\ba plus\b|优先|加分)"
)
_NEGATED_PRIORITY = re.compile(
    r"(?i)(?:\bnot\s+(?:strictly\s+)?(?:required|mandatory|preferred)\b|"
    r"\bnot\s+a\s+requirement\b|\boptional\b|不是必须|非必须|不要求|无需|"
    r"不一定需要)"
)


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def requirement_sha256(text: str) -> str:
    return _digest({"requirement": text})


def focus_requirement_sha256s(comparison: dict[str, object], *, limit: int = 3) -> tuple[str, ...]:
    if not 1 <= limit <= 20:
        raise ValueError("focus limit must be between 1 and 20")
    hashes = []
    requirements = comparison.get("requirements")
    if not isinstance(requirements, list):
        return ()
    for requirement in requirements:
        if not isinstance(requirement, dict):
            continue
        coverage = requirement.get("skill_coverage")
        has_unmentioned_skill = isinstance(coverage, list) and any(
            isinstance(skill, dict) and skill.get("mentioned") is False for skill in coverage
        )
        if requirement.get("status") != "not_mentioned" and not has_unmentioned_skill:
            continue
        text = requirement.get("text")
        if isinstance(text, str):
            hashes.append(requirement_sha256(text))
            if len(hashes) == limit:
                break
    return tuple(hashes)


def _profile_entries(content: object) -> list[dict[str, str]]:
    if not isinstance(content, dict):
        return []
    entries: list[dict[str, str]] = []
    basics = content.get("basics")
    if isinstance(basics, dict):
        summary = basics.get("summary")
        if isinstance(summary, str) and summary.strip():
            entries.append({"id": "basics.summary", "title": "职业概况", "text": summary.strip()})
    for section, label in (
        ("work", "工作经历"),
        ("projects", "项目经历"),
        ("learning", "学习经历"),
    ):
        values = content.get(section)
        if not isinstance(values, list):
            continue
        for index, value in enumerate(values):
            if not isinstance(value, dict):
                continue
            title = value.get("title")
            description = value.get("description")
            if not isinstance(description, str) or not description.strip():
                continue
            entries.append(
                {
                    "id": str(value.get("id") or f"{section}.{index}"),
                    "title": title.strip() if isinstance(title, str) and title.strip() else label,
                    "text": description.strip(),
                }
            )
    return entries


def _requirement_priority(section_priority: str, text: str) -> str:
    if _NEGATED_PRIORITY.search(text):
        return "unspecified"
    required = _REQUIRED_LANGUAGE.search(text)
    preferred = _PREFERRED_LANGUAGE.search(text)
    if required and preferred:
        return "unspecified"
    if required:
        return "required"
    if preferred:
        return "preferred"
    if section_priority in {"required", "preferred"}:
        return section_priority
    return "unspecified"


def _requirements(description: str) -> list[dict[str, object]]:
    rows = []
    seen = set()
    include_section = True
    section_priority = "unspecified"
    for source_line, raw_line in enumerate(description.splitlines(), 1):
        heading = re.sub(r"^\s*#+\s*", "", raw_line).strip(" \t-*•")
        heading = re.sub(r"[:：]+$", "", heading).strip().casefold()
        priority_heading = heading.replace("-", " ")
        priority_heading = re.sub(r"\s+", " ", priority_heading)
        if priority_heading in _REQUIRED_PRIORITY_HEADINGS:
            section_priority = "required"
        elif priority_heading in _PREFERRED_PRIORITY_HEADINGS:
            section_priority = "preferred"
        if heading in _REQUIREMENT_HEADINGS:
            include_section = True
            section_priority = "unspecified"
            continue
        if heading in _NON_REQUIREMENT_HEADINGS:
            include_section = False
            section_priority = "unspecified"
            continue
        if not include_section:
            continue
        line = raw_line.strip(" \t-*•")
        line = re.sub(r"^\d+[.)、]\s*", "", line).strip()
        if line and line not in seen:
            seen.add(line)
            rows.append(
                {
                    "text": line,
                    "source_line": source_line,
                    "source_text": raw_line,
                    "priority": _requirement_priority(section_priority, line),
                }
            )
    return rows


def _profile_excerpt(text: str) -> str:
    return text.strip()[:160]


def _evidence_snippet(text: str, terms: set[str], skills: dict[str, str]) -> str:
    """Return a bounded excerpt centred on the shared term, not a blind prefix."""
    stripped = text.strip()
    lowered = stripped.casefold()
    positions = [
        lowered.find(name.casefold()) for name in skills.values() if name.casefold() in lowered
    ]
    positions.extend(lowered.find(term.casefold()) for term in terms if term.casefold() in lowered)
    # A tag-based match may share no single token; fall back to the entry start.
    start = max(0, min(positions) - 40) if positions else 0
    return stripped[start : start + 160].strip()


def _prep_suggestion(*, related: bool) -> str:
    if related:
        return "整理关联经历中自己的职责、技术选择和结果，准备具体例子；文本相关不代表已掌握。"
    return "个人背景尚未提到此项：补充已有经历；若没有相关经历，再安排学习与实践。"


def _recognized_skills(text: str) -> dict[str, str]:
    skills: dict[str, str] = {}
    for match in _SKILL_PATTERN.finditer(text):
        name = match.group()
        skills.setdefault(_SKILL_CANONICAL[name.casefold()], name)
    return skills


def recommendation_reasons(
    profile: dict, requirements: Iterable[str]
) -> Iterator[dict[str, str] | None]:
    """Find one named skill present in both a posting and the saved background."""
    profile_titles: dict[str, str] = {}
    for entry in _profile_entries(profile.get("content")):
        for skill in _recognized_skills(entry["text"]):
            profile_titles.setdefault(skill, entry["title"][:120].strip())
    for description in requirements:
        yield next(
            (
                {"skill": name, "profile_title": profile_titles[skill]}
                for skill, name in _recognized_skills(description).items()
                if skill in profile_titles
            ),
            None,
        )


def compare_profile_requirements(
    profile: object, description: str, *, include_details: bool = False
) -> tuple[list[dict], list[dict]]:
    profile_entries = _profile_entries(
        profile.get("content") if isinstance(profile, dict) else None
    )
    indexed = [
        (
            entry,
            _recognized_skills(entry["text"]),
            {term for term in tokenize(entry["text"]) if len(term) >= 2},
        )
        for entry in profile_entries
    ]
    mentioned_skills = {skill for _, entry_skills, _ in indexed for skill in entry_skills}
    core_requirements = []
    requirements = []
    for line_number, requirement in enumerate(_requirements(description), 1):
        text_value = str(requirement["text"])
        skills = _recognized_skills(text_value)
        terms = {term for term in tokenize(text_value) if len(term) >= 2}
        matches = [
            entry
            for entry, entry_skills, entry_terms in indexed
            if (
                not skills.keys().isdisjoint(entry_skills)
                if skills
                else terms and len(terms.intersection(entry_terms)) >= max(1, min(2, len(terms)))
            )
        ]
        dimension = classify_dimension(text_value, skills.keys())
        core = {
            "line": line_number,
            "text": text_value,
            "status": "related_background" if matches else "not_mentioned",
            "skill_coverage": [
                {"name": name, "mentioned": skill in mentioned_skills}
                for skill, name in skills.items()
            ],
            "profile_entries": [{"id": entry["id"], "title": entry["title"]} for entry in matches],
            "dimension": dimension,
            "dimension_label": dimension_label(dimension),
            "soft_skill": is_soft_skill_requirement(text_value),
            "constraint": is_constraint_requirement(text_value, dimension),
            "evidence_snippet": (
                _evidence_snippet(matches[0]["text"], terms, skills) if matches else None
            ),
            "prep_suggestion": _prep_suggestion(related=bool(matches)),
        }
        core_requirements.append(core)
        if include_details:
            requirements.append(
                {
                    **core,
                    "source_line": requirement["source_line"],
                    "source_text": requirement["source_text"],
                    "priority": requirement["priority"],
                    "profile_entries": [
                        {
                            "id": entry["id"],
                            "title": entry["title"],
                            "excerpt": _profile_excerpt(entry["text"]),
                        }
                        for entry in matches
                    ],
                }
            )
        else:
            requirements.append(core)
    return requirements, core_requirements


def compare_role_to_profile(
    profile: object, role: dict[str, object], *, include_details: bool = False
) -> dict[str, object]:
    """Return traceable textual overlap; absence is explicitly not a skill verdict."""
    requirements, core_requirements = compare_profile_requirements(
        profile, str(role["description"]), include_details=include_details
    )
    role_value = dict(role)
    profile_value = dict(profile) if isinstance(profile, dict) else {}
    requirement_summary = {
        "requirement_count": len(requirements),
        "related_background_count": sum(
            item["status"] == "related_background" for item in requirements
        ),
        "not_mentioned_count": sum(item["status"] == "not_mentioned" for item in requirements),
    }
    profile_hash = profile_value.get("content_sha256")
    return {
        "schema_version": "role-profile-comparison-v1",
        "role_id": str(role_value["id"]),
        "role_revision": role_value["revision"],
        "role_sha256": role_value["content_sha256"],
        "profile_revision": profile_value.get("revision", 0),
        "profile_sha256": profile_hash,
        "requirements": requirements,
        "summary": requirement_summary,
        "comparison_sha256": _digest(
            {
                "role_sha256": role_value["content_sha256"],
                "profile_sha256": profile_hash,
                "requirements": core_requirements,
            }
        ),
        "interpretation": "not_mentioned_means_unknown",
    }


def load_current_role_profile(
    session, identity: WorkspaceContext, role_id: UUID
) -> tuple[dict[str, object], dict[str, object]]:
    role = (
        session.execute(
            text("""
            SELECT role_id AS id,revision,title,company,location,source_kind,source_url,
                   discovery_provider,provider_job_id,published_at,fetched_at,availability,
                   description,content_sha256,archived,created_at
            FROM role_versions
            WHERE workspace_id=:workspace AND owner_id=:actor AND role_id=:role
            ORDER BY revision DESC LIMIT 1
            """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id, "role": role_id},
        )
        .mappings()
        .one_or_none()
    )
    if role is None or role["archived"]:
        raise PreparationError("role_not_found")
    profile = (
        session.execute(
            text("""
            SELECT id,revision,schema_version,content_json AS content,content_sha256,created_at
            FROM profile_versions
            WHERE workspace_id=:workspace AND owner_id=:actor
            ORDER BY revision DESC LIMIT 1
            """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id},
        )
        .mappings()
        .one_or_none()
    )
    if profile is None:
        raise PreparationError("profile_not_found")
    return dict(role), dict(profile)


def get_role_profile_comparison(
    engine: Engine, identity: WorkspaceContext, role_id: UUID
) -> dict[str, object]:
    with workspace_session(engine, identity, read_only=True) as session:
        role, profile = load_current_role_profile(session, identity, role_id)
        return compare_role_to_profile(profile, role)


def get_role_preparation_context(
    engine: Engine, identity: WorkspaceContext, role_id: UUID
) -> dict[str, object]:
    """Read the role and profile revisions used by setup from one DB snapshot."""
    with workspace_session(engine, identity, read_only=True) as session:
        role_value, profile_value = load_current_role_profile(session, identity, role_id)
        from cr_core.requirement_decisions import decision_overlay

        comparison = compare_role_to_profile(profile_value, role_value, include_details=True)
        overlay = decision_overlay(session, identity, comparison)
        return {
            "schema_version": "role-preparation-context-v1",
            "role": role_value,
            "profile": {
                "revision": profile_value["revision"],
                "content_sha256": profile_value["content_sha256"],
            },
            "comparison": comparison,
            "decisions": overlay["items"],
            "decisions_sha256": overlay["sha256"],
        }
