import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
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

/* 准备节奏与提醒：后端 0101 起随 /v1/preferences 一起返回。旧服务不返回这些
   字段时按可选读取，缺失即回落到服务端默认值，页面照常可用。 */
export const FEEDBACK_TONES = [
  { value: "direct", label: "简洁直接（推荐）" },
  { value: "strict", label: "严格面试官" },
  { value: "warm", label: "循序鼓励" },
] as const;
export type FeedbackTone = (typeof FEEDBACK_TONES)[number]["value"];
export const DAILY_MINUTES = [15, 30, 45, 60] as const;
export type DailyMinutes = (typeof DAILY_MINUTES)[number];
export type PreparationPreferences = {
  feedback_tone: FeedbackTone;
  daily_minutes: DailyMinutes;
  preferred_days: number[];
  global_note: string;
  notify_report_done: boolean;
  notify_overdue: boolean;
};
export type ContextPrivacyPreferences = {
  use_personal_background: boolean;
  use_saved_sources: boolean;
};
export const DEFAULT_PREPARATION: PreparationPreferences = {
  feedback_tone: "direct",
  daily_minutes: 30,
  preferred_days: [1, 2, 3, 4, 5],
  global_note: "",
  notify_report_done: false,
  notify_overdue: false,
};
export const DEFAULT_CONTEXT_PRIVACY: ContextPrivacyPreferences = {
  use_personal_background: true,
  use_saved_sources: true,
};

export type Preferences = PreferenceValues & {
  revision: number; updated_at: string | null; reminders: TaskReminderPreferences; learning_updates: LearningUpdatePreferences;
  preparation: PreparationPreferences; privacy: ContextPrivacyPreferences;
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
function validPreparation(value: unknown): value is PreparationPreferences {
  if (!value || typeof value !== "object") return false;
  const d = value as Record<string, unknown>;
  return FEEDBACK_TONES.some((tone) => tone.value === d.feedback_tone) &&
    (DAILY_MINUTES as readonly number[]).includes(d.daily_minutes as number) &&
    Array.isArray(d.preferred_days) &&
    d.preferred_days.length >= 1 && d.preferred_days.length <= 7 &&
    d.preferred_days.every((day) => Number.isInteger(day) && (day as number) >= 1 && (day as number) <= 7) &&
    new Set(d.preferred_days).size === d.preferred_days.length &&
    typeof d.global_note === "string" && d.global_note.length <= 2000 &&
    typeof d.notify_report_done === "boolean" && typeof d.notify_overdue === "boolean";
}
export function validContextPrivacy(value: unknown): value is ContextPrivacyPreferences {
  if (!value || typeof value !== "object") return false;
  const d = value as Record<string, unknown>;
  return typeof d.use_personal_background === "boolean" && typeof d.use_saved_sources === "boolean";
}
function parse(value: unknown): Preferences {
  const d = value as Preferences;
  const reminders = d.reminders === undefined ? DEFAULT_REMINDERS : d.reminders;
  const learningUpdates = d.learning_updates === undefined ? DEFAULT_LEARNING_UPDATES : d.learning_updates;
  const preparation = d.preparation === undefined ? DEFAULT_PREPARATION : d.preparation;
  const privacy = d.privacy === undefined ? DEFAULT_CONTEXT_PRIVACY : d.privacy;
  if (!validValues(value) || !Number.isSafeInteger(d.revision) || d.revision < 0 || d.revision > 100001 ||
      !(d.updated_at === null && d.revision === 0 || d.revision > 0 && typeof d.updated_at === "string" &&
        validTimestamp(d.updated_at)) || !validReminders(reminders) || !validLearningUpdates(learningUpdates) ||
      !validPreparation(preparation) || !validContextPrivacy(privacy)) {
    throw new Error("偏好数据格式无法识别");
  }
  return {
    revision: d.revision, time_budget_seconds: d.time_budget_seconds, timezone: d.timezone, updated_at: d.updated_at,
    reminders: { ...reminders }, learning_updates: { ...learningUpdates },
    preparation: { ...preparation, preferred_days: [...preparation.preferred_days] },
    privacy: { ...privacy },
  };
}
async function request(init?: RequestInit): Promise<Preferences> {
  const response = await readFetch(ORIGIN + "/v1/preferences", { cache: "no-store", credentials: API_CREDENTIALS, ...init });
  if (!response.ok) throw new PreferencesApiError(response.status);
  return parse(await response.json());
}
export function fetchPreferences(): Promise<Preferences> { return request(); }
export function savePreferences(
  expectedRevision: number,
  values: PreferenceValues,
  reminders?: TaskReminderPreferences,
  learningUpdates?: LearningUpdatePreferences,
  preparation?: PreparationPreferences,
  privacy?: ContextPrivacyPreferences,
): Promise<Preferences> {
  if (!validValues(values) || (reminders !== undefined && !validReminders(reminders)) ||
      (learningUpdates !== undefined && !validLearningUpdates(learningUpdates)) ||
      (preparation !== undefined && !validPreparation(preparation)) ||
      (privacy !== undefined && !validContextPrivacy(privacy)) ||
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
      ...(preparation ? {
        feedback_tone: preparation.feedback_tone,
        daily_minutes: preparation.daily_minutes,
        preferred_days: [...preparation.preferred_days].sort((left, right) => left - right),
        global_note: preparation.global_note.trim() ? preparation.global_note.trim() : null,
        notify_report_done: preparation.notify_report_done,
        notify_overdue: preparation.notify_overdue,
      } : {}),
      ...(privacy ? {
        use_personal_background: privacy.use_personal_background,
        use_saved_sources: privacy.use_saved_sources,
      } : {}),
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
export async function fetchTaskReminders(signal?: AbortSignal): Promise<TaskReminder[]> {
  const response = await readFetch(ORIGIN + "/v1/task-reminders", {
    cache: "no-store", credentials: API_CREDENTIALS,
  }, { signal });
  if (!response.ok) throw new TaskRemindersApiError(response.status);
  return parseTaskReminders(await response.json());
}
export function formatPreferenceTime(value: string | null, timezone: DisplayTimezone): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(value));
}

export function taskReminderLink(item: TaskReminder) {
  const path = "/research/" + item.task_id;
  return {
    key: [item.task_id, item.kind, item.updated_at].join(":"),
    href: item.kind === "results" ? path + "/report" : path,
    label: { questions: "补充回答", results: "查看报告", interrupted: "查看进度" }[item.kind],
  };
}
