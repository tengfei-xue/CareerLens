import type { PreparationOutputKind, PreparationReport, PreparationReportItem } from "./preparation-report.ts";

/* 报告详情页把「岗位要求」当作考点来读。接口只给每条要求下的行动文本，
   追问与接话要点都从这些真实文本里拆出来，不新增任何后端没有的内容。 */

export type Followup = { id: string; question: string; criteria: string | null };
export type AdviceGroup = { kind: PreparationOutputKind; actions: string[] };
export type BackgroundTone = "ready" | "gap";
export type FocusItem = {
  line: number;
  requirement: string;
  shortTitle: string | null;
  category: string | null;
  backgroundStatus: PreparationReportItem["background_status"];
  answerStatus?: PreparationReportItem["answer_status"];
  relatedBackground: { id: string; title: string }[];
  /* 后端给的回答思路，按要求整体给一条；没有就不渲染。 */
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

/* 行动文本里的提问前缀。后端按模型输出原样落库，不同批次叫法不一：
   练习题／演练题／演练问题／排练题／彩排问题／自问／自问自答／经历追问／rehearsal问题。
   只要命中这一组就按「会被问什么」处理。 */
const QUESTION_PREFIX =
  /^(?:练习题|练习|演练问题|演练题|演练|排练题|彩排问题|rehearsal\s*问题|自问自答|自问|经历追问)\s*[：:]\s*/i;
/* 答到位的要求也有多种写法：完成检查／完成标准／完成标准总检／完成标志／检验／检查方式。
   「完成检查是能…」这种没有冒号的写法同样要认。 */
const CRITERIA_SPLIT =
  /(?:[；;，,。]\s*)?(?:完成标准总检|完成检查|完成标准|完成标志|检验|检查方式|检查结果)\s*(?:是|[：:])\s*/;

/* 拆出「会被问什么」和「怎么接才算答到位」。
   只认两种形态：带提问前缀的，或整句以问号结尾的。普通建议句一律不当追问，
   免得把「整理回答提纲」这类待办错标成面试官会问的问题。 */
export function parseFollowup(action: string): { question: string; criteria: string | null } | null {
  const text = action.trim();
  if (!text) return null;
  const prefixed = QUESTION_PREFIX.test(text);
  const body = prefixed ? text.replace(QUESTION_PREFIX, "") : text;
  const parts = body.split(CRITERIA_SPLIT);
  const question = (parts[0] ?? "").trim();
  const criteria = parts.length > 1 ? parts.slice(1).join("；").trim() : "";
  if (!question) return null;
  /* 「完成检查：…」整句只有标准没有问题，它是建议不是追问。 */
  if (!prefixed && !criteria && !/[?？]$/.test(question)) return null;
  return { question, criteria: criteria || null };
}

/* 同一岗位要求在不同产出物里各有一组行动；按要求合并，行动按产出物分组。 */
export function focusItems(preparation: PreparationReport): FocusItem[] {
  const items = new Map<number, FocusItem>();
  const followupIds = new Set<string>();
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
      const plain: string[] = [];
      for (const [index, action] of item.actions.entries()) {
        const followup = parseFollowup(action);
        if (followup) {
          const id = `${section.kind}:${item.requirement_line}:${index}`;
          if (followupIds.has(id)) continue;
          followupIds.add(id);
          entry.followups.push({
            id,
            question: followup.question,
            criteria: followup.criteria,
          });
        } else {
          plain.push(action);
        }
      }
      if (plain.length) entry.advice.push({ kind: section.kind, actions: plain });
      entry.citationIds = [...new Set([...entry.citationIds, ...item.citation_ids])];
    }
  }
  return [...items.values()].sort((a, b) => a.line - b.line);
}

/* 左栏短标题：后端给了 short_title 就直接用；没给时在展示层取核心短语，
   完整原文留在右侧详情与 title 提示里。 */
const CLAUSE_BREAK = /[。！？；;，,、：:\n]/;
export const SHORT_TITLE_MAX = 18;

export function summarizeRequirement(text: string, max = SHORT_TITLE_MAX): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return "";
  const clause = clean.split(CLAUSE_BREAK).map((part) => part.trim()).find((part) => part.length > 0) ?? clean;
  if (clause.length <= max) return clause;
  let cut = clause.slice(0, max);
  /* 不要把英文单词从中间切开。 */
  if (/[A-Za-z0-9]/.test(cut.at(-1) ?? "") && /[A-Za-z0-9]/.test(clause.charAt(max))) {
    const space = cut.lastIndexOf(" ");
    if (space >= Math.floor(max / 2)) cut = cut.slice(0, space);
  }
  return `${cut.trim()}…`;
}

export function focusShortTitle(item: Pick<FocusItem, "shortTitle" | "requirement">): string {
  return item.shortTitle?.trim() || summarizeRequirement(item.requirement);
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
    title: item.requirement,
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

export type ScheduleRef = { id: string; source_task_id: string | null; title: string; focus?: { role_id: string; requirement_sha256: string } };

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
      const encoded = new TextEncoder().encode(JSON.stringify({ requirement: row.title }));
      const digest = await crypto.subtle.digest("SHA-256", encoded);
      const hash = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
      const match = items.find((item) => item.focus?.role_id === roleId
        && item.focus.requirement_sha256 === hash
        && item.title.startsWith(`${SCHEDULE_LABELS[row.kind]} · `));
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

export function reportSummary(summary: string | undefined): string {
  if (!summary) return "已按岗位原文逐条对照个人背景。";
  const short = summary.replace(/，未做能力测评.*$/, "");
  return /[。！？]$/.test(short) ? short : `${short}。`;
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
