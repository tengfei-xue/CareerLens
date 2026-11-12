"""Bounded, evidence-grounded matching rules; unsupported semantics abstain."""

import re

TOPICS = {
    "python": r"(?<![a-z])python(?![a-z])",
    "postgresql": r"(?<![a-z])postgres(?:ql)?(?![a-z])",
    "sql": r"(?<![a-z])sql(?![a-z])",
    "java": r"(?<![a-z])java(?![a-z])",
    "typescript": r"(?<![a-z])typescript(?![a-z])",
    "javascript": r"(?<![a-z])javascript(?![a-z])",
    "redis": r"(?<![a-z])redis(?![a-z])",
    "docker": r"(?<![a-z])docker(?![a-z])",
    "kubernetes": r"(?<![a-z])kubernetes(?![a-z])",
    "langgraph": r"(?<![a-z])langgraph(?![a-z])",
    "fastapi": r"(?<![a-z])fastapi(?![a-z])",
    "react": r"(?<![a-z])react(?![a-z])",
    "transactions": r"\btransactions?\b|事务",
    "distributed_systems": r"distributed systems?|分布式",
    "retrieval": r"\b(?:rag|retrieval)\b|检索",
}
LEARNING = re.compile(
    r"\b(read|reading|learn\w*|stud\w*|course|tutorial|exposure|theory|familiar|watch\w*|video|book|example|hypothetical)\b|读|学习|学过|课程|教程|接触|了解|理论",
    re.I,
)
NEGATION = re.compile(
    r"\b(no|not|never|without|cannot|can't|haven't|didn't|don't|lack)\b|没|未|不会|不懂|并非|不能|不曾|无法|缺乏",
    re.I,
)
QUALIFIER = re.compile(
    r"\d|expert|advanced|senior|large.scale|high.availability|performance|optimi|精通|熟练|深入|多年|高可用|高并发|优化|调优|架构",
    re.I,
)


def topics(text):
    return {key for key, pattern in TOPICS.items() if re.search(pattern, text, re.I)}


def fact_mode(statement, excerpt=None):
    # Qualifiers anywhere in the submitted statement/context block promotion.
    text = statement + " " + (excerpt or "")
    if NEGATION.search(text):
        return "unclear"
    if LEARNING.search(text):
        return "learning"
    subject = "(?:" + "|".join(TOPICS.values()) + ")"
    english = rf"I (?:built|implemented|developed|deployed|operated|maintained|used|shipped|owned) (?:a |an |the )?{subject}(?: services?| applications?| projects?| systems?| databases?| containers?| APIs?)?(?: in production)?[.!]?"
    chinese = rf"(?:我|本人)(?:使用|用){subject}(?:开发|实现|构建|部署|维护)了?(?:服务|项目|系统|应用)[。！]?"
    if re.fullmatch(english, statement.strip(), re.I) or re.fullmatch(
        chinese, statement.strip(), re.I
    ):
        return "practice"
    return "unclear"


def grounded_relation(requirement, facts):
    needed = topics(requirement.job_evidence.quote)
    relevant = [f for f in facts if needed.intersection(topics(f.statement))]
    if not relevant:
        return "no_relevant_fact", "absent", ()
    modes = [fact_mode(f.statement, f.excerpt) for f in relevant]
    refs = tuple("pf-" + str(i + 1) for i, f in enumerate(facts) if f in relevant)
    if (
        "practice" in modes
        and any(NEGATION.search(f.statement) for f in relevant)
        and len(relevant) >= 2
    ):
        return "conflicting_facts", "conflicting", refs
    if "learning" in modes and "practice" not in modes and "unclear" not in modes:
        return "learning_or_exposure_only", "insufficient", refs
    subject = "(?:" + "|".join(TOPICS.values()) + ")"
    simple_requirement = re.fullmatch(
        rf"(?:[-*•]\s*)?(?:experience with |knowledge of )?{subject}(?: experience| knowledge| skills)?(?: required| preferred| is required)?[.!]?",
        requirement.job_evidence.quote.strip(),
        re.I,
    )
    simple_chinese = re.fullmatch(
        rf"(?:要求|需要|必须)?{subject}(?:经验|技能)?(?:优先|必备|要求)?[。！]?",
        requirement.job_evidence.quote.strip(),
        re.I,
    )
    if (
        not (simple_requirement or simple_chinese)
        or requirement.extraction_status != "extracted"
        or requirement.category not in {"skill", "experience", "domain_knowledge"}
        or QUALIFIER.search(requirement.job_evidence.quote)
        or len(needed) != 1
        or any(f.evidence_status != "self_reported" for f in relevant)
        or any(mode != "practice" for mode in modes)
    ):
        return "unclear_user_claim", "insufficient", refs
    # One short, positive practice clause is the supported direct-claim grammar.
    if any(
        len(topics(f.statement)) != 1
        or re.search(r"[;；。\n]|\bbut\b|但是|只是", f.statement, re.I)
        for f in relevant
    ):
        return "unclear_user_claim", "insufficient", refs
    return "direct_practice_claim", "self_reported", refs
