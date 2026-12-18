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


# Version 2 adds explicit, conservative rules for common non-technical job
# requirements while keeping the original matcher intact for persisted reports.
EXTRA_SIGNALS = {
    "communication": r"\bcommunicat(?:e|ion|ing)\b|沟通|表达",
    "cross_functional": r"cross[- ](?:functional|team)|跨部门|跨团队|跨职能",
    "collaboration": r"\bcollaborat\w*\b|协作|配合",
    "teamwork": r"\bteamwork\b|团队合作|团队协作",
    "leadership": r"\bleadership\b|领导力|团队管理|带团队|管理团队",
    "project_management": r"\bproject management\b|项目管理|推进项目",
    "requirements_analysis": r"\brequirements? (?:analysis|gathering)\b|需求分析|需求梳理",
    "testing": r"\b(?:software|quality|qa) testing\b|\bqa\b|软件测试|测试验证|质量保障",
    "documentation": r"\btechnical writing\b|\bdocumentation\b|技术写作|技术文档|文档编写",
    "data_analysis": r"\bdata analysis\b|数据分析|分析数据|指标分析",
    "customer_support": r"\bcustomer (?:support|success)\b|客户支持|客户成功|客户服务",
    "operations": r"\b(?:business|product|site) operations\b|业务运营|产品运营|站点运营",
    "ownership": r"\bownership\b|owner意识|责任心|担当",
    "problem_solving": r"\bproblem[- ]solving\b|解决问题|问题排查|排查问题",
    "training": r"\btraining\b|\bmentoring\b|培训|带教|指导新人",
}
SIGNALS_V2 = {**TOPICS, **EXTRA_SIGNALS}

_PRACTICE_EN = (
    r"built|implemented|developed|deployed|operated|maintained|used|shipped|owned|led|"
    r"managed|designed|coordinated|organized|completed|improved|tested|wrote|documented|"
    r"supported|delivered|created|launched|migrated|analyzed|analysed|automated|configured|"
    r"trained|mentored|conducted|planned|executed"
)
_PRACTICE_ZH = (
    r"负责|参与|完成|主导|组织|推动|推进|开发|实现|构建|部署|维护|使用|管理|协调|设计|"
    r"编写|撰写|测试|交付|支持|运营|分析|优化|培训|带教|指导|执行"
)
_FUTURE = re.compile(
    r"\b(?:plan|planning|will|would like|hope|want|intend|going to)\b|"
    r"打算|计划|准备|希望|想要|将来|未来",
    re.I,
)
_THIRD_PARTY = re.compile(
    r"\b(?:my colleague|a colleague|someone|another person)\b|同事|别人|他人",
    re.I,
)
_NEGATION_V2 = re.compile(
    r"\b(?:no|not|never|without|cannot|can't|haven't|didn't|don't|lack)\b|"
    r"没|未|不会|不懂|并非|不能|不曾|无法|缺乏|"
    r"不(?:负责|参与|使用|主导|承担|完成|具备|熟悉|了解)",
    re.I,
)
_DEGREE_LEVELS = (
    (4, re.compile(r"博士|\bph\.?\s*d\b|\bdoctorate\b", re.I)),
    (3, re.compile(r"硕士|研究生|\bmaster(?:'s)?\b", re.I)),
    (2, re.compile(r"本科|学士|\bbachelor(?:'s)?\b", re.I)),
    (1, re.compile(r"大专|专科|\bassociate(?:'s)?\b", re.I)),
)
_YEARS_REQUIREMENT = re.compile(
    r"(?<![\d.])(\d{1,2})\s*年\s*(?:以上|及以上|或以上)?\s*"
    r"(?:(?:相关|软件|后端|前端|开发|研发|项目|工作|从业|行业|工程|实践|技术|的)\s*){0,5}经验"
    r"|(?<![\d.])(\d{1,2})\+?\s*(?:years?|yrs?)(?:\s+of)?"
    r"(?:\s+(?:relevant|professional|work|software|engineering|development)\s*){0,5}experience",
    re.I,
)
_DATE_RANGE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})(?:[./年](\d{1,2})月?)?"
    r"\s*(?:-|–|—|~|至|到|to)\s*"
    r"((?:19|20)\d{2})(?:[./年](\d{1,2})月?)?",
    re.I,
)
_WORK_CUE = re.compile(
    r"工作|任职|在职|实习|公司|企业|集团|岗位|职位|工程师|开发|研发|项目|团队|"
    r"\b(?:intern|engineer|developer|analyst|manager|consultant|company|worked|working|employment)\b",
    re.I,
)
_EDUCATION_CUE = re.compile(
    r"大学|学院|学校|本科|专科|硕士|博士|研究生|"
    r"\b(?:education|university|college|school|degree|bachelor|master|phd)\b",
    re.I,
)
_SCOPE_NOISE = re.compile(
    r"\b(?:required|preferred|must|mandatory|minimum|at least|experience|experiences|"
    r"knowledge|skills?|abilities?|ability|strong|good|excellent|solid|proven|"
    r"familiarity|familiar|understanding|working|hands[- ]on|related|relevant|"
    r"professional|work|years?|plus|bonus|nice to have|and|or|with|in|of|the|a|an|"
    r"to|for|is|are)\b|"
    r"要求|需要|必须|具备|具有|掌握|熟悉|了解|精通|优先|加分|良好|优秀|较强|扎实|"
    r"相关|能力|经验|技能|知识|工作|项目|至少|以上|及以上|以及|并且|或者|或|和|与|及|"
    r"学历|水平|背景|精神|态度|意识|的|者",
    re.I,
)


def signals_v2(text):
    return {key for key, pattern in SIGNALS_V2.items() if re.search(pattern, text, re.I)}


def _degree_requirements(text):
    return {rank for rank, pattern in _DEGREE_LEVELS if pattern.search(text)}


def _year_requirements(text):
    values = []
    for match in _YEARS_REQUIREMENT.finditer(text):
        raw = next((part for part in match.groups() if part), None)
        if raw is not None:
            values.append(int(raw))
    return values


def _fact_years(statement):
    explicit = _year_requirements(statement)
    dates = []
    for segment in re.split(r"[，,；;\n]+", statement):
        if not _WORK_CUE.search(segment) or _EDUCATION_CUE.search(segment):
            continue
        for match in _DATE_RANGE.finditer(segment):
            start_year, start_month, end_year, end_month = match.groups()
            start = int(start_year) * 12 + (int(start_month or 1) - 1)
            end = int(end_year) * 12 + (int(end_month or 1) - 1)
            if start < end and end - start <= 720:
                dates.append((end - start) // 12)
    return tuple(explicit + dates)


def _scope_remainder(text, *, remove_signals=True):
    remainder = text
    if remove_signals:
        while True:
            matches = [
                match
                for pattern in SIGNALS_V2.values()
                if (match := re.search(pattern, remainder, re.I)) is not None
            ]
            if not matches:
                break
            longest = max(matches, key=lambda match: len(match.group(0)))
            remainder = remainder[: longest.start()] + " " + remainder[longest.end() :]
    for _, pattern in _DEGREE_LEVELS:
        remainder = pattern.sub(" ", remainder)
    remainder = _YEARS_REQUIREMENT.sub(" ", remainder)
    remainder = _SCOPE_NOISE.sub(" ", remainder)
    return re.sub(r"[\W_]+", "", remainder, flags=re.UNICODE)


def _constraint_result(requirement, facts):
    quote = requirement.job_evidence.quote
    degrees = _degree_requirements(quote)
    years = _year_requirements(quote)
    if not degrees and not years:
        return None
    if _scope_remainder(quote, remove_signals=False):
        return None

    degree_refs = []
    year_refs = []
    degree_ok = not degrees
    year_ok = not years
    for index, fact in enumerate(facts, 1):
        if fact.evidence_status != "self_reported":
            continue
        fact_degrees = _degree_requirements(fact.statement)
        if degrees and fact_degrees:
            degree_refs.append(index)
            degree_ok = (
                degree_ok or min(degrees) in fact_degrees or max(fact_degrees) > min(degrees)
            )
        fact_years = _fact_years(fact.statement)
        if years and fact_years:
            year_refs.append(index)
            year_ok = year_ok or max(fact_years) >= min(years)

    refs = tuple(f"pf-{index}" for index in sorted(set(degree_refs + year_refs)))
    if not refs:
        return "no_relevant_fact", "absent", ()
    if degree_ok and year_ok:
        return "direct_practice_claim", "self_reported", refs
    return "unclear_user_claim", "insufficient", refs


def _clauses(text):
    return [
        part.strip()
        for part in re.split(
            r"[;；。！？\n]+|\b(?:but|however)\b|但是|不过",
            text,
            flags=re.I,
        )
        if part.strip()
    ]


def _near_practice(clause, pattern):
    if re.search(r"\bI\b|\bI've\b", clause, re.I):
        between = r"(?:(?!\band\b|[.;，；。]).){0,80}?"
        if re.search(rf"\b(?:{_PRACTICE_EN})\b{between}{pattern}", clause, re.I):
            return True
        if re.search(
            rf"{pattern}(?:(?!\band\b|[.;，；。]).){{0,48}}\b(?:{_PRACTICE_EN})\b",
            clause,
            re.I,
        ):
            return True
    if re.search(rf"(?:{_PRACTICE_ZH})[^，。；;]{{0,24}}{pattern}", clause, re.I):
        return True
    if re.search(rf"{pattern}[^，。；;]{{0,18}}(?:{_PRACTICE_ZH})", clause, re.I):
        return True
    return bool(
        re.match(rf"^\s*(?:{_PRACTICE_EN})\b", clause, re.I) and re.search(pattern, clause, re.I)
    )


def _fact_practice(statement, needed):
    practised = set()
    learning = False
    negative = False
    mentioned = signals_v2(statement) & needed
    if not mentioned:
        return practised, learning, negative
    for clause in _clauses(statement):
        present = signals_v2(clause) & needed
        if not present:
            continue
        if _NEGATION_V2.search(clause):
            negative = True
            continue
        if LEARNING.search(clause):
            learning = True
            continue
        if _FUTURE.search(clause) or _THIRD_PARTY.search(clause):
            continue
        for key in present:
            if _near_practice(clause, SIGNALS_V2[key]):
                practised.add(key)
    return practised, learning, negative


def grounded_relation_v2(requirement, facts):
    constraint = _constraint_result(requirement, facts)
    if constraint is not None:
        return constraint

    needed = signals_v2(requirement.job_evidence.quote)
    relevant = [f for f in facts if signals_v2(f.statement) & needed]
    if not needed or not relevant:
        return "no_relevant_fact", "absent", ()

    refs = tuple(f"pf-{index}" for index, fact in enumerate(facts, 1) if fact in relevant)
    practiced = set()
    learning = False
    negative = False
    for fact in relevant:
        if fact.evidence_status != "self_reported":
            continue
        fact_practice, fact_learning, fact_negative = _fact_practice(fact.statement, needed)
        practiced.update(fact_practice)
        learning = learning or fact_learning
        negative = negative or fact_negative

    if practiced and negative:
        return "conflicting_facts", "conflicting", refs
    if not practiced:
        if learning:
            return "learning_or_exposure_only", "insufficient", refs
        return "unclear_user_claim", "insufficient", refs
    if (
        not needed.issubset(practiced)
        or requirement.extraction_status != "extracted"
        or requirement.category
        not in {"skill", "experience", "domain_knowledge", "constraint", "responsibility"}
        or QUALIFIER.search(requirement.job_evidence.quote)
        or _scope_remainder(requirement.job_evidence.quote)
    ):
        return "unclear_user_claim", "insufficient", refs
    return "direct_practice_claim", "self_reported", refs
