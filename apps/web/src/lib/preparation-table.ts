import { DEFAULT_PREPARATION } from "./preferences-api.ts";
import type { Availability, Schedule, ScheduleItem } from "./preparation-schedule-api.ts";

export type PreparationScope = "all" | "today" | "backlog";
export type PreparationStatus = "all" | "pending" | "completed" | "skipped";

export function pendingItem(item: ScheduleItem): boolean {
  return item.status === "suggested" || item.status === "accepted";
}

export function comparePreparationItems(left: ScheduleItem, right: ScheduleItem): number {
  const rank = (item: ScheduleItem) => pendingItem(item) ? 0 : item.status === "skipped" ? 1 : 2;
  return rank(left) - rank(right) ||
    (left.scheduled_date ?? "9999-12-31").localeCompare(right.scheduled_date ?? "9999-12-31") ||
    left.priority - right.priority || left.id.localeCompare(right.id);
}

export function filterPreparationItems(items: readonly ScheduleItem[], scope: PreparationScope, status: PreparationStatus, role: string, today: string, roleOf: (item: ScheduleItem) => string): ScheduleItem[] {
  return items.filter((item) =>
    (scope === "all" || scope === "today" && item.scheduled_date === today || scope === "backlog" && item.scheduled_date === null && pendingItem(item)) &&
    (status === "all" || status === "pending" && pendingItem(item) || item.status === status) &&
    (role === "all" || roleOf(item) === role),
  ).sort(comparePreparationItems);
}

export function addDays(value: string, amount: number): string {
  const day = new Date(value + "T00:00:00Z");
  day.setUTCDate(day.getUTCDate() + amount);
  return day.toISOString().slice(0, 10);
}

export function nextMonday(value: string): string {
  return addDays(value, 8 - (new Date(value + "T00:00:00Z").getUTCDay() || 7));
}

export function preparationDateLabel(value: string | null, today: string): string {
  if (!value) return "未排期";
  const date = value.slice(5).replace("-", "/");
  if (value === today) return `今天 ${date}`;
  const weekday = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][new Date(value + "T00:00:00Z").getUTCDay()];
  return `${weekday} ${date}`;
}

export function availabilityFor(plan: Schedule, usePreferences = false): Availability {
  const previous = usePreferences ? null : plan.availability;
  const defaults = plan.planning_defaults ?? DEFAULT_PREPARATION;
  const days = previous?.preferred_weekdays ?? defaults.preferred_days;
  const minutes = previous?.daily_minutes ?? defaults.daily_minutes;
  return {
    timezone: previous?.timezone ?? plan.planning_defaults?.timezone ?? plan.timezone,
    start_date: previous && previous.start_date > plan.today ? previous.start_date : plan.today,
    target_date: previous && previous.target_date >= plan.today ? previous.target_date : addDays(plan.today, 27),
    daily_minutes: minutes,
    weekly_minutes: previous?.weekly_minutes ?? minutes * days.length,
    preferred_weekdays: [...days],
  };
}
