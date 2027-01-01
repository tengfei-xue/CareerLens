import type { ScheduleItem } from "./preparation-schedule-api.ts";
import type {
  PreparationOutputKind,
  PreparationReport,
  PreparationReportItem,
} from "./preparation-report.ts";

/* 新版报告把岗位要求聚合为 4–8 个知识点，追问、回答思路与得分点都由模型给出；
   旧报告缺少这些字段时只展示原始要求与行动文本，不再用正则或模板补字段。 */

export type Followup = { id: string; question: string; criteria: string | null; outline: string[] };
export type AdviceGroup = { kind: PreparationOutputKind | "focus"; actions: string[] };
export type BackgroundTone = "ready" | "gap";
export type FocusItem = {
  line: number;
  requirement: string;
  shortTitle: string | null;
  category: string | null;
  backgroundStatus: PreparationReportItem["background_status"];
  answerStatus?: PreparationReportItem["answer_status"];
  relatedBackground: { id: string; title: string }[];
  answerOutline: string[];
  advice: AdviceGroup[];
  followups: Followup[];
  citationIds: string[];
};

/* 一条要求「有没有底」的统一口径：概览统计与考点列表都按它算，
   两处各写一套迟早会对不上。 */
export function backgroundTone(item: Pick<FocusItem, "answerStatus" | "backgroundStatus">): BackgroundTone {
  if (item.answerStatus === "has_experience") return "ready";
  if (item.answerStatus) return "gap";
  return item.backgroundStatus === "related_background" ? "ready" : "gap";
}

/* 新版优先读取模型聚合出的知识点；旧报告回退到逐条岗位要求的原始文本。 */
export function focusItems(preparation: PreparationReport): FocusItem[] {
  if (preparation.focus_points?.length) {
    const requirementByLine = new Map<number, string>();
    for (const section of preparation.sections) {
      for (const item of section.items) {
        if (!requirementByLine.has(item.requirement_line)) {
          requirementByLine.set(item.requirement_line, item.requirement);
        }
      }
    }
    return preparation.focus_points.map((point, index) => ({
      line: index + 1,
      requirement: point.requirement_lines
        .map((line) => requirementByLine.get(line))
        .filter((value): value is string => Boolean(value))
        .join("\n") || point.short_title,
      shortTitle: point.short_title,
      category: point.category,
      answerOutline: [],
      backgroundStatus: point.background_status,
      relatedBackground: point.related_background,
      advice: [{ kind: "focus", actions: point.action_steps }],
      followups: point.follow_ups.map((followUp, position) => ({
        id: `${point.key}:${position}`,
        question: followUp.question,
        criteria: followUp.rubric,
        outline: followUp.answer_outline,
      })),
      citationIds: point.citation_ids,
    }));
  }
  const items = new Map<number, FocusItem>();
  for (const section of preparation.sections) {
    for (const item of section.items) {
      let entry = items.get(item.requirement_line);
      if (!entry) {
        entry = {
          line: item.requirement_line,
          requirement: item.requirement,
          shortTitle: item.short_title ?? null,
          category: item.category ?? null,
          answerOutline: item.answer_outline ?? [],
          backgroundStatus: item.background_status,
          relatedBackground: item.related_background,
          advice: [],
          followups: [],
          citationIds: item.citation_ids,
          ...(item.answer_status ? { answerStatus: item.answer_status } : {}),
        };
        items.set(item.requirement_line, entry);
      }
      if (entry.shortTitle === null && item.short_title) entry.shortTitle = item.short_title;
      if (entry.category === null && item.category) entry.category = item.category;
      /* 同一要求在多个产出物里重复出现，回答思路只取第一份非空的。 */
      if (!entry.answerOutline.length && item.answer_outline?.length) {
        entry.answerOutline = item.answer_outline;
      }
      entry.advice.push({ kind: section.kind, actions: item.actions });
      entry.citationIds = [...new Set([...entry.citationIds, ...item.citation_ids])];
    }
  }
  return [...items.values()].sort((a, b) => a.line - b.line);
}

/* 左栏短标题只用模型给的 short_title；旧报告回退到干净的原始要求文本。 */
export function focusShortTitle(item: Pick<FocusItem, "shortTitle" | "requirement">): string {
  return item.shortTitle?.trim() || item.requirement.replace(/\s+/g, " ").trim();
}

export type OverviewSummary = {
  requirementCount: number;
  coveredCount: number;
  gapCount: number;
  covered: { line: number; requirement: string }[];
  gaps: { line: number; requirement: string }[];
  followupCount: number;
  actionCount: number;
};

/* 概览只汇总接口已经给出的事实：每条要求的背景状态和行动条数。
   后端没有整体结论字段，这里不替它写评价。 */
export function overviewSummary(preparation: PreparationReport): OverviewSummary {
  const items = focusItems(preparation);
  const covered = items.filter((item) => backgroundTone(item) === "ready");
  const gaps = items.filter((item) => backgroundTone(item) === "gap");
  return {
    requirementCount: items.length,
    coveredCount: covered.length,
    gapCount: gaps.length,
    covered: covered.map(({ line, requirement }) => ({ line, requirement })),
    gaps: gaps.map(({ line, requirement }) => ({ line, requirement })),
    followupCount: items.reduce((sum, item) => sum + item.followups.length, 0),
    actionCount: items.reduce((sum, item) =>
      sum + item.advice.reduce((count, group) => count + group.actions.length, 0) + item.followups.length, 0),
  };
}

/* 加入每日安排时后端生成的标题与说明，页面的状态要按同一口径比对。 */
const SCHEDULE_LABELS: Record<PreparationOutputKind, string> = {
  gap_report: "差距自查",
  skill_recommendations: "学习实践",
  interview_checklist: "面试练习",
};

export type ActionRow = {
  key: string;
  kind: PreparationOutputKind;
  line: number;
  scheduleTitle: string;
  title: string;
  requirement: string;
  instructions: string;
  actionCount: number;
};

export const ACTION_KIND_LABELS = SCHEDULE_LABELS;

export function actionRows(preparation: PreparationReport): ActionRow[] {
  return preparation.sections.flatMap((section) => section.items.map((item) => ({
    key: `${section.kind}:${item.requirement_line}`,
    kind: section.kind,
    line: item.requirement_line,
    scheduleTitle: `${SCHEDULE_LABELS[section.kind]} · ${item.requirement}`.slice(0, 240),
    title: item.short_title ?? item.requirement,
    requirement: item.requirement,
    instructions: item.actions.join("\n"),
    actionCount: item.actions.length,
  })));
}

/* 每日安排里这条建议是否已经在：按后端生成的标题比对，标题被截断到 240 字符。 */
export function addedTitles(titles: readonly string[]): ReadonlySet<string> {
  return new Set(titles);
}

/* 一条建议在每日安排里的状态：只看这份报告导入的条目，
   别的报告同名的建议不算「已经加过」。 */
export function importedTitles(items: readonly { source_task_id: string | null; title: string }[], taskId: string): ReadonlySet<string> {
  return addedTitles(items.filter((item) => item.source_task_id === taskId).map((item) => item.title));
}

export type ScheduleRef = { section_kind?: PreparationOutputKind; id: string; source_task_id: string | null; title: string; focus?: { role_id: string; requirement_sha256: string } };

export function matchesSection(item: Pick<ScheduleRef, "section_kind" | "title">, kind: PreparationOutputKind): boolean {
  return item.section_kind ? item.section_kind === kind : item.title.startsWith(SCHEDULE_LABELS[kind] + " · ");
}

export function removableReportPractice(item: Pick<ScheduleItem, "source_task_id" | "status" | "user_override" | "priority">, taskId: string): boolean {
  return item.source_task_id === taskId && item.status === "suggested" && !item.user_override && item.priority === 2;
}

export async function importedActionKeys(
  items: readonly ScheduleRef[],
  rows: readonly ActionRow[],
  roleId: string | undefined,
  taskId?: string,
): Promise<ReadonlySet<string>> {
  const ids = await importedActionIds(items, rows, roleId, taskId);
  return new Set(ids.keys());
}

/* 「已加入」需要能撤回，所以除了 key 还要记下每日安排里那条真实 id。 */
export async function importedActionIds(
  items: readonly ScheduleRef[],
  rows: readonly ActionRow[],
  roleId: string | undefined,
  taskId?: string,
): Promise<ReadonlyMap<string, string>> {
  const keyed = new Map<string, string>();
  if (roleId) {
    for (const row of rows) {
      const encoded = new TextEncoder().encode(JSON.stringify({ requirement: row.requirement }));
      const digest = await crypto.subtle.digest("SHA-256", encoded);
      const hash = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
      const match = items.find((item) => item.focus?.role_id === roleId
        && item.focus.requirement_sha256 === hash
        && matchesSection(item, row.kind));
      if (match) keyed.set(row.key, match.id);
    }
  }
  for (const row of rows) {
    if (keyed.has(row.key)) continue;
    const match = items.find((item) => item.focus === undefined
      && (taskId !== undefined ? item.source_task_id === taskId : item.source_task_id !== null)
      && item.title === row.scheduleTitle);
    if (match) keyed.set(row.key, match.id);
  }
  return keyed;
}

/* 练习要点只在自然语义边界拆成「首句动作 + 补充说明」，避免堆成一堵字墙。
   硬切固定字数会把中文词劈成两半（「…作 / 为算法基础」），比不拆更糟，
   所以找不到合理断点就整句原样展示。 */
export const ADVICE_HEAD_MAX = 60;
/* 冒号也算断点：先讲「做什么」再讲「怎么做」是最常见的写法。 */
const ADVICE_SENTENCE_BREAK = /[。！？；;：:]/;
/* 断点前的首句太短就没有拆分的意义，读者反而要多看一次换行。 */
const ADVICE_HEAD_MIN = 8;

export function splitAdvice(action: string): { head: string; rest: string } {
  const text = action.trim();
  if (text.length <= ADVICE_HEAD_MAX) return { head: text, rest: "" };
  /* 只认句末与冒号边界。断点太靠前（不足一个完整短句）不算数，
     否则「先做 X。再做 Y」会被拆成一个孤零零的「先做 X。」。 */
  let cut = -1;
  for (let index = ADVICE_HEAD_MIN; index < text.length; index += 1) {
    if (ADVICE_SENTENCE_BREAK.test(text.charAt(index))) { cut = index; break; }
  }
  if (cut < 0) return { head: text, rest: "" };
  const head = text.slice(0, cut + 1);
  const rest = text.slice(cut + 1).trim();
  return rest ? { head, rest } : { head: text, rest: "" };
}

/* 概览副文案不再出现「未提到」这类旧口径：保留模型给出的真实结论，
   去掉能力测评免责声明；没有可展示内容时用中性说明兜底。 */
export function cleanOverviewSummary(summary: string | undefined): string {
  if (!summary?.trim()) return "按岗位要求逐条对照个人背景；结果仅供参考，请结合实际经历判断。";
  const short = summary
    .trim()
    .replace(/[，。；;\s]*未做能力测评[\s\S]*$/u, "")
    .replace(/[「『“"]?未提到[」』”"]?\s*不代表不会[^。！？]*[。！？]?/gu, "")
    .replace(/未提到/gu, "尚未体现")
    .trim();
  if (!short) return "按岗位要求逐条对照个人背景；结果仅供参考，请结合实际经历判断。";
  return /[。！？]$/.test(short) ? short : `${short}。`;
}

/* 优势与待准备两栏只保留要点本身：去掉后端可能附带的「有对应经历」
   「需要补充准备」这类重复后缀，以及末尾多余的分号、逗号。 */
export function cleanOverviewItem(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return trimmed;
  const quoted = /^[「『“"]([^」』”"]+)[」』”"]\s*(?:有对应经历|需要补充准备)\s*[；;，,、。.!！]*$/u.exec(trimmed);
  const text = quoted
    ? quoted[1]!
    : trimmed.replace(/\s*(?:有对应经历|需要补充准备)\s*[；;，,、。.!！]*$/u, "");
  return text.replace(/[；;，,、\s]+$/u, "").trim() || trimmed;
}

/* 全列统一 YYYY-MM-DD HH:mm，与准备记录、我的报告保持同一种写法。 */
export function formatReportTime(value: string | null, timezone: string): string {
  if (!value) return "—";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "—";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(date);
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
}
