import { API_CREDENTIALS } from "./api-credentials.ts";
const ORIGIN = "http://127.0.0.1:8000";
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
export type PreferenceValues = { time_budget_seconds: 600 | 1200; timezone: DisplayTimezone };
export type Preferences = PreferenceValues & { revision: number; updated_at: string | null };
export const DEFAULT_PREFERENCES: PreferenceValues = { time_budget_seconds: 600, timezone: "Asia/Shanghai" };

export class PreferencesApiError extends Error {
  readonly status: number;
  constructor(status: number) { super("偏好请求未完成"); this.status = status; }
}
function validValues(value: unknown): value is PreferenceValues {
  if (!value || typeof value !== "object") return false;
  const d = value as Record<string, unknown>;
  return [600, 1200].includes(d.time_budget_seconds as number) && TIMEZONES.some((zone) => zone.value === d.timezone);
}
function parse(value: unknown): Preferences {
  const d = value as Preferences;
  if (!validValues(value) || !Number.isSafeInteger(d.revision) || d.revision < 0 || d.revision > 100001 ||
      !(d.updated_at === null && d.revision === 0 || d.revision > 0 && typeof d.updated_at === "string" &&
        /^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(d.updated_at) && Number.isFinite(Date.parse(d.updated_at)))) {
    throw new Error("偏好数据格式无法识别");
  }
  return { revision: d.revision, time_budget_seconds: d.time_budget_seconds, timezone: d.timezone, updated_at: d.updated_at };
}
async function request(init?: RequestInit): Promise<Preferences> {
  const response = await fetch(ORIGIN + "/v1/preferences", { cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(8000), ...init });
  if (!response.ok) throw new PreferencesApiError(response.status);
  return parse(await response.json());
}
export function fetchPreferences(): Promise<Preferences> { return request(); }
export function savePreferences(expectedRevision: number, values: PreferenceValues): Promise<Preferences> {
  if (!validValues(values) || !Number.isSafeInteger(expectedRevision) || expectedRevision < 0 || expectedRevision > 100000) {
    return Promise.reject(new Error("偏好内容无效"));
  }
  return request({ method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_revision: expectedRevision, time_budget_seconds: values.time_budget_seconds, timezone: values.timezone }) });
}
export function formatPreferenceTime(value: string | null, timezone: DisplayTimezone): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(value));
}
