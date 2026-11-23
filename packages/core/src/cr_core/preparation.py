"""Deterministic, version-bound comparisons for one role and a saved profile."""

from __future__ import annotations

import hashlib
import json
import re
from uuid import UUID

from sqlalchemy import Engine, text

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


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def _requirements(description: str) -> list[str]:
    lines = []
    include_section = True
    for raw_line in description.splitlines():
        heading = re.sub(r"^\s*#+\s*", "", raw_line).strip(" \t-*•")
        heading = re.sub(r"[:：]+$", "", heading).strip().casefold()
        if heading in _REQUIREMENT_HEADINGS:
            include_section = True
            continue
        if heading in _NON_REQUIREMENT_HEADINGS:
            include_section = False
            continue
        if not include_section:
            continue
        line = raw_line.strip(" \t-*•")
        line = re.sub(r"^\d+[.)、]\s*", "", line).strip()
        if line:
            lines.append(line)
    return list(dict.fromkeys(lines))


def _recognized_skills(text: str) -> dict[str, str]:
    skills: dict[str, str] = {}
    for match in _SKILL_PATTERN.finditer(text):
        name = match.group()
        skills.setdefault(_SKILL_CANONICAL[name.casefold()], name)
    return skills


def compare_role_to_profile(profile: object, role: dict[str, object]) -> dict[str, object]:
    """Return traceable textual overlap; absence is explicitly not a skill verdict."""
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
    requirements = []
    for line_number, text_value in enumerate(_requirements(str(role["description"])), 1):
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
        requirements.append(
            {
                "line": line_number,
                "text": text_value,
                "status": "related_background" if matches else "not_mentioned",
                "skill_coverage": [
                    {"name": name, "mentioned": skill in mentioned_skills}
                    for skill, name in skills.items()
                ],
                "profile_entries": [
                    {"id": entry["id"], "title": entry["title"]} for entry in matches
                ],
            }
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
                "requirements": requirements,
            }
        ),
        "interpretation": "not_mentioned_means_unknown",
    }


def get_role_profile_comparison(
    engine: Engine, identity: WorkspaceContext, role_id: UUID
) -> dict[str, object]:
    with workspace_session(engine, identity, read_only=True) as session:
        role = (
            session.execute(
                text("""
                SELECT role_id AS id,revision,title,company,location,source_kind,source_url,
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
                SELECT revision,content_json AS content,content_sha256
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
        return compare_role_to_profile(dict(profile), dict(role))


def get_role_preparation_context(
    engine: Engine, identity: WorkspaceContext, role_id: UUID
) -> dict[str, object]:
    """Read the role and profile revisions used by setup from one DB snapshot."""
    with workspace_session(engine, identity, read_only=True) as session:
        role = (
            session.execute(
                text("""
                SELECT role_id AS id,revision,title,company,location,source_kind,source_url,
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
        role_value = dict(role)
        profile_value = dict(profile)
        return {
            "schema_version": "role-preparation-context-v1",
            "role": role_value,
            "profile": {
                "revision": profile_value["revision"],
                "content_sha256": profile_value["content_sha256"],
            },
            "comparison": compare_role_to_profile(profile_value, role_value),
        }
