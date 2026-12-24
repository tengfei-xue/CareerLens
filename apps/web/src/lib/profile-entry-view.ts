/* 经历条目的「展示 / 录入」视图模型。
   新数据直接使用后端结构化字段；旧版本把结构编码进 description 的记录仍由兼容解析读取。 */

import type { ProfileEntry } from "./profile-api";

export type EntrySection = "work" | "projects" | "learning";
export type EntryFormat = "structured" | "bullets" | "paragraph";

export const ENTRY_FORMATS: Array<{ id: EntryFormat; label: string }> = [
  { id: "structured", label: "概述 + 要点" },
  { id: "bullets", label: "分条要点" },
  { id: "paragraph", label: "自由段落" },
];

export const DEGREES = ["本科", "硕士", "博士", "大专", "其他"] as const;

/* 字数上限取自原型；后端上限更宽（title 160 / organization 160 / description 2400），
   这里是更严的一道。 */
export const ENTRY_LIMITS = {
  title: 60,
  organization: 50,
  summary: 400,
  body: 2000,
  link: 120,
  tag: 24,
  tags: 12,
} as const;

export const BASICS_LIMITS = { city: 24, target: 40, summary: 600 } as const;

/** description 合计不得超过后端上限。 */
export const DESCRIPTION_LIMIT = 2400;

/* 简历里冒号前后常带空格（「项目描述 ：」），两种写法都要认。 */
const SUMMARY_HEAD = /^(?:项目描述|职责描述|职责概述|职责背景|工作职责|主要职责|核心职责|岗位职责|项目背景|背景概述|项目简介|在校概述|简介)\s*[：:]\s*(.*)$/;
const BULLET_HEAD = /^(?:工作内容|主要工作与成果|核心工作内容|主要工作|工作成果|核心成果|在校表现与荣誉|在校表现|荣誉)\s*[：:]\s*(.*)$/;
/* 只有小标题、没有冒号的一行：它开启要点段落，自身不作为要点。 */
const BULLET_HEADING = /^(?:工作内容|主要工作与成果|核心工作内容|主要工作|工作成果|核心成果|在校表现与荣誉|在校表现|荣誉|主要成果)$/;
const TAGS_HEAD = /^标签\s*[：:]\s*(.+)$/;
const DEGREE_HEAD = /^学历\s*[：:]\s*(.+)$/;
const LINK_HEAD = /^(?:链接|项目访问地址|项目地址|项目链接|在线地址|演示地址|代码地址|网址)\s*[：:]\s*(\S+)\s*$/;
const STACK_HEAD = /^(?:技术栈|技术关键词|关键技术|技术选型|所用技术|开发技术|主要技术|技术工具)\s*[：:]\s*(.+)$/;
/* 行首的明确项目符号：只有这些（以及空行）才切分新要点，其余行都是上一行的折行续写。
   「-」「*」后面必须跟空白，避免把「-5%」「*ptr」这类正文误判成条目；
   数字条目要求后面跟中文或字母，避免把「4.5 倍」「2026.06」当成序号。 */
const BULLET_MARK = /^(?:[-*]\s+|[•·▪▸◦‣]\s*|\d{1,2}\s*[.、)）]\s*(?=[\u3400-\u9fffA-Za-z])|[（(]\d{1,2}[)）]\s*|[①②③④⑤⑥⑦⑧⑨⑩]\s*)/;
const URL_PATTERN = /https?:\/\/[^\s，。；、)）】]+/g;

const CJK = /[\u3400-\u9fff\uf900-\ufaff]/;
/* 句末标点：上一行以它结尾，下一行才是新的一条；「；」不算，PDF 常在分句处折行。 */
const SENTENCE_END = /[。！？!?][”"』」）)]*$/;
const ASCII_END = /[A-Za-z]\.$/;
const DOTTED_TECH = /(?:next|node|vue|nuxt)\.js$/i;

/* 纯技术栈行由这些词组成；粘连词（Next.jsRedisPostgreSQL）靠它按最长前缀切开。 */
const TECH_TOKENS = [
  "Spring Boot", "Spring Cloud", "Spring MVC", "Spring Security", "Spring Data", "Spring",
  "Java", "JVM", "JUC", "MySQL", "PostgreSQL", "SQL", "NoSQL", "Redis", "RabbitMQ", "Kafka", "RocketMQ", "ActiveMQ",
  "FastAPI", "Flask", "Django", "Celery", "Python", "Go", "Golang", "Rust", "C++", "C#", "Kotlin", "Scala", "PHP",
  "TypeScript", "JavaScript", "Node.js", "Next.js", "Nuxt.js", "React", "Vue", "Vue3", "Angular", "Svelte", "jQuery",
  "Tailwind CSS", "Tailwind", "Bootstrap", "Sass", "Less", "Webpack", "Vite", "Rollup", "Babel", "ESLint", "Prettier",
  "HTML", "CSS", "SSE", "WebSocket", "GraphQL", "gRPC", "RESTful", "REST", "OAuth", "JWT", "SSO",
  "Docker", "Kubernetes", "K8s", "Linux", "Nginx", "Tomcat", "Netty", "Maven", "Gradle", "Git", "GitHub", "GitLab", "Jenkins",
  "MinIO", "OSS", "S3", "CDN", "Prometheus", "Grafana", "ELK", "Elasticsearch", "Logstash", "Kibana", "Filebeat",
  "LangChain", "LangGraph", "LangSmith", "LlamaIndex", "pgvector", "ChromaDB", "Milvus", "Pinecone", "FAISS", "Weaviate", "Qdrant",
  "RAG", "LLM", "Agent", "MCP", "BM25", "RRF", "Rerank", "Embedding", "Prompt", "OpenAI", "GPT", "Claude", "Qwen", "DeepSeek",
  "PyTorch", "TensorFlow", "Pandas", "NumPy", "Spark", "Flink", "Hadoop", "Hive", "ClickHouse", "MongoDB", "HBase",
  "MyBatis", "Hibernate", "JPA", "Flowable", "Activiti", "Quartz", "XXL-Job", "Sentinel", "Nacos", "Eureka", "Consul", "Zookeeper", "Dubbo", "Seata", "ShardingSphere",
  "Prisma", "SQLAlchemy", "Alembic", "Pydantic", "Uvicorn", "Gunicorn", "Playwright", "Selenium", "Scrapy",
  "RLS", "GIN", "HNSW", "Checkpoint", "Outbox", "TDD", "CI", "CD", "LLMOps", "MLOps", "AIOps",
  "Ant Design", "Element Plus", "shadcn/ui", "Radix", "Pinia", "Redux", "Zustand",
] as const;
const TECH_SORTED = [...TECH_TOKENS].sort((a, b) => b.length - a.length);
/* 粘连的技术词（Next.jsRedisPostgreSQL / JavaSpringBoot）只有这种连续字母数字串才会被拆。 */
const GLUED_RUN = /[A-Za-z][A-Za-z0-9+#.\-]*/g;

const SUMMARY_PREFIX: Record<EntrySection, string> = {
  work: "职责概述：",
  projects: "项目描述：",
  learning: "在校概述：",
};

function stripMark(value: string): string {
  return value.replace(BULLET_MARK, "").trim();
}

/** 折行留下的断字：「校企/ 校」这类在斜杠后多出来的空格，去掉后与下一行接回原词。链接行不动。 */
function fixFold(line: string): string {
  if (/https?:\/\//.test(line)) return line;
  return line.replace(/\/\s+(?=[\u3400-\u9fff])/g, "/");
}

/** 合并折行：中文与中文之间不加空格，英文/数字之间保留一个空格。
    中文后面接英文缩写（通过 Checkpointer）时也补一个空格，「校企/级」这类中文接中文的不补。 */
function joinLines(previous: string, next: string): string {
  if (!previous) return next;
  const left = previous[previous.length - 1]!;
  const right = next[0]!;
  const word = (value: string) => /[A-Za-z0-9]/.test(value);
  const spaced = word(left) && word(right) || CJK.test(left) && word(right) && /^[A-Z]/.test(next);
  return spaced ? `${previous} ${next}` : previous + next;
}

function endsSentence(line: string): boolean {
  if (SENTENCE_END.test(line)) return true;
  return ASCII_END.test(line) && !DOTTED_TECH.test(line);
}

/** 把一行（可能粘连的）英文串按已知技术词切开；整行都能切开才返回，否则原样不认。 */
function techTokens(line: string): string[] | null {
  const tokens: string[] = [];
  let index = 0;
  while (index < line.length) {
    if (/[\s、,，/|]+/.test(line[index]!)) { index++; continue; }
    const rest = line.slice(index).toLowerCase();
    const hit = TECH_SORTED.find((token) => rest.startsWith(token.toLowerCase()));
    if (!hit) return null;
    tokens.push(hit);
    index += hit.length;
  }
  return tokens.length ? tokens : null;
}

/** 纯技术栈行：没有中文、没有句子标点，且整行都能拆成已知技术词。 */
function isStackLine(line: string): boolean {
  if (line.length > 200 || CJK.test(line) || /[。，；：、,;!?()（）]/.test(line)) return false;
  const tokens = techTokens(line);
  return tokens !== null && tokens.length >= 2;
}

/** 粘连串按已知技术词切开（词内空格不算分隔，SpringBoot 也认）；必须整段都能切开且每个词都以大写开头。 */
function gluedTokens(run: string): string[] | null {
  const tokens: string[] = [];
  let index = 0;
  while (index < run.length) {
    if (!/[A-Z]/.test(run[index]!)) return null;
    const rest = run.slice(index).toLowerCase();
    const hit = TECH_SORTED.find((token) => rest.startsWith(token.toLowerCase().replace(/\s+/g, "")));
    if (!hit) return null;
    tokens.push(hit);
    index += hit.replace(/\s+/g, "").length;
  }
  return tokens.length >= 2 ? tokens : null;
}

/** 正文里粘连的技术词拆开成顿号分隔；认不出整段就原样不动，链接行不动。 */
function splitGlued(line: string): string {
  if (/https?:\/\//.test(line)) return line;
  return line.replace(GLUED_RUN, (run) => gluedTokens(run)?.join("、") ?? run);
}

/** 把一行技术栈搬进标签：重复的词并进已有标签。只要有一个词放不下（超长、已满 12 个），整行都留在正文里，不悄悄丢字。 */
function takeStack(line: string, current: string[]): string[] | null {
  const tokens = (techTokens(line) ?? line.split(/[、,，/|]+/)).map((token) => token.trim()).filter(Boolean);
  if (!tokens.length) return null;
  const next = [...current];
  for (const token of tokens) {
    if (token.length > ENTRY_LIMITS.tag || next.length >= ENTRY_LIMITS.tags) return null;
    if (!next.some((value) => value.toLowerCase() === token.toLowerCase())) next.push(token);
  }
  return next;
}

export function summaryPrefix(section: EntrySection): string {
  return SUMMARY_PREFIX[section];
}

export type DecodedDescription = {
  tags: string[];
  degree: string;
  link: string;
  summary: string;
  body: string[];
  /** 从纯技术栈行里提出来的标签（已并入 tags）。 */
  stack: string[];
  /** 被折行合并掉的行数：打开编辑抽屉时据此提示「已自动合并 N 处断行」。 */
  merged: number;
  format: EntryFormat;
};

/**
 * 从 description 里拆出结构，并顺手做完清洗：
 * - 只有行首出现明确项目符号或空行时才切新要点，其余行并回上一行（PDF 硬换行）；
 * - 纯技术栈行（或「技术栈：…」开头）整行提进 tags，绝不留在正文第一条要点里；
 * - 首段是无符号的完整描述、后面跟着分条内容时，自动判为「概述 + 要点」。
 * 清洗只折叠断行、搬动技术栈行，不丢正文文字。
 */
export function decodeDescription(description: string): DecodedDescription {
  const rawLines = description.split("\n").map((line) => fixFold(line.trim()));
  /* 没有任何条目信号（项目符号 / 「工作内容：」小标题）的正文是自由段落，不按句末拆条。 */
  const pointsHint = rawLines.some((line) => BULLET_MARK.test(line) || BULLET_HEAD.test(line) || BULLET_HEADING.test(line));
  const explicitMarks = rawLines.some((line) => BULLET_MARK.test(line));
  const tagParts: string[] = [];
  let stackParts: string[] = [];
  let degree = "";
  let link = "";
  const summaryParts: string[] = [];
  const body: string[] = [];
  const marked: boolean[] = [];
  let merged = 0;
  let current: { kind: "summary" | "body"; text: string } | null = null;
  let currentMarked = false;
  let mode: "none" | "summary" | "points" = "none";
  let explicitSummary = false;
  let pointsStarted = false;
  let markedSeen = false;
  let headSeen = false;
  /* 第一条正文如果是无符号的完整描述，后面又出现了分条内容，它就是概述。 */
  let leadBeforePoints = false;

  const close = () => {
    if (!current) return;
    if (current.kind === "summary") summaryParts.push(current.text);
    else { body.push(current.text); marked.push(currentMarked); }
    current = null;
  };
  const open = (kind: "summary" | "body", text: string, isMarked = false) => {
    close();
    current = { kind, text };
    currentMarked = isMarked;
  };

  for (const row of rawLines) {
    if (!row) {
      close();
      continue;
    }
    const tagsHead = TAGS_HEAD.exec(row);
    if (tagsHead) { tagParts.push(...tagsHead[1]!.split(/[、,，]/)); close(); continue; }
    const degreeHead = DEGREE_HEAD.exec(row);
    if (degreeHead) { degree = degreeHead[1]!.trim(); close(); continue; }
    const linkHead = LINK_HEAD.exec(row);
    if (linkHead) { link = linkHead[1]!.trim(); close(); if (mode === "summary") mode = "points"; continue; }
    const stackHead = STACK_HEAD.exec(row);
    if (stackHead) {
      const next = takeStack(stackHead[1]!, stackParts);
      if (next) { stackParts = next; close(); continue; }
    }
    const summaryHead = SUMMARY_HEAD.exec(row);
    if (summaryHead) {
      explicitSummary = true;
      mode = "summary";
      open("summary", summaryHead[1]?.trim() ?? "");
      continue;
    }
    const bulletHead = BULLET_HEAD.exec(row);
    if (bulletHead) {
      mode = "points";
      pointsStarted = true;
      headSeen = true;
      if (bulletHead[1]?.trim()) open("body", stripMark(bulletHead[1]!));
      else close();
      continue;
    }
    if (BULLET_HEADING.test(row)) { mode = "points"; pointsStarted = true; headSeen = true; close(); continue; }
    if (BULLET_MARK.test(row)) {
      mode = "points";
      pointsStarted = true;
      markedSeen = true;
      open("body", stripMark(row), true);
      continue;
    }
    if (isStackLine(row)) {
      const next = takeStack(row, stackParts);
      if (next) { stackParts = next; close(); continue; }
    }
    if (mode === "summary") {
      if (current) { current = { kind: "summary", text: joinLines(current.text, row) }; merged++; }
      else current = { kind: "summary", text: row };
      continue;
    }
    /* 存量数据里的条目符号被解析器抹掉了：只要这一段确实是分条内容，就按句末边界还原条目，
       否则整段会粘成一条。带明确符号的文本严格按符号切，不额外按句末拆。 */
    if (current && pointsHint && !explicitMarks && endsSentence(current.text)) {
      mode = "points";
      pointsStarted = true;
      open("body", row);
      continue;
    }
    /* 自由段落里，上一行已经说完一句话时保留这个换行（用户自己写的自然段），
       只有行尾停在词中间（PDF 硬折行）才并回上一行。 */
    if (current && !pointsHint && endsSentence(current.text)) {
      open(current.kind, row);
      continue;
    }
    if (current) {
      current = { kind: "body", text: joinLines(current.text, row) };
      merged++;
      continue;
    }
    if (mode === "none") leadBeforePoints = true;
    mode = "points";
    open("body", row);
  }
  close();

  const stack = stackParts;
  /* 显式「标签：」行是用户自己写的，原样全收：去重只去掉完全相同的重复项，不按上限丢词。 */
  const explicitTags = [...new Set(tagParts.map((tag) => tag.trim()).filter(Boolean))];
  const tags = [...explicitTags, ...stack];
  const explicit = summaryParts.filter(Boolean).join("\n");
  let summary = explicit;
  let format: EntryFormat;
  if (explicitSummary || explicit) {
    format = "structured";
  } else if (leadBeforePoints && pointsStarted && body.length > 1 && !marked[0] && body[0]!.length >= 16) {
    /* 首段是完整描述、后面跟着分条内容：概述 + 要点。 */
    format = "structured";
    summary = body.shift()!;
    marked.shift();
  } else if (markedSeen || headSeen || pointsHint) {
    format = "bullets";
  } else {
    format = "paragraph";
  }
  return {
    tags,
    degree,
    link,
    summary: summary.split("\n").map(splitGlued).join("\n"),
    body: body.map(splitGlued),
    stack,
    merged,
    format,
  };
}

/** 没有格式字段的旧数据按内容判断；认不出就按自由段落原样展示。 */
export function inferFormat(decoded: DecodedDescription): EntryFormat {
  return decoded.format;
}

/**
 * 把一段原始正文（简历解析结果、存量的旧脏数据）洗成标准编码：
 * 折行并回上一行、纯技术栈行搬进「标签：」、首段无符号描述识别成「概述 + 要点」。
 * 只折叠断行、搬动技术栈行、拆开粘连的技术词，不删正文文字；
 * 洗完超过后端上限时原样返回，不截断、不丢字。
 */
export function cleanDescription(description: string, section: EntrySection): { description: string; merged: number; stack: string[] } {
  const decoded = decodeDescription(description);
  const head: string[] = [];
  if (decoded.tags.length) head.push(`标签：${decoded.tags.join("、")}`);
  if (section === "learning" && decoded.degree) head.push(`学历：${decoded.degree}`);
  if (decoded.link) head.push(`链接：${decoded.link}`);
  if (decoded.format === "structured" && decoded.summary) head.push(summaryPrefix(section) + decoded.summary);
  const lines = decoded.format === "paragraph"
    ? decoded.body
    : decoded.body.map((line) => `- ${stripMark(line)}`).filter((line) => line !== "- ");
  const cleaned = [...head, ...lines].filter(Boolean).join("\n");
  if (!cleaned || cleaned.length > DESCRIPTION_LIMIT) return { description, merged: 0, stack: [] };
  return { description: cleaned, merged: decoded.merged, stack: decoded.stack };
}

export function parsePeriod(period: string): { startMonth: string; endMonth: string; isCurrent: boolean } {
  const value = period.trim();
  const months = value.match(/(\d{4})\s*[.年/-]\s*(\d{1,2})/g) ?? [];
  const toMonth = (raw: string | undefined) => {
    const match = raw ? /(\d{4})\s*[.年/-]\s*(\d{1,2})/.exec(raw) : null;
    if (!match) return "";
    const month = Number(match[2]);
    if (month < 1 || month > 12) return "";
    return `${match[1]}-${String(month).padStart(2, "0")}`;
  };
  const isCurrent = /至今|现在|present/i.test(value);
  return {
    startMonth: toMonth(months[0]),
    endMonth: isCurrent ? "" : toMonth(months[1]),
    isCurrent,
  };
}

export function formatPeriod(startMonth: string, endMonth: string, isCurrent: boolean): string {
  const show = (value: string) => value.replace("-", ".");
  const start = show(startMonth);
  const end = isCurrent ? "至今" : show(endMonth);
  if (start && end) return `${start} - ${end}`;
  return start || end;
}

export type EntryDraft = {
  id: string;
  title: string;
  organization: string;
  startMonth: string;
  endMonth: string;
  isCurrent: boolean;
  /* 旧数据里的时间写法解析不出年月时原样留着，用户没动年月就不改写它。 */
  rawPeriod: string;
  degree: string;
  link: string;
  tags: string[];
  format: EntryFormat;
  summary: string;
  body: string;
  /** 打开抽屉时自动合并的断行数与提走的技术栈标签：只用于提示，不参与保存。 */
  cleaned?: { merged: number; stack: string[] };
};

export function toDraft(entry: ProfileEntry, section: EntrySection): EntryDraft {
  const decoded = entry.format
    ? { tags: entry.tags ?? [], degree: entry.degree ?? "", link: entry.link ?? "", summary: entry.summary ?? "", body: entry.description.split("\n"), stack: [], merged: 0, format: entry.format }
    : decodeDescription(entry.description);
  const format = inferFormat(decoded);
  const period = parsePeriod(entry.period);
  const body = format === "paragraph"
    ? decoded.body.join("\n")
    : decoded.body.map(stripMark).join("\n");
  /* 抽屉里展示的是整理后的样子：技术栈行直接显示成标签，不再是一行正文。
     cleaned 只用来在抽屉里说明「这里替你整理过」，不参与保存。 */
  const cleaned = decoded.merged || decoded.stack.length ? { merged: decoded.merged, stack: decoded.stack } : undefined;
  return {
    id: entry.id,
    title: entry.title,
    organization: entry.organization,
    startMonth: period.startMonth,
    endMonth: period.endMonth,
    isCurrent: period.isCurrent,
    rawPeriod: entry.period,
    degree: section === "learning" ? decoded.degree : "",
    link: decoded.link,
    tags: decoded.tags,
    format,
    summary: format === "structured" ? decoded.summary : "",
    body,
    ...(cleaned ? { cleaned } : {}),
  };
}

export function emptyDraft(id: string, section: EntrySection): EntryDraft {
  return {
    id,
    title: "",
    organization: "",
    startMonth: "",
    endMonth: "",
    isCurrent: false,
    rawPeriod: "",
    degree: "",
    link: "",
    tags: [],
    format: section === "learning" ? "bullets" : "structured",
    summary: "",
    body: "",
  };
}

/** 组装 description：前缀行 + 概述行 + 正文行。 */
export function composeDescription(draft: EntryDraft, section: EntrySection): string {
  const head: string[] = [];
  if (draft.tags.length) head.push(`标签：${draft.tags.join("、")}`);
  if (section === "learning" && draft.degree) head.push(`学历：${draft.degree}`);
  if (draft.link.trim()) head.push(`链接：${draft.link.trim()}`);
  if (draft.format === "structured" && draft.summary.trim()) head.push(summaryPrefix(section) + draft.summary.trim());
  if (draft.format === "paragraph") {
    return [...head, draft.body.trim()].filter(Boolean).join("\n");
  }
  const bullets = draft.body.split("\n").map((line) => stripMark(line)).filter(Boolean);
  return [...head, ...bullets].join("\n");
}

export function fromDraft(draft: EntryDraft, section: EntrySection): ProfileEntry {
  /* 旧写法解析不出年月（如「2023 至今」）时原样保留，不拿「至今」两个字顶替。
     用户一旦动过起止时间，EntryDrawer 会把 rawPeriod 清空，这时才用结构化的结果。 */
  const structured = formatPeriod(draft.startMonth, draft.endMonth, draft.isCurrent);
  const period = !draft.startMonth && !draft.endMonth && draft.rawPeriod.trim() ? draft.rawPeriod.trim() : structured;
  return {
    id: draft.id,
    title: draft.title.trim(),
    organization: draft.organization.trim(),
    period: period.slice(0, 80),
    description: draft.body.split("\n").map((line) => stripMark(line)).filter(Boolean).join("\n"),
    format: draft.format,
    summary: draft.format === "structured" ? draft.summary.trim() : "",
    tags: draft.tags,
    degree: section === "learning" ? draft.degree : "",
    link: draft.link.trim(),
  };
}

export type EntryView = {
  format: EntryFormat;
  tags: string[];
  degree: string;
  link: string;
  summary: string;
  summaryLabel: string;
  bullets: string[];
  paragraph: string;
  /** 默认只展示 2 条要点，超过才出现展开按钮。 */
  visibleBullets: number;
  canToggle: boolean;
  collapsedLabel: string;
  expandedLabel: string;
  heading: string;
};

export function viewEntry(entry: ProfileEntry, section: EntrySection): EntryView {
  const decoded = entry.format
    ? { tags: entry.tags ?? [], degree: entry.degree ?? "", link: entry.link ?? "", summary: entry.summary ?? "", body: entry.description.split("\n"), stack: [], merged: 0, format: entry.format }
    : decodeDescription(entry.description);
  const format = inferFormat(decoded);
  const heading = section === "projects" ? "主要工作与成果" : section === "learning" ? "在校表现与荣誉" : "核心工作内容";
  const summaryLabel = section === "projects" ? "项目描述" : section === "learning" ? "在校概述" : "职责概述";
  if (format === "paragraph") {
    const paragraph = decoded.body.join("\n");
    return {
      format,
      tags: decoded.tags,
      degree: decoded.degree,
      link: decoded.link,
      summary: "",
      summaryLabel,
      bullets: [],
      paragraph,
      visibleBullets: 0,
      canToggle: paragraph.length > 120,
      collapsedLabel: "展开全文",
      expandedLabel: "收起",
      heading,
    };
  }
  const bullets = decoded.body.map(stripMark).filter(Boolean);
  return {
    format,
    tags: decoded.tags,
    degree: decoded.degree,
    link: decoded.link,
    summary: decoded.summary,
    summaryLabel,
    bullets,
    paragraph: "",
    visibleBullets: 2,
    canToggle: bullets.length > 2,
    collapsedLabel: format === "structured" ? `展开全部 ${bullets.length} 条工作内容` : `展开全部 ${bullets.length} 条要点`,
    expandedLabel: "收起",
    heading,
  };
}

export function entryTimeLabel(entry: ProfileEntry): string {
  const period = parsePeriod(entry.period);
  /* 解析不出任何年月时（如「2023 至今」）原样展示，不拿一个残缺的结果顶替。 */
  if (!period.startMonth && !period.endMonth) return entry.period.trim();
  return formatPeriod(period.startMonth, period.endMonth, period.isCurrent) || entry.period.trim();
}

export type TextPart = { text: string; href?: string };

/** 正文里的链接保持原文字，只把链接部分变成外链。 */
export function linkParts(line: string): TextPart[] {
  const parts: TextPart[] = [];
  let index = 0;
  for (const match of line.matchAll(URL_PATTERN)) {
    const start = match.index ?? 0;
    if (start > index) parts.push({ text: line.slice(index, start) });
    parts.push({ text: match[0], href: match[0] });
    index = start + match[0].length;
  }
  if (index < line.length) parts.push({ text: line.slice(index) });
  return parts.length ? parts : [{ text: line }];
}

/** 在线链接自动补齐 https://，只放行 http(s)。 */
export function externalHref(value: string): string {
  const raw = value.trim();
  if (!raw) return "";
  try {
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : "";
  } catch {
    return "";
  }
}

export type Completeness = { percent: number; parts: Array<{ label: string; done: boolean }> };

/** 档案完整度按真实字段算，不写死百分比。 */
export function profileCompleteness(profile: {
  basics: { city: string; target: string; summary: string };
  work: ProfileEntry[];
  projects: ProfileEntry[];
  learning: ProfileEntry[];
}): Completeness {
  const parts = [
    { label: "求职方向", done: Boolean(profile.basics.target.trim()), weight: 10 },
    { label: "所在城市", done: Boolean(profile.basics.city.trim()), weight: 5 },
    { label: "职业概况", done: Boolean(profile.basics.summary.trim()), weight: 15 },
    { label: "工作经历", done: profile.work.length > 0, weight: 25 },
    { label: "项目经历", done: profile.projects.length > 0, weight: 25 },
    { label: "教育经历", done: profile.learning.length > 0, weight: 20 },
  ];
  return {
    percent: parts.reduce((total, part) => total + (part.done ? part.weight : 0), 0),
    parts: parts.map(({ label, done }) => ({ label, done })),
  };
}
