import assert from "node:assert/strict";
import test from "node:test";
import { availabilityFor, addDays, comparePreparationItems, filterPreparationItems, nextMonday, preparationDateLabel } from "./preparation-table.ts";
import type { Schedule, ScheduleItem } from "./preparation-schedule-api.ts";

const item = (id: string, status: ScheduleItem["status"], scheduled_date: string | null): ScheduleItem => ({
  id, title: id, instructions: "", estimated_minutes: 30, priority: 2, origin: "manual", status,
  scheduled_date, user_override: false, completion_note: "", completed_at: status === "completed" ? "2026-12-21T00:00:00Z" : null,
  source_task_id: null, source_report_id: null,
});

test("preparation rows sort pending by date, unscheduled, skipped and completed", () => {
  const rows = [item("done", "completed", "2026-12-20"), item("backlog", "accepted", null), item("later", "accepted", "2026-12-23"), item("skip", "skipped", "2026-12-21"), item("today", "suggested", "2026-12-21")];
  assert.deepEqual(rows.sort(comparePreparationItems).map((row) => row.id), ["today", "later", "backlog", "skip", "done"]);
});

test("preparation filters keep status, scope and role orthogonal", () => {
  const rows = [item("done", "completed", "2026-12-21"), item("today", "accepted", "2026-12-21"), item("backlog", "accepted", null)];
  assert.deepEqual(filterPreparationItems(rows, "today", "pending", "all", "2026-12-21", () => "个人练习").map((row) => row.id), ["today"]);
  assert.deepEqual(filterPreparationItems(rows, "backlog", "all", "role-1", "2026-12-21", (row) => row.id === "backlog" ? "role-1" : "个人练习").map((row) => row.id), ["backlog"]);
  assert.deepEqual(filterPreparationItems(rows, "all", "completed", "all", "2026-12-21", () => "个人练习").map((row) => row.id), ["done"]);
});

test("preparation dates support arbitrary quick shortcuts across month and week", () => {
  assert.equal(addDays("2026-12-31", 1), "2027-01-01");
  assert.equal(nextMonday("2026-12-21"), "2026-12-28");
  assert.equal(nextMonday("2026-12-20"), "2026-12-21");
  assert.equal(preparationDateLabel("2026-12-21", "2026-12-21"), "今天 12/21");
  assert.equal(preparationDateLabel("2026-12-22", "2026-12-21"), "周二 12/22");
  assert.equal(preparationDateLabel(null, "2026-12-21"), "未排期");
});

test("首次排期读取偏好，后续优先采用上次确认的排期", () => {
  const plan: Schedule = { items: [], revision: 0, today: "2026-12-21", updated_at: null, timezone: "UTC", availability: null,
    planning_defaults: { daily_minutes: 15, preferred_days: [6, 7], timezone: "UTC", notify_overdue: true } };
  const initial = availabilityFor(plan);
  assert.equal(initial.daily_minutes, 15);
  assert.equal(initial.weekly_minutes, 30);
  assert.deepEqual(initial.preferred_weekdays, [6, 7]);
  const saved = { ...plan, availability: { ...initial, daily_minutes: 60, weekly_minutes: 100, target_date: "2027-02-01" } };
  assert.equal(availabilityFor(saved).weekly_minutes, 100);
  assert.equal(availabilityFor(saved).target_date, "2027-02-01");
  assert.deepEqual(availabilityFor(saved, true), initial);
});
