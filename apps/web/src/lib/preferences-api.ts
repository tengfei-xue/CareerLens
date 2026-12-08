import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
export const TIMEZONES = [
  { value: "Asia/Shanghai", label: "中国标准时间 · 上海" },
  { value: "Asia/Hong_Kong", label: "香港时间" },
  { value: "Asia/Tokyo", label: "日本时间 · 东京" },
  { value: "UTC", label: "协调世界时 · UTC" },
  { value: "America/Los_Angeles", label: "美国太平洋时间 · 洛杉矶" },
  { value: "America/New_York", label: "美国东部时间 · 纽约" },
  { value: "Europe/London", label: "英国时间 · 伦敦" },
] as const;
export type DisplayTimezone = typeof TIMEZONES[number]["value"];
export type PreferenceValues = { time_budget_seconds: 600 | 1200 | 1800; timezone: DisplayTimezone };
export type TaskReminderPreferences = { questions: boolean; results: boolean; interrupted: boolean };
export type TaskReminderKind = keyof TaskReminderPreferences;
export type LearningUpdatePreferences = { enabled: boolean; notify_new: boolean };
export type TaskReminder = { task_id: string; goal: string; updated_at: string; kind: TaskReminderKind };
export type Preferences = PreferenceValues & {
  revision: number; updated_at: string | null; reminders: TaskReminderPreferences; learning_updates: LearningUpdatePreferences;
};
export const DEFAULT_PREFERENCES: PreferenceValues = { time_budget_seconds: 600, timezone: "Asia/Shanghai" };
export const DEFAULT_REMINDERS: TaskReminderPreferences = { questions: false, results: false, interrupted: false };
export const DEFAULT_LEARNING_UPDATES: LearningUpdatePreferences = { enabled: false, notify_new: false };

export class PreferencesApiError extends Error {
  readonly status: number;
  constructor(status: number) { super("偏好请求未完成"); this.status = status; }
}
export class TaskRemindersApiError extends Error {
  readonly status: number;
  constructor(status: number) { super("任务提醒请求未完成"); this.status = status; }
}
function validTimestamp(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    Number.isFinite(Date.parse(value));
}
function validValues(value: unknown): value is PreferenceValues {
  if (!value || typeof value !== "object") return false;
  const d = value as Record<string, unknown>;
  return [600, 1200, 1800].includes(d.time_budget_seconds as number) && TIMEZONES.some((zone) => zone.value === d.timezone);
}
function validReminders(value: unknown): value is TaskReminderPreferences {
  if (!value || typeof value !== "object") return false;
  const d = value as Record<string, unknown>;
  return typeof d.questions === "boolean" && typeof d.results === "boolean" && typeof d.interrupted === "boolean";
}
function validLearningUpdates(value: unknown): value is LearningUpdatePreferences {
  if (!value || typeof value !== "object") return false;
  const d = value as Record<string, unknown>;
  return typeof d.enabled === "boolean" && typeof d.notify_new === "boolean" &&
    (d.enabled || !d.notify_new);
}
function parse(value: unknown): Preferences {
  const d = value as Preferences;
  const reminders = d.reminders === undefined ? DEFAULT_REMINDERS : d.reminders;
  const learningUpdates = d.learning_updates === undefined ? DEFAULT_LEARNING_UPDATES : d.learning_updates;
  if (!validValues(value) || !Number.isSafeInteger(d.revision) || d.revision < 0 || d.revision > 100001 ||
      !(d.updated_at === null && d.revision === 0 || d.revision > 0 && typeof d.updated_at === "string" &&
        validTimestamp(d.updated_at)) || !validReminders(reminders) || !validLearningUpdates(learningUpdates)) {
    throw new Error("偏好数据格式无法识别");
  }
  return {
    revision: d.revision, time_budget_seconds: d.time_budget_seconds, timezone: d.timezone, updated_at: d.updated_at,
    reminders: { ...reminders }, learning_updates: { ...learningUpdates },
  };
}
async function request(init?: RequestInit): Promise<Preferences> {
  const response = await fetch(ORIGIN + "/v1/preferences", { cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(8000), ...init });
  if (!response.ok) throw new PreferencesApiError(response.status);
  return parse(await response.json());
}
export function fetchPreferences(): Promise<Preferences> { return request(); }
export function savePreferences(
  expectedRevision: number,
  values: PreferenceValues,
  reminders?: TaskReminderPreferences,
  learningUpdates?: LearningUpdatePreferences,
): Promise<Preferences> {
  if (!validValues(values) || (reminders !== undefined && !validReminders(reminders)) ||
      (learningUpdates !== undefined && !validLearningUpdates(learningUpdates)) ||
      !Number.isSafeInteger(expectedRevision) || expectedRevision < 0 || expectedRevision > 100000) {
    return Promise.reject(new Error("偏好内容无效"));
  }
  return request({ method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      expected_revision: expectedRevision, time_budget_seconds: values.time_budget_seconds, timezone: values.timezone,
      ...(reminders ? { reminders: { questions: reminders.questions, results: reminders.results, interrupted: reminders.interrupted } } : {}),
      ...(learningUpdates ? { learning_updates: {
        enabled: learningUpdates.enabled, notify_new: learningUpdates.notify_new,
      } } : {}),
    }) });
}
function parseTaskReminders(value: unknown): TaskReminder[] {
  if (!value || typeof value !== "object") throw new Error("任务提醒格式无法识别");
  const items = (value as { items?: unknown }).items;
  if (!Array.isArray(items) || items.length > 20) throw new Error("任务提醒格式无法识别");
  return items.map((item) => {
    if (!item || typeof item !== "object") throw new Error("任务提醒格式无法识别");
    const row = item as Record<string, unknown>;
    if (typeof row.task_id !== "string" ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(row.task_id) ||
        typeof row.goal !== "string" || !row.goal.trim() || !validTimestamp(row.updated_at) ||
        !["questions", "results", "interrupted"].includes(row.kind as string)) {
      throw new Error("任务提醒格式无法识别");
    }
    return { task_id: row.task_id, goal: row.goal, updated_at: row.updated_at, kind: row.kind as TaskReminderKind };
  });
}
export async function fetchTaskReminders(): Promise<TaskReminder[]> {
  const response = await fetch(ORIGIN + "/v1/task-reminders", {
    cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new TaskRemindersApiError(response.status);
  return parseTaskReminders(await response.json());
}
export function formatPreferenceTime(value: string | null, timezone: DisplayTimezone): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(value));
}
