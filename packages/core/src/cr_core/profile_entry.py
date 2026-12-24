"""Deterministic profile-entry cleaning and structured-field normalization.

The browser previously encoded summary/tags/degree/link and content format into
``description`` prefix lines. This module owns that decoding and cleaning on the
server so the structured fields are first-class and resume parsing stops leaving
hard line breaks and bare tech-stack lines in the body.
"""

import re

ENTRY_FORMATS = {"structured", "bullets", "paragraph"}
ENTRY_LIMITS = {"tag": 32, "tags": 12, "summary": 400, "link": 120}

SUMMARY_HEAD = re.compile(
    r"^(?:项目描述|职责描述|职责概述|职责背景|工作职责|主要职责|核心职责|岗位职责|项目背景|背景概述|"
    r"项目简介|在校概述|简介)\s*[：:]\s*(.*)$"
)
BULLET_HEAD = re.compile(
    r"^(?:工作内容|主要工作与成果|核心工作内容|主要工作|工作成果|核心成果|在校表现与荣誉|"
    r"在校表现|荣誉)\s*[：:]\s*(.*)$"
)
BULLET_HEADING = re.compile(
    r"^(?:工作内容|主要工作与成果|核心工作内容|主要工作|工作成果|核心成果|在校表现与荣誉|"
    r"在校表现|荣誉|主要成果)$"
)
TAGS_HEAD = re.compile(r"^标签\s*[：:]\s*(.+)$")
DEGREE_HEAD = re.compile(r"^学历\s*[：:]\s*(.+)$")
LINK_HEAD = re.compile(
    r"^(?:链接|项目访问地址|项目地址|项目链接|在线地址|演示地址|代码地址|网址)\s*[：:]\s*(\S+)\s*$"
)
STACK_HEAD = re.compile(
    r"^(?:技术栈|技术关键词|关键技术|技术选型|所用技术|开发技术|主要技术|技术工具)\s*[：:]\s*(.+)$"
)
BULLET_MARK = re.compile(
    r"^(?:[-*]\s+|[•·▪▸◦‣]\s*|\d{1,2}\s*[.、)）]\s*(?=[\u3400-\u9fffA-Za-z])|"
    r"[（(]\d{1,2}[)）]\s*|[①②③④⑤⑥⑦⑧⑨⑩]\s*)"
)
URL_PATTERN = re.compile(r"https?:\/\/[^\s，。；、)）】]+", re.IGNORECASE)
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
SENTENCE_END = re.compile(r"[。！？!?][”\"』」）)]*$")
ASCII_END = re.compile(r"[A-Za-z]\.$")
DOTTED_TECH = re.compile(r"(?:next|node|vue|nuxt)\.js$", re.IGNORECASE)
GLUED_RUN = re.compile(r"[A-Za-z][A-Za-z0-9+#.\-]*")

TECH_TOKENS = [
    "Spring Boot",
    "Spring Cloud",
    "Spring MVC",
    "Spring Security",
    "Spring Data",
    "Spring",
    "Java",
    "JVM",
    "JUC",
    "MySQL",
    "PostgreSQL",
    "SQL",
    "NoSQL",
    "Redis",
    "RabbitMQ",
    "Kafka",
    "RocketMQ",
    "ActiveMQ",
    "FastAPI",
    "Flask",
    "Django",
    "Celery",
    "Python",
    "Go",
    "Golang",
    "Rust",
    "C++",
    "C#",
    "Kotlin",
    "Scala",
    "PHP",
    "TypeScript",
    "JavaScript",
    "Node.js",
    "Next.js",
    "Nuxt.js",
    "React",
    "Vue",
    "Vue3",
    "Angular",
    "Svelte",
    "jQuery",
    "Tailwind CSS",
    "Tailwind",
    "Bootstrap",
    "Sass",
    "Less",
    "Webpack",
    "Vite",
    "Rollup",
    "Babel",
    "ESLint",
    "Prettier",
    "HTML",
    "CSS",
    "SSE",
    "WebSocket",
    "GraphQL",
    "gRPC",
    "RESTful",
    "REST",
    "OAuth",
    "JWT",
    "SSO",
    "Docker",
    "Kubernetes",
    "K8s",
    "Linux",
    "Nginx",
    "Tomcat",
    "Netty",
    "Maven",
    "Gradle",
    "Git",
    "GitHub",
    "GitLab",
    "Jenkins",
    "MinIO",
    "OSS",
    "S3",
    "CDN",
    "Prometheus",
    "Grafana",
    "ELK",
    "Elasticsearch",
    "Logstash",
    "Kibana",
    "Filebeat",
    "LangChain",
    "LangGraph",
    "LangSmith",
    "LlamaIndex",
    "pgvector",
    "ChromaDB",
    "Milvus",
    "Pinecone",
    "FAISS",
    "Weaviate",
    "Qdrant",
    "RAG",
    "LLM",
    "Agent",
    "MCP",
    "BM25",
    "RRF",
    "Rerank",
    "Embedding",
    "Prompt",
    "OpenAI",
    "GPT",
    "Claude",
    "Qwen",
    "DeepSeek",
    "PyTorch",
    "TensorFlow",
    "Pandas",
    "NumPy",
    "Spark",
    "Flink",
    "Hadoop",
    "Hive",
    "ClickHouse",
    "MongoDB",
    "HBase",
    "MyBatis",
    "Hibernate",
    "JPA",
    "Flowable",
    "Activiti",
    "Quartz",
    "XXL-Job",
    "Sentinel",
    "Nacos",
    "Eureka",
    "Consul",
    "Zookeeper",
    "Dubbo",
    "Seata",
    "ShardingSphere",
    "Prisma",
    "SQLAlchemy",
    "Alembic",
    "Pydantic",
    "Uvicorn",
    "Gunicorn",
    "Playwright",
    "Selenium",
    "Scrapy",
    "RLS",
    "GIN",
    "HNSW",
    "Checkpoint",
    "Outbox",
    "TDD",
    "CI",
    "CD",
    "LLMOps",
    "MLOps",
    "AIOps",
    "Ant Design",
    "Element Plus",
    "shadcn/ui",
    "Radix",
    "Pinia",
    "Redux",
    "Zustand",
]
TECH_SORTED = sorted(TECH_TOKENS, key=len, reverse=True)

SUMMARY_PREFIX = {"work": "职责概述：", "projects": "项目描述：", "learning": "在校概述："}


def _strip_mark(value: str) -> str:
    return BULLET_MARK.sub("", value).strip()


def _is_word(value: str) -> bool:
    return bool(re.match(r"[A-Za-z0-9]", value))


def _fix_fold(line: str) -> str:
    if URL_PATTERN.search(line):
        return line
    return re.sub(r"/\s+(?=[\u3400-\u9fff])", "/", line)


def _join_lines(previous: str, next_line: str) -> str:
    if not previous:
        return next_line
    left = previous[-1]
    right = next_line[0]
    word = _is_word
    spaced = (word(left) and word(right)) or (
        bool(CJK.match(left)) and word(right) and bool(re.match(r"[A-Z]", next_line))
    )
    return f"{previous} {next_line}" if spaced else previous + next_line


def _ends_sentence(line: str) -> bool:
    if SENTENCE_END.search(line):
        return True
    return bool(ASCII_END.search(line)) and not DOTTED_TECH.search(line)


def _tech_tokens(line: str) -> list[str] | None:
    tokens: list[str] = []
    index = 0
    lowered = line.lower()
    while index < len(line):
        if re.match(r"[\s、,，/|]+", line[index]):
            index += 1
            continue
        hit = next(
            (token for token in TECH_SORTED if lowered[index:].startswith(token.lower())), None
        )
        if hit is None:
            return None
        tokens.append(hit)
        index += len(hit)
    return tokens or None


def _is_stack_line(line: str) -> bool:
    if len(line) > 200 or CJK.search(line) or re.search(r"[。，；：、,;!?()（）]", line):
        return False
    tokens = _tech_tokens(line)
    return tokens is not None and len(tokens) >= 2


def _glued_tokens(run: str) -> list[str] | None:
    tokens: list[str] = []
    index = 0
    while index < len(run):
        if not run[index].isupper():
            return None
        rest = run[index:].lower()
        hit = next(
            (token for token in TECH_SORTED if rest.startswith(re.sub(r"\s+", "", token.lower()))),
            None,
        )
        if hit is None:
            return None
        tokens.append(hit)
        index += len(re.sub(r"\s+", "", hit))
    return tokens if len(tokens) >= 2 else None


def _split_glued(line: str) -> str:
    if URL_PATTERN.search(line):
        return line
    return GLUED_RUN.sub(lambda run: "、".join(_glued_tokens(run.group(0)) or [run.group(0)]), line)


def _take_stack(line: str, current: list[str]) -> list[str] | None:
    tokens = [
        token.strip()
        for token in (_tech_tokens(line) or re.split(r"[、,，/|]+", line))
        if token.strip()
    ]
    if not tokens:
        return None
    next_tags = list(current)
    for token in tokens:
        if len(token) > ENTRY_LIMITS["tag"] or len(next_tags) >= ENTRY_LIMITS["tags"]:
            return None
        if not any(value.lower() == token.lower() for value in next_tags):
            next_tags.append(token)
    return next_tags


def decode_description(description: str) -> dict:
    raw_lines = [_fix_fold(line.strip()) for line in description.split("\n")]
    points_hint = any(
        BULLET_MARK.match(line) or BULLET_HEAD.match(line) or BULLET_HEADING.match(line)
        for line in raw_lines
    )
    explicit_marks = any(BULLET_MARK.match(line) for line in raw_lines)
    tag_parts: list[str] = []
    stack_parts: list[str] = []
    degree = ""
    link = ""
    summary_parts: list[str] = []
    body: list[str] = []
    marked: list[bool] = []
    merged = 0
    current: dict | None = None
    current_marked = False
    mode = "none"
    explicit_summary = False
    points_started = False
    marked_seen = False
    head_seen = False
    lead_before_points = False

    def close():
        nonlocal current, current_marked
        if current is None:
            return
        if current["kind"] == "summary":
            summary_parts.append(current["text"])
        else:
            body.append(current["text"])
            marked.append(current_marked)
        current = None
        current_marked = False

    def open(kind, text, is_marked=False):
        nonlocal current, current_marked
        close()
        current = {"kind": kind, "text": text}
        current_marked = is_marked

    for row in raw_lines:
        if not row:
            close()
            continue
        tags_head = TAGS_HEAD.match(row)
        if tags_head:
            tag_parts.extend(re.split(r"[、,，]", tags_head.group(1)))
            close()
            continue
        degree_head = DEGREE_HEAD.match(row)
        if degree_head:
            degree = degree_head.group(1).strip()
            close()
            continue
        link_head = LINK_HEAD.match(row)
        if link_head:
            link = link_head.group(1).strip()
            close()
            if mode == "summary":
                mode = "points"
            continue
        stack_head = STACK_HEAD.match(row)
        if stack_head:
            next_tags = _take_stack(stack_head.group(1), stack_parts)
            if next_tags is not None:
                stack_parts = next_tags
                close()
                continue
        summary_head = SUMMARY_HEAD.match(row)
        if summary_head:
            explicit_summary = True
            mode = "summary"
            open("summary", (summary_head.group(1) or "").strip())
            continue
        bullet_head = BULLET_HEAD.match(row)
        if bullet_head:
            mode = "points"
            points_started = True
            head_seen = True
            if bullet_head.group(1).strip():
                open("body", _strip_mark(bullet_head.group(1)))
            else:
                close()
            continue
        if BULLET_HEADING.match(row):
            mode = "points"
            points_started = True
            head_seen = True
            close()
            continue
        if BULLET_MARK.match(row):
            mode = "points"
            points_started = True
            marked_seen = True
            open("body", _strip_mark(row), True)
            continue
        if _is_stack_line(row):
            next_tags = _take_stack(row, stack_parts)
            if next_tags is not None:
                stack_parts = next_tags
                close()
                continue
        if mode == "summary":
            if current is not None:
                current = {"kind": "summary", "text": _join_lines(current["text"], row)}
                merged += 1
            else:
                current = {"kind": "summary", "text": row}
            continue
        if (
            current is not None
            and points_hint
            and not explicit_marks
            and _ends_sentence(current["text"])
        ):
            mode = "points"
            points_started = True
            open("body", row)
            continue
        if current is not None and not points_hint and _ends_sentence(current["text"]):
            open(current["kind"], row)
            continue
        if current is not None:
            current = {"kind": "body", "text": _join_lines(current["text"], row)}
            merged += 1
            continue
        if mode == "none":
            lead_before_points = True
        mode = "points"
        open("body", row)
    close()

    explicit_tags = list(dict.fromkeys(tag.strip() for tag in tag_parts if tag.strip()))
    tags = explicit_tags + stack_parts
    explicit = "\n".join(part for part in summary_parts if part)
    summary = explicit
    if explicit_summary or explicit:
        format = "structured"
    elif (
        lead_before_points
        and points_started
        and len(body) > 1
        and not marked[0]
        and len(body[0]) >= 16
    ):
        format = "structured"
        summary = body.pop(0)
        marked.pop(0)
    elif marked_seen or head_seen or points_hint:
        format = "bullets"
    else:
        format = "paragraph"
    return {
        "tags": tags,
        "degree": degree,
        "link": link,
        "summary": "\n".join(_split_glued(part) for part in summary.split("\n")),
        "body": [_split_glued(line) for line in body],
        "stack": stack_parts,
        "merged": merged,
        "format": format,
    }


def clean_description(description: str, section: str) -> dict:
    decoded = decode_description(description)
    head: list[str] = []
    if decoded["tags"]:
        head.append("标签：" + "、".join(decoded["tags"]))
    if section == "learning" and decoded["degree"]:
        head.append("学历：" + decoded["degree"])
    if decoded["link"]:
        head.append("链接：" + decoded["link"])
    if decoded["format"] == "structured" and decoded["summary"]:
        head.append(SUMMARY_PREFIX.get(section, "") + decoded["summary"])
    if decoded["format"] == "paragraph":
        lines = decoded["body"]
    else:
        lines = [f"- {_strip_mark(line)}" for line in decoded["body"]]
        lines = [line for line in lines if line != "- "]
    cleaned = "\n".join(part for part in [*head, *lines] if part)
    if not cleaned or len(cleaned) > 2400:
        return {"description": description, "merged": 0, "stack": []}
    return {"description": cleaned, "merged": decoded["merged"], "stack": decoded["stack"]}


def normalize_entry(entry: dict, section: str, *, strict: bool = True) -> dict:
    """Return an entry with first-class structured fields and a cleaned body."""
    normalized = dict(entry)
    has_structure = any(
        key in normalized for key in ("format", "summary", "tags", "degree", "link")
    )
    description = normalized.get("description", "")
    if has_structure:
        format = normalized.get("format") or "paragraph"
        if format not in ENTRY_FORMATS:
            if strict:
                raise ValueError("invalid entry format")
            format = "paragraph"
        normalized["format"] = format
        normalized.setdefault("summary", "")
        normalized.setdefault("tags", [])
        normalized.setdefault("degree", "")
        normalized.setdefault("link", "")
        embedded = [
            row
            for row in description.split("\n")
            if row.strip()
            and (
                SUMMARY_HEAD.match(row.strip())
                or TAGS_HEAD.match(row.strip())
                or DEGREE_HEAD.match(row.strip())
                or LINK_HEAD.match(row.strip())
                or STACK_HEAD.match(row.strip())
                or BULLET_HEAD.match(row.strip())
                or BULLET_HEADING.match(row.strip())
            )
        ]
        if embedded:
            decoded = decode_description(description)
            body = "\n".join(decoded["body"])
            if not str(normalized["summary"]).strip():
                normalized["summary"] = decoded["summary"]
            normalized["tags"] = [
                *normalized["tags"],
                *(tag for tag in decoded["tags"] if tag not in normalized["tags"]),
            ]
            if not str(normalized["degree"]).strip():
                normalized["degree"] = decoded["degree"]
            if not str(normalized["link"]).strip():
                normalized["link"] = decoded["link"]
        else:
            body = description
    else:
        decoded = decode_description(description)
        normalized["format"] = decoded["format"]
        normalized["summary"] = decoded["summary"]
        normalized["tags"] = decoded["tags"]
        normalized["degree"] = decoded["degree"]
        normalized["link"] = decoded["link"]
        body = "\n".join(decoded["body"])
    tags = [str(tag).strip() for tag in normalized["tags"] if str(tag).strip()]
    if len(tags) > ENTRY_LIMITS["tags"] or any(len(tag) > ENTRY_LIMITS["tag"] for tag in tags):
        if strict:
            raise ValueError("invalid entry tags")
        tags = tags[: ENTRY_LIMITS["tags"]]
        tags = [tag for tag in tags if len(tag) <= ENTRY_LIMITS["tag"]]
    normalized["tags"] = list(dict.fromkeys(tags))
    normalized["description"] = body.strip()
    return normalized


def normalize_profile_content(content: dict, *, strict: bool = True) -> dict:
    normalized = dict(content)
    for key in ("work", "projects", "learning"):
        if key in content:
            normalized[key] = [
                normalize_entry(entry, key, strict=strict) for entry in content[key]
            ]
    return normalized
