"""Conservative role suggestions from user-reviewed profile text."""

from __future__ import annotations

import re
import unicodedata

SCHEMA_VERSION = "job-intent-suggestion-v1"
MAX_CANDIDATES = 5
MAX_EVIDENCE_PER_CANDIDATE = 8

_FAMILIES = (
    (
        "后端工程师",
        (
            ("后端", "后端"),
            ("服务端", "服务端"),
            ("backend", "Backend"),
            ("server-side", "Server-side"),
            ("fastapi", "FastAPI"),
            ("django", "Django"),
            ("flask", "Flask"),
            ("spring", "Spring"),
            ("nestjs", "NestJS"),
            ("express.js", "Express.js"),
        ),
    ),
    (
        "前端工程师",
        (
            ("前端", "前端"),
            ("frontend", "Frontend"),
            ("react", "React"),
            ("vue", "Vue"),
            ("angular", "Angular"),
            ("typescript", "TypeScript"),
            ("javascript", "JavaScript"),
        ),
    ),
    (
        "全栈工程师",
        (
            ("全栈", "全栈"),
            ("full-stack", "Full-stack"),
            ("fullstack", "Full-stack"),
        ),
    ),
    (
        "数据工程师",
        (
            ("数据工程", "数据工程"),
            ("数据开发", "数据开发"),
            ("data engineer", "Data engineer"),
            ("data pipeline", "Data pipeline"),
            ("etl", "ETL"),
            ("spark", "Spark"),
            ("flink", "Flink"),
            ("hadoop", "Hadoop"),
        ),
    ),
    (
        "人工智能工程师",
        (
            ("人工智能", "人工智能"),
            ("机器学习", "机器学习"),
            ("深度学习", "深度学习"),
            ("machine learning", "Machine learning"),
            ("deep learning", "Deep learning"),
            ("large language model", "Large language model"),
            ("llm", "LLM"),
            ("大模型", "大模型"),
            ("pytorch", "PyTorch"),
            ("tensorflow", "TensorFlow"),
        ),
    ),
    (
        "DevOps / SRE 工程师",
        (
            ("devops", "DevOps"),
            ("sre", "SRE"),
            ("运维", "运维"),
            ("kubernetes", "Kubernetes"),
            ("k8s", "K8s"),
            ("docker", "Docker"),
            ("terraform", "Terraform"),
        ),
    ),
)


def _valid_text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > limit or any(unicodedata.category(char) == "Cc" for char in text):
        return None
    return text


def _matches(text: str, term: str) -> bool:
    normalized, needle = text.casefold(), term.casefold()
    if not needle.isascii():
        return needle in normalized
    return re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", normalized) is not None


def _sections(content: object) -> list[dict]:
    if not isinstance(content, dict):
        return []
    basics = content.get("basics")
    result = []
    if isinstance(basics, dict):
        summary = _valid_text(basics.get("summary"), 1200)
        if summary:
            result.append({"section": "basics", "title": "职业概况", "text": summary})
    for section, label in (
        ("work", "工作经历"),
        ("projects", "项目经历"),
        ("learning", "学习经历"),
    ):
        entries = content.get(section)
        if not isinstance(entries, list):
            continue
        for entry in entries[:200]:
            if not isinstance(entry, dict):
                continue
            title = _valid_text(entry.get("title"), 160) or label
            fields = [
                _valid_text(entry.get("title"), 160),
                _valid_text(entry.get("description"), 2400),
            ]
            text = "\n".join(value for value in fields if value)
            if text:
                result.append({"section": section, "title": title, "text": text})
    return result


def derive_job_intent(profile: dict) -> dict:
    """Return a confirmed explicit target, traceable suggestions, or insufficient."""
    revision = profile.get("revision") if isinstance(profile, dict) else None
    if type(revision) is not int or revision < 0:
        revision = 0
    content = profile.get("content") if isinstance(profile, dict) else None
    basics = content.get("basics") if isinstance(content, dict) else None
    explicit = _valid_text(basics.get("target"), 160) if isinstance(basics, dict) else None
    if explicit and ("<" in explicit or ">" in explicit):
        explicit = None
    base = {
        "schema_version": SCHEMA_VERSION,
        "profile_revision": revision,
    }
    if explicit:
        return {**base, "status": "confirmed", "target": explicit, "candidates": []}

    evidence = _sections(content)
    ranked = []
    for order, (target, terms) in enumerate(_FAMILIES):
        candidate_evidence = []
        matched = set()
        for item in evidence:
            found = [label for term, label in terms if _matches(item["text"], term)]
            if found:
                matched.update(found)
                candidate_evidence.append(
                    {
                        "section": item["section"],
                        "title": item["title"],
                        "matched_terms": sorted(set(found), key=str.casefold),
                    }
                )
        if matched:
            ranked.append(
                (
                    -len(matched),
                    -len(candidate_evidence),
                    order,
                    {
                        "target": target,
                        "evidence": candidate_evidence[:MAX_EVIDENCE_PER_CANDIDATE],
                    },
                )
            )
    ranked.sort(key=lambda item: item[:3])
    candidates = [item[3] for item in ranked[:MAX_CANDIDATES]]
    return {
        **base,
        "status": "suggested" if candidates else "insufficient",
        "target": None,
        "candidates": candidates,
    }
