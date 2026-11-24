import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { TIMEZONES, type DisplayTimezone } from "./preferences-api.ts";

export type Availability = { timezone: DisplayTimezone; start_date: string; target_date: string; daily_minutes: number; weekly_minutes: number; preferred_weekdays: number[] };
export type ScheduleItem = { id: string; title: string; instructions: string; estimated_minutes: number; priority: number; origin: "manual" | "report"; status: "suggested" | "accepted" | "completed" | "skipped"; scheduled_date: string | null; user_override: boolean; completion_note: string; completed_at: string | null; source_task_id: string | null; source_report_id: string | null };
export type Schedule = { revision: number; availability: Availability | null; items: ScheduleItem[]; today: string; timezone: DisplayTimezone; updated_at: string | null; imported_count?: number; capacity?: { limit: number; used: number; removed: number } };
export type SchedulePreview = { revision: number; today: string; availability: Availability; items: ScheduleItem[]; preview_digest: string; changes: { item_id: string; previous_date: string | null; proposed_date: string | null }[]; unscheduled: { item_id: string; reason: string }[]; conflicts: { day: string; reason: string }[] };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const integer = (v: unknown, min: number, max: number): v is number => typeof v === "number" && Number.isInteger(v) && v >= min && v <= max;
export function validDay(v: unknown): v is string {
  return typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v + "T00:00:00Z")) && new Date(v + "T00:00:00Z").toISOString().slice(0, 10) === v;
}
function validAvailability(v: unknown): v is Availability {
  if (!record(v) || !TIMEZONES.some((z) => z.value === v.timezone) || !validDay(v.start_date) || !validDay(v.target_date) || !integer(v.daily_minutes, 15, 480) || !integer(v.weekly_minutes, 15, 3360) || !Array.isArray(v.preferred_weekdays)) return false;
  const days = (Date.parse(v.target_date) - Date.parse(v.start_date)) / 86400000;
  return days >= 0 && days <= 365 && v.preferred_weekdays.length > 0 && v.preferred_weekdays.every((d) => integer(d, 1, 7)) && new Set(v.preferred_weekdays).size === v.preferred_weekdays.length;
}
function validItem(v: unknown): v is ScheduleItem {
  if (!record(v)) return false;
  return typeof v.id === "string" && UUID.test(v.id) && typeof v.title === "string" && !!v.title.trim() && v.title.length <= 240 && typeof v.instructions === "string" && v.instructions.length <= 16000 && integer(v.estimated_minutes, 15, 480) && integer(v.priority, 1, 3) && ["manual", "report"].includes(v.origin as string) && ["suggested", "accepted", "completed", "skipped"].includes(v.status as string) && (v.scheduled_date === null || validDay(v.scheduled_date)) && typeof v.user_override === "boolean" && typeof v.completion_note === "string" && v.completion_note.length <= 1000 && (v.completed_at === null || typeof v.completed_at === "string" && Number.isFinite(Date.parse(v.completed_at))) && (v.status === "completed") === (v.completed_at !== null) && (v.origin === "manual" ? v.source_task_id === null && v.source_report_id === null : typeof v.source_task_id === "string" && UUID.test(v.source_task_id) && typeof v.source_report_id === "string" && UUID.test(v.source_report_id));
}
export function parseSchedule(value: unknown): Schedule {
  if (!record(value) || !integer(value.revision, 0, 1000000000) || !(value.availability === null || validAvailability(value.availability)) || !Array.isArray(value.items) || value.items.length > 500 || !value.items.every(validItem) || new Set(value.items.map((i) => i.id)).size !== value.items.length || !validDay(value.today) || !TIMEZONES.some((z) => z.value === value.timezone) || !(value.updated_at === null || typeof value.updated_at === "string" && Number.isFinite(Date.parse(value.updated_at)))) throw new Error("准备计划数据格式无法识别");
  if (value.capacity !== undefined && (!record(value.capacity) || value.capacity.limit !== 500 || !integer(value.capacity.used, 0, 500) || !integer(value.capacity.removed, 0, value.capacity.used) || value.capacity.used - value.capacity.removed !== value.items.length)) throw new Error("准备计划容量数据格式无法识别");
  if (value.imported_count !== undefined && !integer(value.imported_count, 0, value.items.length)) throw new Error("准备计划加入数量无法识别");
  return value as unknown as Schedule;
}
function parsePreview(value: unknown): SchedulePreview {
  if (!record(value) || !validAvailability(value.availability) || !integer(value.revision, 0, 1000000000) || !validDay(value.today) || typeof value.preview_digest !== "string" || !/^[a-f0-9]{64}$/.test(value.preview_digest) || !Array.isArray(value.items) || value.items.length > 500 || !value.items.every((item) => record(item) && (item.status === "removed" || validItem(item))) || !Array.isArray(value.changes) || !value.changes.every((v) => record(v) && typeof v.item_id === "string" && UUID.test(v.item_id) && (v.previous_date === null || validDay(v.previous_date)) && (v.proposed_date === null || validDay(v.proposed_date))) || !Array.isArray(value.unscheduled) || !value.unscheduled.every((v) => record(v) && typeof v.item_id === "string" && UUID.test(v.item_id) && ["exceeds_daily_budget", "insufficient_capacity"].includes(v.reason as string)) || !Array.isArray(value.conflicts) || !value.conflicts.every((v) => record(v) && validDay(v.day) && ["outside_preferred_days", "daily_budget_exceeded", "weekly_budget_exceeded"].includes(v.reason as string))) throw new Error("排程预览格式无法识别");
  return value as unknown as SchedulePreview;
}
export class ScheduleApiError extends Error {
  readonly status: number;
  constructor(status: number, code?: string) { super(code === "SCHEDULE_ITEM_LIMIT" ? "准备计划已达到 500 条记录上限（包含已移除记录）。现有行动仍可调整。" : status === 409 ? "计划已发生变化，请重新读取后再操作。" : "准备计划暂时无法保存，请检查连接后重新读取，核对操作是否已生效。"); this.status = status; }
}
async function request(path = "", method = "GET", body?: unknown): Promise<unknown> {
  const response = await fetch(ORIGIN + "/v1/preparation-schedule" + path, { method, cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(10000), ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}) });
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const code = record(body) && record(body.error) && typeof body.error.code === "string" ? body.error.code : undefined;
    throw new ScheduleApiError(response.status, code);
  }
  return response.json();
}
export async function fetchSchedule(): Promise<Schedule> { return parseSchedule(await request()); }
export async function addScheduleItem(revision: number, item: { id: string; title: string; estimated_minutes: number; priority: number; scheduled_date: string | null }): Promise<Schedule> { return parseSchedule(await request("/items", "POST", { expected_revision: revision, ...item })); }
export async function changeScheduleItem(revision: number, id: string, action: "edit" | "accept" | "complete" | "skip" | "reopen" | "remove", fields: Record<string, unknown> = {}): Promise<Schedule> {
  if (!UUID.test(id)) throw new Error("任务标识无效");
  return parseSchedule(await request("/items/" + id, "PATCH", { ...fields, expected_revision: revision, action }));
}
export async function previewSchedule(revision: number, availability: Availability): Promise<SchedulePreview> { return parsePreview(await request("/preview", "POST", { expected_revision: revision, availability })); }
export async function applySchedule(preview: SchedulePreview): Promise<Schedule> { return parseSchedule(await request("/apply", "POST", { expected_revision: preview.revision, availability: preview.availability, preview_digest: preview.preview_digest })); }
export async function importReportSchedule(revision: number, taskId: string): Promise<Schedule> {
  if (!UUID.test(taskId)) throw new Error("成果标识无效");
  return parseSchedule(await request("/import-report", "POST", { expected_revision: revision, task_id: taskId }));
}
export function scheduleWeekMinutes(schedule: Schedule): number {
  const { start, end } = scheduleWeek(schedule.today);
  const completionDate = new Intl.DateTimeFormat("en", {
    timeZone: schedule.timezone, year: "numeric", month: "2-digit", day: "2-digit",
  });
  let minutes = 0;
  for (const item of schedule.items) {
    if (item.status === "skipped") continue;
    let day = item.scheduled_date;
    if (item.completed_at) {
      const parts = Object.fromEntries(completionDate.formatToParts(new Date(item.completed_at))
        .map(({ type, value }) => [type, value]));
      day = [parts.year, parts.month, parts.day].join("-");
    } else if (!day || day < schedule.today) {
      continue;
    }
    if (day && day >= start && day <= end) minutes += item.estimated_minutes;
  }
  return minutes;
}
export function scheduleWeek(today: string): { start: string; end: string } {
  const day = new Date(today + "T00:00:00Z");
  day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
  const start = day.toISOString().slice(0, 10);
  day.setUTCDate(day.getUTCDate() + 6);
  return { start, end: day.toISOString().slice(0, 10) };
}
