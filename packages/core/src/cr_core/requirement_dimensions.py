"""Standard ability dimensions for cross-role requirement aggregation.

Classification is deterministic and lexical. Anything that does not name a
technical capability stays in ``other`` so degree, graduation year or soft
skill boilerplate can never be counted as an ability dimension.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

DIMENSIONS: tuple[dict[str, object], ...] = (
    {
        "id": "ai",
        "label": "AI / Agent 工程",
        "short": "AI / Agent",
        "keywords": (
            "AI",
            "LLM",
            "Agent",
            "RAG",
            "LangChain",
            "LangGraph",
            "PyTorch",
            "TensorFlow",
            "大模型",
            "人工智能",
            "机器学习",
            "深度学习",
            "智能体",
            "向量",
            "提示词",
            "多模态",
        ),
    },
    {
        "id": "mq",
        "label": "消息队列与异步",
        "short": "消息队列",
        "keywords": (
            "Kafka",
            "RabbitMQ",
            "RocketMQ",
            "Celery",
            "消息队列",
            "异步",
            "削峰",
            "死信",
            "幂等",
            "延迟队列",
        ),
    },
    {
        "id": "db",
        "label": "数据库与缓存",
        "short": "数据库/缓存",
        "keywords": (
            "MySQL",
            "PostgreSQL",
            "Oracle",
            "SQL",
            "Redis",
            "MongoDB",
            "Elasticsearch",
            "HBase",
            "数据库",
            "索引",
            "事务",
            "缓存",
            "分库分表",
            "读写分离",
        ),
    },
    {
        "id": "dist",
        "label": "分布式与高并发",
        "short": "分布式/并发",
        "keywords": (
            "Dubbo",
            "gRPC",
            "Netty",
            "RPC",
            "分布式",
            "高并发",
            "并发",
            "多线程",
            "限流",
            "熔断",
            "降级",
            "负载均衡",
            "集群",
            "高可用",
            "一致性",
            "容灾",
        ),
    },
    {
        "id": "sys",
        "label": "系统设计与排查",
        "short": "系统设计",
        "keywords": (
            "JVM",
            "GC",
            "Linux",
            "Docker",
            "Kubernetes",
            "K8s",
            "Nginx",
            "Prometheus",
            "Git",
            "Maven",
            "系统设计",
            "架构",
            "排查",
            "调优",
            "性能",
            "监控",
            "告警",
            "可观测",
            "日志",
            "容量",
            "压测",
            "故障",
            "数据结构",
            "算法",
            "操作系统",
            "计算机网络",
            "设计模式",
            "测试",
        ),
    },
    {
        "id": "backend",
        "label": "后端语言与框架",
        "short": "后端框架",
        "keywords": (
            "Java",
            "Go",
            "Golang",
            "Python",
            "C++",
            "C#",
            "TypeScript",
            "JavaScript",
            "Node.js",
            "Rust",
            "Spring Boot",
            "Spring Cloud",
            "Spring MVC",
            "Spring",
            "MyBatis",
            "FastAPI",
            "Django",
            "Hibernate",
            "后端",
            "服务端",
            "微服务",
            "框架",
            "编程语言",
            "面向对象",
            "集合",
            "接口开发",
            "REST",
            "API",
        ),
    },
)

DIMENSION_LABELS: dict[str, str] = {item["id"]: item["label"] for item in DIMENSIONS}
DIMENSION_LABELS["other"] = "其他要求"
DIMENSION_SHORTS: dict[str, str] = {item["id"]: item["short"] for item in DIMENSIONS}
DIMENSION_SHORTS["other"] = "其他"


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    escaped = re.escape(keyword)
    if keyword.isascii():
        return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)
    return re.compile(escaped)


_COMPILED: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (str(item["id"]), tuple(_keyword_pattern(str(word)) for word in item["keywords"]))
    for item in DIMENSIONS
)

SOFT_SKILL_TERMS: tuple[str, ...] = (
    "上进心",
    "责任心",
    "团队精神",
    "团队协作",
    "团队合作",
    "善于沟通",
    "沟通能力",
    "表达能力",
    "学习适应能力",
    "自我驱动",
    "抗压",
    "积极主动",
    "吃苦耐劳",
    "踏实",
    "性格开朗",
    "乐观",
    "敬业",
    "执行力",
    "协调能力",
    "亲和力",
    "服从安排",
)
NON_ACTIONABLE_TERMS: frozenset[str] = frozenset(
    {
        "个人素质",
        "加分项",
        "公司亮点",
        "岗位福利",
        "福利待遇",
        "工作时间",
        "工作地点",
        "投递方式",
        "面试流程",
        "其他说明",
        "岗位职责",
        "任职要求",
        "职位描述",
        "岗位描述",
    }
)
_ACTION_VERBS = re.compile(
    r"负责|参与|熟悉|精通|掌握|理解|了解|具备|具有|能够|使用|开发|设计|实现|维护|优化|"
    r"搭建|部署|编写|完成|独立|优先|擅长|有.{0,6}经验|学历|专业|以上"
)
_CONSTRAINT_PATTERN = re.compile(
    r"(?:本科|硕士|博士|大专|研究生|学历|学位|届|应届|毕业|专业|年龄|周岁|证书|"
    r"英语|CET|四六级|年以上|工作经验|实习经验)"
)


def is_soft_skill_requirement(text: str) -> bool:
    """Exclude pure soft-skill boilerplate that cannot be practiced or verified."""
    normalized = re.sub(r"\s+", "", text)
    if re.search(r"[A-Za-z0-9]", normalized):
        return False
    if any(term in normalized for term in SOFT_SKILL_TERMS):
        return True
    stripped = re.sub(r"[【】（）()：:\s]", "", normalized)
    if stripped in NON_ACTIONABLE_TERMS:
        return True
    return len(normalized) <= 16 and _ACTION_VERBS.search(normalized) is None


def classify_dimension(text: str, skills: Iterable[str] = ()) -> str:
    haystack = f"{text} {' '.join(skills)}"
    for dimension_id, patterns in _COMPILED:
        if any(pattern.search(haystack) for pattern in patterns):
            return dimension_id
    return "other"


def is_constraint_requirement(text: str, dimension: str) -> bool:
    """Degree, graduation year or tenure gates are not practice dimensions."""
    return dimension == "other" and _CONSTRAINT_PATTERN.search(text) is not None


def dimension_label(dimension_id: str) -> str:
    return DIMENSION_LABELS.get(dimension_id, DIMENSION_LABELS["other"])


def dimension_short(dimension_id: str) -> str:
    return DIMENSION_SHORTS.get(dimension_id, DIMENSION_SHORTS["other"])
