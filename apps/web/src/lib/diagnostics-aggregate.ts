/* 岗位匹配页的跨岗位聚合：把每个已保存岗位的真实对照结果（profile-comparison）
   折算成「能力维度覆盖」「横向对照矩阵」「跨岗位短板」与 KPI。
   后端没有跨岗位维度聚合、没有短板建议文案，这里全部基于真实要求条目实时计算：
   认不出的要求归入「其他要求」，不编造维度得分。 */

import { isSoftSkillRequirement, matchRows, type RoleMatchRow } from "./role-view.ts";
import { matchPercent, requirementHits } from "./role-match.ts";
import type { RoleRequirement } from "./roles-api.ts";

export type DimensionId = "ai" | "mq" | "db" | "dist" | "sys" | "backend" | "other";

type DimensionDef = {
  id: DimensionId;
  label: string;
  short: string;
  patterns: readonly RegExp[];
};

/* 纯 ASCII 关键词要求词边界：否则「Go」会命中「Golang」以外的词，「AI」会命中「Tailwind」里的 ai。 */
function token(keyword: string): RegExp {
  const escaped = keyword.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return /^[\x20-\x7e]+$/.test(keyword)
    ? new RegExp(`(?<![A-Za-z0-9])${escaped}(?![A-Za-z0-9])`, "i")
    : new RegExp(escaped);
}

/* 顺序即归类优先级：越具体的技能越先认，认不出才落到「其他要求」。 */
export const DIMENSIONS: readonly DimensionDef[] = [
  {
    id: "ai",
    label: "AI / Agent 工程",
    short: "AI / Agent",
    patterns: [
      "AI", "LLM", "Agent", "RAG", "LangChain", "LangGraph", "PyTorch", "TensorFlow",
      "大模型", "人工智能", "机器学习", "深度学习", "智能体", "向量", "提示词", "多模态",
    ].map(token),
  },
  {
    id: "mq",
    label: "消息队列与异步",
    short: "消息队列",
    patterns: [
      "Kafka", "RabbitMQ", "RocketMQ", "Celery", "消息队列", "异步", "削峰", "死信", "幂等", "延迟队列",
    ].map(token),
  },
  {
    id: "db",
    label: "数据库与缓存",
    short: "数据库/缓存",
    patterns: [
      "MySQL", "PostgreSQL", "Oracle", "SQL", "Redis", "MongoDB", "Elasticsearch", "HBase",
      "数据库", "索引", "事务", "缓存", "分库分表", "读写分离",
    ].map(token),
  },
  {
    id: "dist",
    label: "分布式与高并发",
    short: "分布式/并发",
    patterns: [
      "Dubbo", "gRPC", "Netty", "RPC", "分布式", "高并发", "并发", "多线程", "限流", "熔断",
      "降级", "负载均衡", "集群", "高可用", "一致性", "容灾",
    ].map(token),
  },
  {
    id: "sys",
    label: "系统设计与排查",
    short: "系统设计",
    patterns: [
      "JVM", "GC", "Linux", "Docker", "Kubernetes", "K8s", "Nginx", "Prometheus", "Git", "Maven",
      "系统设计", "架构", "排查", "调优", "性能", "监控", "告警", "可观测", "日志", "容量",
      "压测", "故障", "数据结构", "算法", "操作系统", "计算机网络", "设计模式", "测试",
    ].map(token),
  },
  {
    id: "backend",
    label: "后端语言与框架",
    short: "后端框架",
    patterns: [
      "Java", "Go", "Golang", "Python", "C++", "C#", "TypeScript", "JavaScript", "Node.js", "Rust",
      "Spring Boot", "Spring Cloud", "Spring MVC", "Spring", "MyBatis", "FastAPI", "Django", "Hibernate",
      "后端", "服务端", "微服务", "框架", "编程语言", "面向对象", "集合", "接口开发", "REST", "API",
    ].map(token),
  },
  {
    id: "other",
    label: "其他要求",
    short: "其他",
    patterns: [],
  },
];

const DIMENSION_BY_ID = new Map(DIMENSIONS.map((dimension) => [dimension.id, dimension]));

export function dimensionLabel(id: DimensionId): string {
  return DIMENSION_BY_ID.get(id)?.label ?? "其他要求";
}

export function dimensionShort(id: DimensionId): string {
  return DIMENSION_BY_ID.get(id)?.short ?? "其他";
}

/* 一条要求归到哪个维度：只在原文与对照识别出的技能名里找，找不到就是「其他要求」。 */
export function classifyRequirement(item: RoleRequirement): DimensionId {
  const haystack = `${item.text} ${(item.skill_coverage ?? []).map((skill) => skill.name).join(" ")}`;
  for (const dimension of DIMENSIONS) {
    if (dimension.patterns.some((pattern) => pattern.test(haystack))) return dimension.id;
  }
  return "other";
}

export type CellLevel = "strong" | "partial" | "gap" | "na";

export type DimensionCell = {
  dimension: DimensionId;
  level: CellLevel;
  rows: RoleMatchRow[];
  hits: number;
  gaps: number;
};

export type ComparisonState = "loading" | "ready" | "failed" | "unavailable";

export type RoleDiagnosticInput = {
  roleId: string;
  title: string;
  company: string | null;
  location: string | null;
  /** 看板列名：关注中 / 准备中 / 已就绪。 */
  status: string;
  requirements: readonly RoleRequirement[];
  comparison: ComparisonState;
};

export type RoleDiagnostic = RoleDiagnosticInput & {
  score: number | null;
  hits: number;
  gaps: number;
  total: number;
  cells: Record<DimensionId, DimensionCell>;
};

function emptyCells(): Record<DimensionId, DimensionCell> {
  const cells = {} as Record<DimensionId, DimensionCell>;
  for (const dimension of DIMENSIONS) {
    cells[dimension.id] = { dimension: dimension.id, level: "na", rows: [], hits: 0, gaps: 0 };
  }
  return cells;
}

/* 单元格状态只由真实要求条目决定：
   没有要求 = 未要求；全部命中 = 强命中；部分命中 = 基本匹配；一条都没命中 = 待补充。 */
export function roleDiagnostic(input: RoleDiagnosticInput): RoleDiagnostic {
  const cells = emptyCells();
  const rows = matchRows(input.requirements, input.roleId);
  input.requirements.forEach((item, index) => {
    const row = rows[index]!;
    const cell = cells[classifyRequirement(item)];
    cell.rows.push(row);
    if (requirementHits(item)) cell.hits += 1;
    else cell.gaps += 1;
  });
  for (const cell of Object.values(cells)) {
    cell.level = cell.rows.length === 0 ? "na"
      : cell.hits === cell.rows.length ? "strong"
        : cell.hits > 0 ? "partial" : "gap";
  }
  const hits = input.requirements.filter(requirementHits).length;
  return {
    ...input,
    cells,
    hits,
    gaps: input.requirements.length - hits,
    total: input.requirements.length,
    score: matchPercent(input.requirements),
  };
}

export type DimensionSummary = {
  dimension: DimensionId;
  label: string;
  short: string;
  /** 我的背景在这个维度覆盖了多少条要求；没有要求可比时为 null。 */
  coverage: number | null;
  /** 有多少比例的目标岗位要求这个维度。 */
  demand: number | null;
  requirementCount: number;
  roleCount: number;
};

export function dimensionSummaries(roles: readonly RoleDiagnostic[]): DimensionSummary[] {
  const withComparison = roles.filter((role) => role.comparison === "ready");
  return DIMENSIONS.map((dimension) => {
    let requirementCount = 0;
    let hits = 0;
    let roleCount = 0;
    for (const role of withComparison) {
      const cell = role.cells[dimension.id];
      if (!cell.rows.length) continue;
      roleCount += 1;
      requirementCount += cell.rows.length;
      hits += cell.hits;
    }
    return {
      dimension: dimension.id,
      label: dimension.label,
      short: dimension.short,
      coverage: requirementCount ? Math.round((hits / requirementCount) * 100) : null,
      demand: withComparison.length ? Math.round((roleCount / withComparison.length) * 100) : null,
      requirementCount,
      roleCount,
    };
  }).filter((summary) => summary.requirementCount > 0);
}

/* 后端将来会直接返回标准化维度；接口位先留好，后端给就原样用，不给才走下面的前端聚合。 */
export type BackendDimension = {
  id: string;
  label: string;
  short?: string;
  my_score: number;
  avg_requirement: number;
};

export function backendDimensionSummaries(dimensions: readonly BackendDimension[] | null | undefined): DimensionSummary[] | null {
  if (!dimensions?.length) return null;
  return dimensions.map((item) => ({
    dimension: (DIMENSION_BY_ID.has(item.id as DimensionId) ? item.id : "other") as DimensionId,
    label: item.label,
    short: item.short ?? item.label,
    coverage: item.my_score,
    demand: item.avg_requirement,
    requirementCount: 0,
    roleCount: 0,
  }));
}

export type DiagnosticGap = {
  /** 同一句要求在多个岗位重复出现时只留一条，按文本归一化去重。 */
  key: string;
  text: string;
  dimension: DimensionId;
  dimensionLabel: string;
  roleIds: string[];
  roleTitles: string[];
  rowKeys: string[];
  requirementTexts?: string[];
  priority: "high" | "medium";
  /** 后端给这条短板的单条行动建议；没有就不渲染，前端不生成替代文案。 */
  prepSuggestion?: string;
};

export function gapKeyOf(text: string): string {
  return text.replace(/\s+/g, "").toLocaleLowerCase();
}

/* 跨岗位短板：只收「我的背景没对上」的要求，纯软素质套话与小标题不进榜，
   按影响岗位数从高到低排。影响 2 个及以上岗位算高 ROI。 */
export function diagnosticGaps(roles: readonly RoleDiagnostic[]): DiagnosticGap[] {
  const byKey = new Map<string, DiagnosticGap>();
  for (const role of roles) {
    if (role.comparison !== "ready") continue;
    for (const cell of Object.values(role.cells)) {
      for (const row of cell.rows) {
        if (row.hit) continue;
        if (isSoftSkillRequirement(row.text)) continue;
        const key = gapKeyOf(row.text);
        const existing = byKey.get(key);
        if (existing) {
          if (!existing.roleIds.includes(role.roleId)) {
            existing.roleIds.push(role.roleId);
            existing.roleTitles.push(role.title);
          }
          existing.rowKeys.push(row.key);
          continue;
        }
        byKey.set(key, {
          key,
          text: row.text,
          dimension: cell.dimension,
          dimensionLabel: dimensionLabel(cell.dimension),
          roleIds: [role.roleId],
          roleTitles: [role.title],
          rowKeys: [row.key],
          priority: "medium",
          ...(row.prepSuggestion ? { prepSuggestion: row.prepSuggestion } : {}),
        });
      }
    }
  }
  return [...byKey.values()]
    .map((gap) => ({ ...gap, priority: gap.roleIds.length >= 2 ? "high" as const : "medium" as const }))
    .sort((a, b) => b.roleIds.length - a.roleIds.length || a.text.localeCompare(b.text, "zh-CN"));
}

export type DiagnosticKpis = {
  /** 纳入诊断岗位的平均匹配度；一个可对照的岗位都没有时为 null。 */
  score: number | null;
  roleCount: number;
  hits: number;
  total: number;
  /** 硬性要求覆盖率 = 命中要求数 / 要求总数。 */
  coverage: number | null;
};

export function diagnosticsKpis(roles: readonly RoleDiagnostic[]): DiagnosticKpis {
  const ready = roles.filter((role) => role.comparison === "ready");
  const scored = ready.filter((role) => role.score !== null);
  const hits = ready.reduce((sum, role) => sum + role.hits, 0);
  const total = ready.reduce((sum, role) => sum + role.total, 0);
  return {
    score: scored.length ? Math.round(scored.reduce((sum, role) => sum + (role.score ?? 0), 0) / scored.length) : null,
    roleCount: roles.length,
    hits,
    total,
    coverage: total ? Math.round((hits / total) * 100) : null,
  };
}

/* 「最值得先冲的岗位」：按匹配度降序，同分按命中数降序。 */
export function priorityRoles(roles: readonly RoleDiagnostic[], limit = 4): RoleDiagnostic[] {
  return [...roles]
    .filter((role) => role.score !== null)
    .sort((a, b) => (b.score ?? 0) - (a.score ?? 0) || b.hits - a.hits)
    .slice(0, limit);
}

export type DiagnosticSnapshot = {
  id: string;
  at: string;
  score: number | null;
  roles: number;
  hits: number;
  gaps: number;
  scope: string;
};

export type SnapshotDelta = {
  score: number | null;
  hits: number;
  gaps: number;
  roles: number;
};

/* 最近一次变化：与上一次快照逐项相减；没有上一次快照时全部为 null / 0。 */
export function snapshotDelta(latest: DiagnosticSnapshot | null, previous: DiagnosticSnapshot | null): SnapshotDelta | null {
  if (!latest) return null;
  if (!previous) return { score: null, hits: 0, gaps: 0, roles: 0 };
  return {
    score: latest.score === null || previous.score === null ? null : latest.score - previous.score,
    hits: latest.hits - previous.hits,
    gaps: latest.gaps - previous.gaps,
    roles: latest.roles - previous.roles,
  };
}

/* 下一步建议：只用真实的最高优先级未加入短板生成，没有短板时如实说没有。 */
export function nextStepAdvice(topGap: DiagnosticGap | null): string {
  if (!topGap) return "当前范围内没有待补充的硬性要求，可以直接进入岗位准备。";
  const roles = topGap.roleIds.length;
  return `优先补「${topGap.dimensionLabel}」下的这条要求，它同时影响 ${roles} 个目标岗位。`;
}

/* 矩阵里的岗位标签：同一家公司有多个岗位时追加区分词，否则表头会出现几个一模一样的公司名。 */
function titleTokens(title: string): string[] {
  /* 只按空白与括号切分：`C++/Java`、`AI/Agent` 里的斜杠是岗位名的一部分，不能当分隔符吃掉。 */
  return title.split(/[\s（）()、,，]+/).map((token) => token.trim()).filter(Boolean);
}

/* 岗位名里的通用词对区分没有帮助：去掉后剩下的才是这份岗位的差异。 */
function distinctToken(token: string): string {
  return token.replace(/(软件开发工程师|研发工程师|开发工程师|工程师|方向)$/u, "").trim();
}

export function roleDisplayLabels(roles: readonly RoleDiagnostic[]): Map<string, string> {
  const groups = new Map<string, RoleDiagnostic[]>();
  for (const role of roles) {
    const base = (role.company || role.title).trim();
    const bucket = groups.get(base);
    if (bucket) bucket.push(role);
    else groups.set(base, [role]);
  }
  const labels = new Map<string, string>();
  for (const [base, bucket] of groups) {
    if (bucket.length === 1) { labels.set(bucket[0]!.roleId, base); continue; }
    const tokenLists = bucket.map((role) => titleTokens(role.title));
    const first = tokenLists[0]!;
    /* 去掉整组共有的前缀与后缀，剩下的就是能区分这个岗位的部分。 */
    let prefix = 0;
    while (tokenLists.every((tokens) => tokens.length > prefix + 1 && tokens[prefix] === first[prefix])) prefix += 1;
    let suffix = 0;
    while (tokenLists.every((tokens) => tokens.length - suffix - 1 > prefix && tokens[tokens.length - 1 - suffix] === first[first.length - 1 - suffix])) suffix += 1;
    const distinct = new Map<string, string[]>();
    bucket.forEach((role, index) => {
      const tokens = tokenLists[index]!;
      const cleaned = tokens.slice(prefix, tokens.length - suffix).map(distinctToken);
      const middle = (cleaned.length ? cleaned : tokens.slice(prefix, tokens.length - suffix)).slice(0, 3).join(" ");
      /* 精简区分词重复时逐级退回：完整标题 → 标题加城市。 */
      const candidates = [middle, role.title, `${role.title} · ${role.location ?? ""}`.trim()];
      const unique = candidates.find((candidate) => candidate && !distinct.has(candidate)) ?? role.title;
      distinct.set(unique, []);
      labels.set(role.roleId, `${base} · ${unique}`);
    });
  }
  return labels;
}
