/* 首页工作台的数据换算层：不发请求，只把已经读到的真实状态折算成
   「流程走到哪一步」「现在最该做什么」「本周和今天各有多少练习」「最近有哪些报告」。
   页面负责取数与渲染，换算规则集中在这里，便于单独验证。 */

import { goalSubject } from "./goal-label.ts";
import { dropSupersededWaiting, type OverviewTask, type TaskOverview } from "./task-catalog.ts";
import {
  scheduleWeek,
  scheduleWeekItems,
  type Schedule,
  type ScheduleItem,
} from "./preparation-schedule-api.ts";
import type { DiagnosticList } from "./diagnostic-api.ts";

export type HomeOverview = TaskOverview;

export function reportCount(overview: HomeOverview | null): number | null {
  if (!overview) return null;
  // Older API responses only contain a three-row preview.
  return overview.report_count ?? (overview.results.length < 3 ? overview.results.length : null);
}

/* null 表示这一项没读到：既不能说已完成，也不能说没开始。 */
export type HomeSetup = {
  hasProfile: boolean | null;
  hasRoles: boolean | null;
  /* 岗位数只用于老用户的进度摘要；读不到时为 null，摘要就不冒充一个数字。 */
  rolesCount?: number | null;
  diagnostics?: DiagnosticList | null;
};

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

export function homeTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function homeDate(value: string): string {
  return homeTimestamp(value).slice(0, 10);
}

/* 列表行里的短日期：只写「12月19日」。已经是日期串的直接用，
   无效值沿用 homeTimestamp 的口径，不编一个日期。 */
export function homeMonthDay(value: string): string {
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : homeDate(value);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return date;
  return `${date.slice(5, 7).replace(/^0/, "")}月${date.slice(8, 10).replace(/^0/, "")}日`;
}

function isResolved(item: ScheduleItem): boolean {
  return item.status === "completed" || item.status === "skipped";
}

/* 还没排进日程的练习：没有日期，或日期已经过去且没做完。 */
export function homeBacklog(schedule: Schedule): number {
  return schedule.items.filter(
    (item) => (!item.scheduled_date || item.scheduled_date < schedule.today) && !isResolved(item),
  ).length;
}

/* 同一目标会因重复发起产生多条待办；同一待办类型只保留最近更新的一条。 */
function dedupeWaiting(rows: OverviewTask[]): OverviewTask[] {
  const seen = new Set<string>();
  const out: OverviewTask[] = [];
  for (const row of [...rows].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))) {
    const key = `${row.goal.trim()}|${row.pending_action ?? row.status}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(row);
  }
  return out;
}

/* 同一目标上的多个待办合并成一组：最新的一条做主操作，其余只计入数量，
   避免同一个标题在页面上重复出现两次。 */
function groupByGoal(rows: OverviewTask[]): OverviewTask[][] {
  const byGoal = new Map<string, OverviewTask[]>();
  for (const row of rows) {
    const key = row.goal.trim();
    byGoal.set(key, [...(byGoal.get(key) ?? []), row]);
  }
  return [...byGoal.values()]
    .map((list) => [...list].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)))
    .sort((a, b) => Date.parse(b[0]!.updated_at) - Date.parse(a[0]!.updated_at));
}

/* 当前任务本身是待办时也要算进来：它是当前任务不代表用户已经看到了它。 */
export function homeWaiting(overview: HomeOverview): OverviewTask[][] {
  const current = overview.current;
  const rows = current?.pending_action && !overview.waiting.some((row) => row.task_id === current.task_id)
    ? [current, ...overview.waiting]
    : overview.waiting;
  return groupByGoal(dropSupersededWaiting(dedupeWaiting(rows), overview.results));
}

export type HomeStepStatus = "done" | "todo" | "unknown";

export type HomeStep = {
  key: string;
  href: string;
  label: string;
  detail: string;
  status: HomeStepStatus;
  current: boolean;
};

const STEP_LABELS = {
  profile: { href: "/profile", label: "完善背景" },
  roles: { href: "/roles", label: "选定岗位" },
  diagnostics: { href: "/diagnostics", label: "岗位匹配" },
  reports: { href: "/results", label: "准备与报告" },
  practice: { href: "/preparation", label: "每日练习" },
} as const;

function step(
  key: keyof typeof STEP_LABELS,
  status: HomeStepStatus,
  detail: string,
  href: string = STEP_LABELS[key].href,
): HomeStep {
  return { key, ...STEP_LABELS[key], href, status, detail: status === "unknown" ? "状态未读取" : detail, current: false };
}

/* 五步流程条的状态全部来自真实数据；读不到的一步标成 unknown，
   既不打勾也不当作"下一步"，否则会把用户指回一个可能早已完成的步骤。 */
export function homeSteps(input: {
  setup: HomeSetup | null;
  overview: HomeOverview | null;
  schedule: Schedule | null;
}): HomeStep[] {
  const { setup, overview, schedule } = input;
  const diagnostics = setup?.diagnostics ?? null;
  const executed = diagnostics?.items.filter((item) => item.state === "executed").length ?? 0;
  const reports = reportCount(overview);
  const active = overview && (overview.waiting.length || activePreparation(overview));
  const scheduled = schedule?.items.filter((item) => item.scheduled_date && item.status !== "skipped").length ?? 0;
  const backlog = schedule ? homeBacklog(schedule) : 0;
  const steps: HomeStep[] = [
    step("profile", !setup || setup.hasProfile === null ? "unknown" : setup.hasProfile ? "done" : "todo", setup?.hasProfile ? "已填写" : "待填写"),
    step("roles", !setup || setup.hasRoles === null ? "unknown" : setup.hasRoles ? "done" : "todo", setup?.hasRoles ? "已添加" : "待添加"),
    step("diagnostics", !diagnostics ? "unknown" : executed ? "done" : "todo",
      executed ? `已完成 ${executed} 次` : diagnostics && diagnostics.items.length ? `${diagnostics.items.length} 条待处理` : "待开始"),
    // 还没有可读报告时，「我的报告」是空的：这一步改去准备记录，那里能看到进行中和没生成报告的任务。
    step("reports", !overview ? "unknown" : overview.results.length ? "done" : "todo",
      reports === null ? "已有报告" : reports ? `${reports} 份报告` : active ? "进行中" : "待开始",
      overview?.results.length ? "/results" : "/research/history"),
    step("practice", !schedule ? "unknown" : scheduled ? "done" : "todo", scheduled ? `${scheduled} 项已排定` : backlog ? `${backlog} 项待安排` : "待安排"),
  ];
  const next = steps.findIndex((item) => item.status === "todo");
  return steps.map((item, index) => ({ ...item, current: index === next }));
}

export type HomeProgressItem = { key: string; label: string; href: string };

export type HomeProgress = { complete: boolean; items: HomeProgressItem[] };

/* 老用户的进度摘要：五步都已有数据时，页头只需要一行字说明"你有什么"，
   把首屏第一眼让给「今天要做什么」。每一项都来自与流程条同一份数据，
   读不到的那一项整项省略，不编一个数字出来。 */
export function homeProgress(input: {
  setup: HomeSetup | null;
  overview: HomeOverview | null;
  schedule: Schedule | null;
}): HomeProgress {
  const { setup, overview, schedule } = input;
  const steps = homeSteps(input);
  const scheduled = schedule?.items.filter((item) => item.scheduled_date && item.status !== "skipped").length ?? 0;
  const backlog = schedule ? homeBacklog(schedule) : 0;
  const reports = reportCount(overview);
  const rolesCount = setup?.rolesCount ?? null;
  const items: HomeProgressItem[] = [];
  if (setup?.hasProfile) items.push({ key: "profile", label: "背景已建", href: "/profile" });
  if (rolesCount) items.push({ key: "roles", label: `${rolesCount} 个岗位`, href: "/roles" });
  if (reports) items.push({ key: "reports", label: `${reports} 份报告`, href: "/results" });
  if (scheduled) items.push({ key: "practice", label: `${scheduled} 项练习`, href: "/preparation" });
  else if (backlog) items.push({ key: "practice", label: `${backlog} 项练习待安排`, href: "/preparation" });
  /* 老用户 = 五步都已有数据。前四步以流程条的口径为准（读不到不算有数据）；
     练习一步只要手里有条目就算有数据——待安排的练习同样是"已经在用这一步"。 */
  const complete = steps.slice(0, 4).every((step) => step.status === "done") && Boolean(scheduled || backlog);
  return { complete, items };
}

export type HomeWeekDay = {
  key: string;
  label: string;
  day: string;
  count: number;
  minutes: number;
  isToday: boolean;
};

export type HomeWeek = { start: string; end: string; days: HomeWeekDay[]; count: number; minutes: number };

/* 本周口径与每日安排页共用（跳过项不计、已完成项按完成日期归属），
   同一份计划在两个页面显示的分钟数才不会对不上。 */
export function homeWeek(schedule: Schedule): HomeWeek {
  const { start, end } = scheduleWeek(schedule.today);
  const items = scheduleWeekItems(schedule);
  const base = new Date(`${start}T00:00:00Z`);
  const days = Array.from({ length: 7 }, (_, index): HomeWeekDay => {
    const date = new Date(base);
    date.setUTCDate(base.getUTCDate() + index);
    const key = date.toISOString().slice(0, 10);
    const dayItems = items.filter((item) => item.scheduled_date === key);
    return {
      key,
      label: WEEKDAYS[index]!,
      day: key.slice(8, 10),
      count: dayItems.length,
      minutes: dayItems.reduce((sum, item) => sum + item.estimated_minutes, 0),
      isToday: key === schedule.today,
    };
  });
  return {
    start,
    end,
    days,
    count: days.reduce((sum, day) => sum + day.count, 0),
    minutes: days.reduce((sum, day) => sum + day.minutes, 0),
  };
}

export type HomeToday = { items: ScheduleItem[]; pending: number; minutes: number };

/* 今天的练习保留已完成和已跳过的条目：用户刚点完就要在原地看到结果，
   也才能在提示消失后重新打开。待办数量和预计耗时只算还没处理的。 */
export function homeToday(schedule: Schedule): HomeToday {
  const items = schedule.items
    .filter((item) => item.scheduled_date === schedule.today)
    .sort((a, b) => a.priority - b.priority);
  const open = items.filter((item) => !isResolved(item));
  return {
    items,
    pending: open.length,
    minutes: open.reduce((sum, item) => sum + item.estimated_minutes, 0),
  };
}

export type HomeReport = {
  href: string;
  key: string;
  title: string;
  date: string;
  versions: number;
  partial: boolean;
  latest: boolean;
};

/* 同一目标的多份报告合并成一行，标出这一行是第几版、是不是全页最新的一份。 */
export function homeReports(results: OverviewTask[], limit = 3): HomeReport[] {
  const byGoal = new Map<string, OverviewTask[]>();
  for (const row of [...results].sort((a, b) => Date.parse(a.updated_at) - Date.parse(b.updated_at))) {
    const key = row.goal.trim();
    byGoal.set(key, [...(byGoal.get(key) ?? []), row]);
  }
  const groups = [...byGoal.entries()]
    .map(([goal, rows]) => ({ goal, rows }))
    .sort((a, b) => Date.parse(b.rows.at(-1)!.updated_at) - Date.parse(a.rows.at(-1)!.updated_at))
    .slice(0, limit);
  return groups.map(({ goal, rows }, index) => {
    const newest = rows.at(-1)!;
    return {
      key: goal,
      href: "/research/" + newest.task_id + "/report",
      title: goalSubject(goal),
      date: homeDate(newest.updated_at),
      versions: rows.length,
      partial: newest.status === "partial",
      latest: index === 0,
    };
  });
}

export type HomeAction = { href: string; label: string };

export type NextAction = {
  kind: "confirm" | "today" | "guide" | "active";
  tag: string;
  title: string;
  meta: string | null;
  note: string;
  primary: HomeAction;
  secondary: HomeAction | null;
  more: number;
};

const ACTIVE_PREPARATIONS: Record<string, [string, string]> = {
  queued: ["排队中", "已进入队列，可以离开页面，稍后查看进度。"],
  running: ["准备中", "正在整理报告，完成后可在我的报告中查看。"],
  retry_wait: ["等待恢复", "分析结果已保存，请核对恢复条件并确认发布。"],
  paused: ["已暂停", "回到这次准备，查看暂停原因和可用操作。"],
  reconciling: ["核对中", "上次调用结果待核对，请先查看这次准备的处理状态。"],
};

function activePreparation(overview: HomeOverview): OverviewTask | undefined {
  const current = overview.current;
  if (current && Object.hasOwn(ACTIVE_PREPARATIONS, current.status)) return current;
  return overview.blocked[0];
}

/* 只聚焦当前优先级最高的一件事：先处理卡住的准备，再做今天的练习，最后才给引导。
   准备任务或练习安排读不到时返回 null，让这张卡如实报错并提供重试，而不是猜一个"下一步"。 */
export function nextAction(input: {
  overview: HomeOverview | null;
  schedule: Schedule | null;
  hasProfile: boolean | null;
  hasRoles: boolean | null;
}): NextAction | null {
  const { overview, schedule, hasProfile, hasRoles } = input;
  const groups = overview ? homeWaiting(overview) : [];
  const first = groups[0]?.[0];
  if (first) {
    const pending = first.pending_action;
    const tag = pending === "confirmation" ? "待确认" : pending === "review_questions" ? "待确认并补充" : "待补充";
    const note = pending === "confirmation"
      ? "确认后开始分析，确认前可调整方案。"
      : "方案已生成，还有几道关于你经历的追问待回答。";
    const primary = pending === "confirmation"
      ? { href: `/research/${first.task_id}/plan`, label: "确认并开始" }
      : pending === "review_questions"
        ? { href: `/research/${first.task_id}/plan`, label: "确认方案并补充" }
        : { href: `/research/${first.task_id}`, label: "补充信息" };
    return {
      kind: "confirm",
      tag,
      title: goalSubject(first.goal),
      meta: `最近更新 ${homeTimestamp(first.updated_at)}`,
      note,
      primary,
      secondary: { href: "/preparation", label: "查看安排" },
      more: groups.length - 1,
    };
  }
  if (!overview) return null;
  const today = schedule ? homeToday(schedule) : null;
  if (today?.pending) {
    return {
      kind: "today",
      tag: "今日安排",
      title: `今天有 ${today.pending} 项安排`,
      meta: `共 ${today.minutes} 分钟`,
      note: "按顺序完成，每项完成后记录进展。",
      primary: { href: "/preparation", label: "开始今天的安排" },
      secondary: null,
      more: 0,
    };
  }
  const active = activePreparation(overview);
  if (active) {
    const [tag, note] = ACTIVE_PREPARATIONS[active.status]!;
    return {
      kind: "active", tag, note, title: goalSubject(active.goal),
      meta: "最近更新 " + homeTimestamp(active.updated_at),
      primary: { href: "/research/" + active.task_id, label: active.status === "retry_wait" ? "核对恢复条件" : active.status === "paused" ? "查看任务" : "查看进度" },
      secondary: { href: "/research/history", label: "准备记录" }, more: 0,
    };
  }
  if (!schedule) return null;
  if (hasProfile === false) {
    return {
      kind: "guide",
      tag: "下一步",
      title: "先补全个人背景",
      meta: null,
      note: "导入简历或手动写一段经历，系统才能判断匹配度。",
      primary: { href: "/profile", label: "完善个人背景" },
      secondary: null,
      more: 0,
    };
  }
  if (hasRoles === false && !overview.results.length) {
    return {
      kind: "guide",
      tag: "下一步",
      title: "添加一个目标岗位",
      meta: null,
      note: "从公开岗位里挑一个，或粘贴招聘链接。",
      primary: { href: "/roles", label: "去找岗位" },
      secondary: null,
      more: 0,
    };
  }
  const backlog = homeBacklog(schedule);
  if (backlog) {
    return {
      kind: "guide",
      tag: "下一步",
      title: `还有 ${backlog} 项没排进日程`,
      meta: null,
      note: "在每日安排里给它们挑一个时间。",
      primary: { href: "/preparation", label: "安排时间" },
      secondary: null,
      more: 0,
    };
  }
  const latest = [...overview.results].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))[0];
  if (latest) {
    return {
      kind: "guide",
      tag: "下一步",
      title: "开始下一轮面试准备",
      meta: null,
      note: `上次报告：${goalSubject(latest.goal)} · ${homeDate(latest.updated_at)}`,
      primary: { href: "/research/new", label: "开始准备" },
      secondary: { href: `/research/${latest.task_id}/report`, label: "查看上次报告" },
      more: 0,
    };
  }
  /* 背景和岗位都没读到时不能断言用户"还没开始"：只请用户自己去核对，不替他们判断进度。 */
  if (hasProfile === null && hasRoles === null) {
    return {
      kind: "guide",
      tag: "下一步",
      title: "先核对个人背景和目标岗位",
      meta: null,
      note: "这两项的状态暂时读不到，确认填好后再开始。",
      primary: { href: "/profile", label: "查看个人背景" },
      secondary: { href: "/roles", label: "查看目标岗位" },
      more: 0,
    };
  }
  return {
    kind: "guide",
    tag: "下一步",
    title: "开始第一次面试准备",
    meta: null,
    note: "选定岗位后，系统会对照要求整理面试重点与练习安排。",
    primary: { href: "/research/new", label: "开始准备" },
    secondary: null,
    more: 0,
  };
}

/* 完成/跳过/重新打开先在界面上生效，接口失败时用调用前的快照整体回滚。
   写回的数据仍满足接口对状态的要求：已完成必须带完成时间，跳过和重新打开则清空。 */
export function withItemStatus(
  schedule: Schedule,
  itemId: string,
  status: "completed" | "skipped" | "accepted",
): Schedule {
  return {
    ...schedule,
    items: schedule.items.map((item) => (item.id === itemId
      ? {
        ...item,
        status,
        completed_at: status === "completed" ? new Date().toISOString() : null,
        completion_note: "",
      }
      : item)),
  };
}
