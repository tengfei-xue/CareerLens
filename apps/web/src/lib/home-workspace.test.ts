import assert from "node:assert/strict";
import { test } from "node:test";
import {
  homeBacklog,
  homeDate,
  homeMonthDay,
  homeProgress,
  homeReports,
  reportCount,
  homeSteps,
  homeToday,
  homeWaiting,
  homeWeek,
  nextAction,
  withItemStatus,
  type HomeOverview,
} from "./home-workspace.ts";
import { parseSchedule, type Schedule, type ScheduleItem } from "./preparation-schedule-api.ts";

const id = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;

function item(overrides: Partial<ScheduleItem> = {}): ScheduleItem {
  return {
    id: id(1),
    title: "面试练习 · 熟悉 Kafka",
    instructions: "练习：整理一份幂等消费方案。完成检查：包含业务键与去重存储。",
    estimated_minutes: 30,
    priority: 2,
    origin: "manual",
    status: "accepted",
    scheduled_date: "2026-12-16",
    user_override: false,
    completion_note: "",
    completed_at: null,
    source_task_id: null,
    source_report_id: null,
    ...overrides,
  };
}

function schedule(overrides: Partial<Schedule> = {}): Schedule {
  return parseSchedule({
    revision: 3,
    availability: null,
    items: [item()],
    today: "2026-12-16",
    timezone: "Asia/Shanghai",
    updated_at: "2026-12-16T01:00:00Z",
    ...overrides,
  });
}

const task = (overrides: Partial<HomeOverview["results"][number]> = {}): HomeOverview["results"][number] => ({
  task_id: id(9),
  goal: "围绕Java开发工程师整理本次面试准备内容",
  status: "succeeded",
  updated_at: "2026-12-15T10:00:00Z",
  pending_action: null,
  report_available: true,
  ...overrides,
});

const empty: HomeOverview = { current: null, waiting: [], results: [], blocked: [] };

test("流程条：读不到的一步既不打勾也不当作下一步", () => {
  const steps = homeSteps({ setup: null, overview: null, schedule: null });
  assert.deepEqual(steps.map((s) => s.status), ["unknown", "unknown", "unknown", "unknown", "unknown"]);
  assert.equal(steps.some((s) => s.current), false);
  assert.deepEqual(steps.map((s) => s.href), ["/profile", "/roles", "/diagnostics", "/research/history", "/preparation"]);
});

test("流程条：没有可读报告时第四步去准备记录，有报告才去我的报告", () => {
  const setup = { hasProfile: true, hasRoles: true, diagnostics: { items: [], has_more: false } };
  const withReports = homeSteps({ setup, overview: { ...empty, results: [task()] }, schedule: schedule() });
  assert.equal(withReports[3]!.href, "/results");
  const inProgress = homeSteps({
    setup,
    overview: { ...empty, current: task({ status: "running", report_available: false }) },
    schedule: schedule(),
  });
  assert.equal(inProgress[3]!.href, "/research/history");
  assert.equal(inProgress[3]!.detail, "进行中");
});

test("流程条：只有第一个未完成的步骤高亮，之后的步骤保持未开始", () => {
  const steps = homeSteps({
    setup: { hasProfile: true, hasRoles: false, diagnostics: { items: [], has_more: false } },
    overview: empty,
    schedule: schedule({ items: [] }),
  });
  assert.deepEqual(steps.map((s) => s.status), ["done", "todo", "todo", "todo", "todo"]);
  assert.equal(steps.filter((s) => s.current).length, 1);
  assert.equal(steps[1]!.current, true);
  assert.equal(steps[1]!.label, "选定岗位");
});

test("流程条：岗位匹配只把已执行完的记录算作完成", () => {
  const base = { hasProfile: true, hasRoles: true };
  const pending = homeSteps({
    setup: {
      ...base,
      diagnostics: {
        items: [
          { session_id: id(2), state: "reviewed", title: "Java", company: null, location: null, updated_at: "2026-12-15T10:00:00Z" },
        ],
        has_more: false,
      },
    },
    overview: empty,
    schedule: schedule({ items: [] }),
  });
  assert.equal(pending[2]!.status, "todo");
  assert.equal(pending[2]!.detail, "1 条待处理");

  const done = homeSteps({
    setup: {
      ...base,
      diagnostics: {
        items: [
          { session_id: id(2), state: "executed", title: "Java", company: null, location: null, updated_at: "2026-12-15T10:00:00Z" },
          { session_id: id(3), state: "executed", title: "Go", company: null, location: null, updated_at: "2026-12-16T10:00:00Z" },
        ],
        has_more: false,
      },
    },
    overview: empty,
    schedule: schedule({ items: [] }),
  });
  assert.equal(done[2]!.status, "done");
  assert.equal(done[2]!.detail, "已完成 2 次");
  assert.equal(done[2]!.current, false);
});

test("流程条：每日练习在有已排定条目时算完成，待安排不算", () => {
  const setup = { hasProfile: true, hasRoles: true, diagnostics: { items: [], has_more: false } };
  const withPlan = homeSteps({ setup, overview: empty, schedule: schedule() });
  assert.equal(withPlan[4]!.status, "done");
  assert.equal(withPlan[4]!.detail, "1 项已排定");
  const without = homeSteps({
    setup,
    overview: empty,
    schedule: schedule({ items: [item({ scheduled_date: null })] }),
  });
  assert.equal(without[4]!.status, "todo");
  assert.equal(without[4]!.detail, "1 项待安排");
});

test("进度摘要：老用户五步都有数据时逐项给真实计数，并指向对应页面", () => {
  const progress = homeProgress({
    setup: {
      hasProfile: true,
      hasRoles: true,
      rolesCount: 2,
      diagnostics: {
        items: [{ session_id: id(2), state: "executed", title: "Java", company: null, location: null, updated_at: "2026-12-15T10:00:00Z" }],
        has_more: false,
      },
    },
    overview: { ...empty, results: [task(), task({ task_id: id(8) })] },
    schedule: schedule({ items: [item(), item({ id: id(2), scheduled_date: "2026-12-17" })] }),
  });
  assert.equal(progress.complete, true);
  assert.deepEqual(progress.items.map((i) => i.label), ["背景已建", "2 个岗位", "2 份报告", "2 项练习"]);
  assert.deepEqual(progress.items.map((i) => i.href), ["/profile", "/roles", "/results", "/preparation"]);
});

test("进度摘要：读不到或为零的项整项省略，不编数字；流程未走完不算老用户", () => {
  const progress = homeProgress({
    setup: { hasProfile: true, hasRoles: false, rolesCount: 0, diagnostics: null },
    overview: empty,
    schedule: null,
  });
  assert.deepEqual(progress.items.map((i) => i.label), ["背景已建"]);
  assert.equal(progress.complete, false);
  // 岗位数没读到（rolesCount 省略）时同样不出现，而不是显示「0 个岗位」。
  const unknownRoles = homeProgress({
    setup: { hasProfile: true, hasRoles: true, diagnostics: { items: [], has_more: false } },
    overview: empty,
    schedule: schedule({ items: [] }),
  });
  assert.deepEqual(unknownRoles.items.map((i) => i.key), ["profile"]);
});

test("进度摘要：练习只排了一部分时仍算老用户，未排的条目照实写出", () => {
  const progress = homeProgress({
    setup: {
      hasProfile: true,
      hasRoles: true,
      rolesCount: 1,
      diagnostics: {
        items: [{ session_id: id(2), state: "executed", title: "Java", company: null, location: null, updated_at: "2026-12-15T10:00:00Z" }],
        has_more: false,
      },
    },
    overview: { ...empty, results: [task()] },
    schedule: schedule({ items: [item({ scheduled_date: null }), item({ id: id(2), scheduled_date: null })] }),
  });
  assert.equal(progress.complete, true);
  assert.deepEqual(progress.items.map((i) => i.label), ["背景已建", "1 个岗位", "1 份报告", "2 项练习待安排"]);
});

test("本周：周一到周日七格，今天按服务端日期判定，已跳过与逾期未完成不计", () => {
  const week = homeWeek(schedule({
    today: "2026-12-16",
    items: [
      // 周一这条已经过期且没做完：它属于「待安排」，不再占本周的格子。
      item({ id: id(1), scheduled_date: "2026-12-14" }),
      item({ id: id(2), scheduled_date: "2026-12-16", estimated_minutes: 45 }),
      item({ id: id(3), scheduled_date: "2026-12-16", status: "skipped" }),
      item({ id: id(4), scheduled_date: "2026-12-20" }),
      item({ id: id(5), scheduled_date: "2026-12-21" }),
    ],
  }));
  assert.equal(week.days.length, 7);
  assert.equal(week.start, "2026-12-14");
  assert.equal(week.end, "2026-12-20");
  assert.deepEqual(week.days.map((d) => d.label), ["一", "二", "三", "四", "五", "六", "日"]);
  assert.deepEqual(week.days.map((d) => d.day), ["14", "15", "16", "17", "18", "19", "20"]);
  assert.deepEqual(week.days.map((d) => d.count), [0, 0, 1, 0, 0, 0, 1]);
  assert.equal(week.days[2]!.isToday, true);
  assert.equal(week.days.filter((d) => d.isToday).length, 1);
  assert.equal(week.count, 2);
  assert.equal(week.minutes, 75);
});

test("本周：已完成项按完成日期归属，逾期未完成不再算进本周", () => {
  const week = homeWeek(schedule({
    today: "2026-12-16",
    items: [
      item({ id: id(1), scheduled_date: "2026-12-10", status: "completed", completed_at: "2026-12-16T02:00:00Z" }),
      item({ id: id(2), scheduled_date: "2026-12-10" }),
    ],
  }));
  assert.equal(week.days[2]!.count, 1);
  assert.equal(week.count, 1);
});

test("今天：保留已处理条目用于原地反馈，待办数量与耗时只算未处理项", () => {
  const today = homeToday(schedule({
    items: [
      item({ id: id(1), priority: 2 }),
      item({ id: id(2), priority: 1, status: "completed", completed_at: "2026-12-16T02:00:00Z" }),
      item({ id: id(3), priority: 3, status: "skipped" }),
      item({ id: id(4), scheduled_date: "2026-12-17" }),
    ],
  }));
  assert.deepEqual(today.items.map((i) => i.id), [id(2), id(1), id(3)]);
  assert.equal(today.pending, 1);
  assert.equal(today.minutes, 30);
});

test("待安排：没有日期或已过期且未处理的条目才计入", () => {
  assert.equal(homeBacklog(schedule({
    today: "2026-12-16",
    items: [
      item({ id: id(1), scheduled_date: null }),
      item({ id: id(2), scheduled_date: "2026-12-10" }),
      item({ id: id(3), scheduled_date: "2026-12-10", status: "completed", completed_at: "2026-12-16T02:00:00Z" }),
      item({ id: id(4), scheduled_date: "2026-12-18" }),
    ],
  })), 2);
});

test("最近报告：同一岗位合并成一行，标出最新与版本数", () => {
  const reports = homeReports([
    task({ task_id: id(1), updated_at: "2026-12-10T10:00:00Z" }),
    task({ task_id: id(2), updated_at: "2026-12-15T10:00:00Z" }),
    task({ task_id: id(3), goal: "围绕Go开发整理本次面试准备内容", updated_at: "2026-12-16T10:00:00Z", status: "partial" }),
  ]);
  assert.deepEqual(reports.map((r) => r.key), ["围绕Go开发整理本次面试准备内容", "围绕Java开发工程师整理本次面试准备内容"]);
  assert.equal(reports[1]!.date, "2026-12-15");
  assert.equal(reports[0]!.title, "Go开发");
  assert.equal(reports[0]!.partial, true);
  assert.equal(reports[0]!.latest, true);
  assert.equal(reports[1]!.versions, 2);
  assert.equal(reports[1]!.latest, false);
  assert.equal(reports[1]!.date, "2026-12-15");
});

test("下一步：待确认方案优先于今天的练习，并指向方案页", () => {
  const waiting = task({ task_id: id(5), status: "waiting_user", pending_action: "confirmation", updated_at: "2026-12-16T08:30:00Z", report_available: false });
  const focus = nextAction({
    overview: { ...empty, current: waiting, waiting: [waiting] },
    schedule: schedule(),
    hasProfile: true,
    hasRoles: true,
  });
  assert.equal(focus?.kind, "confirm");
  assert.equal(focus?.tag, "待确认");
  assert.equal(focus?.title, "Java开发工程师");
  assert.equal(focus?.primary.href, `/research/${id(5)}/plan`);
  assert.equal(focus?.primary.label, "确认并开始");
  assert.equal(focus?.secondary?.href, "/preparation");
});

test("下一步：待补充的追问指向任务页而不是方案页", () => {
  const waiting = task({ task_id: id(5), status: "waiting_user", pending_action: "questions", report_available: false });
  const focus = nextAction({
    overview: { ...empty, waiting: [waiting] },
    schedule: schedule(),
    hasProfile: true,
    hasRoles: true,
  });
  assert.equal(focus?.tag, "待补充");
  assert.equal(focus?.primary.href, `/research/${id(5)}`);
});

test("下一步：没有待办但今天有安排时，主按钮跳到每日安排", () => {
  const focus = nextAction({ overview: empty, schedule: schedule(), hasProfile: true, hasRoles: true });
  assert.equal(focus?.kind, "today");
  assert.equal(focus?.title, "今天有 1 项安排");
  assert.equal(focus?.meta, "共 30 分钟");
  assert.equal(focus?.primary.href, "/preparation");
  assert.equal(focus?.primary.label, "开始今天的安排");
});

test("下一步：今天没有待办时改给引导，而不是继续说今天有安排", () => {
  const focus = nextAction({
    overview: empty,
    schedule: schedule({ items: [item({ status: "completed", completed_at: "2026-12-16T02:00:00Z" })] }),
    hasProfile: true,
    hasRoles: true,
  });
  assert.equal(focus?.kind, "guide");
  assert.equal(focus?.title, "开始第一次面试准备");
});

test("下一步：新用户先补背景，再加岗位", () => {
  const noProfile = nextAction({ overview: empty, schedule: schedule({ items: [] }), hasProfile: false, hasRoles: false });
  assert.equal(noProfile?.primary.href, "/profile");
  const noRoles = nextAction({ overview: empty, schedule: schedule({ items: [] }), hasProfile: true, hasRoles: false });
  assert.equal(noRoles?.primary.href, "/roles");
});

test("下一步：准备任务或练习安排读不到时返回 null，不猜一个可能已完成的步骤", () => {
  assert.equal(nextAction({ overview: null, schedule: schedule(), hasProfile: true, hasRoles: true }), null);
  assert.equal(nextAction({ overview: empty, schedule: null, hasProfile: true, hasRoles: true }), null);
});

test("下一步：背景和岗位都读不到时只请用户去核对，不替他们判断进度", () => {
  const focus = nextAction({ overview: empty, schedule: schedule({ items: [] }), hasProfile: null, hasRoles: null });
  assert.equal(focus?.kind, "guide");
  assert.equal(focus?.primary.href, "/profile");
  assert.equal(focus?.secondary?.href, "/roles");
  // 有报告时优先给"下一轮准备"，不因为背景读不到就把老用户指回第一步。
  const returning = nextAction({
    overview: { ...empty, results: [task()] },
    schedule: schedule({ items: [] }),
    hasProfile: null,
    hasRoles: null,
  });
  assert.equal(returning?.title, "开始下一轮面试准备");
});

test("待办：同一目标的重复待办合并，个数计入 more", () => {
  const a = task({ task_id: id(1), status: "waiting_user", pending_action: "confirmation", report_available: false, updated_at: "2026-12-16T08:00:00Z" });
  const b = task({ task_id: id(2), status: "waiting_user", pending_action: "confirmation", report_available: false, updated_at: "2026-12-16T09:00:00Z" });
  const c = task({ task_id: id(3), goal: "围绕Go开发整理本次面试准备内容", status: "waiting_user", pending_action: "questions", report_available: false, updated_at: "2026-12-16T07:00:00Z" });
  const groups = homeWaiting({ ...empty, waiting: [a, b, c] });
  assert.equal(groups.length, 2);
  assert.equal(groups[0]![0]!.task_id, id(2));
  const focus = nextAction({ overview: { ...empty, waiting: [a, b, c] }, schedule: schedule(), hasProfile: true, hasRoles: true });
  assert.equal(focus?.more, 1);
});

test("失败回滚用的乐观状态满足接口对状态的要求", () => {
  const original = schedule();
  const completed = withItemStatus(original, id(1), "completed");
  assert.equal(completed.items[0]!.status, "completed");
  assert.ok(completed.items[0]!.completed_at);
  assert.equal(original.items[0]!.status, "accepted");
  const skipped = withItemStatus(original, id(1), "skipped");
  assert.equal(skipped.items[0]!.status, "skipped");
  assert.equal(skipped.items[0]!.completed_at, null);
  assert.equal(parseSchedule(skipped).items[0]!.status, "skipped");
  const reopened = withItemStatus(completed, id(1), "accepted");
  assert.equal(reopened.items[0]!.status, "accepted");
  assert.equal(reopened.items[0]!.completed_at, null);
  assert.equal(parseSchedule(reopened).items[0]!.status, "accepted");
});

test("时间格式：只到分钟，无效值不编造", () => {
  assert.equal(homeDate("2026-12-16T08:30:00Z"), homeDate(new Date("2026-12-16T08:30:00Z").toISOString()));
  assert.equal(homeDate("not-a-date"), "未记录");
});

test("短日期：只写月日，无效值不编造", () => {
  assert.equal(homeMonthDay("2026-12-19"), "12月19日");
  assert.equal(homeMonthDay("2026-01-05"), "1月5日");
  assert.equal(homeMonthDay("not-a-date"), "未记录");
});

test("首页区分报告总数与最近预览，直接打开最新一份报告", () => {
  const results = [task(), task({ task_id: id(8) }), task({ task_id: id(7), updated_at: "2026-12-16T10:00:00Z" })];
  assert.equal(reportCount({ ...empty, results }), null);
  assert.equal(reportCount({ ...empty, results, report_count: 11 }), 11);
  assert.equal(homeReports(results)[0]?.href, "/research/" + id(7) + "/report");
});

test("首页优先继续正在进行或等待恢复的任务", () => {
  for (const status of ["running", "queued", "paused", "reconciling", "retry_wait"]) {
    const current = task({ status, report_available: false });
    const action = nextAction({ overview: { ...empty, current }, schedule: schedule({ items: [] }), hasRoles: true, hasProfile: true });
    assert.equal(action?.primary.href, "/research/" + current.task_id);
    if (status === "retry_wait") {
      assert.equal(action?.primary.label, "核对恢复条件");
      assert.match(action?.note ?? "", /确认发布/);
    }
  }
});
