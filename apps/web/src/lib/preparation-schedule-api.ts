import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { editableTitle } from "./practice-label.ts";
import { TIMEZONES, DAILY_MINUTES, type PreparationPreferences, type DisplayTimezone } from "./preferences-api.ts";
import { readFetch } from "./read-retry.ts";

export type Availability = { timezone: DisplayTimezone; start_date: string; target_date: string; daily_minutes: number; weekly_minutes: number; preferred_weekdays: number[] };
export type FocusReference = { role_id: string; requirement_sha256: string };
export type ScheduleItem = { section_kind?: "gap_report" | "skill_recommendations" | "interview_checklist"; manual_role_id?: string; id: string; title: string; instructions: string; estimated_minutes: number; priority: number; origin: "manual" | "report" | "requirement"; status: "suggested" | "accepted" | "completed" | "skipped"; scheduled_date: string | null; user_override: boolean; completion_note: string; completed_at: string | null; source_task_id: string | null; source_report_id: string | null; focus?: FocusReference };
type PlanningDefaults = Pick<PreparationPreferences, "daily_minutes" | "preferred_days" | "notify_overdue"> & { timezone: DisplayTimezone };
export type Schedule = {
  planning_defaults?: PlanningDefaults;
  report_roles?: Record<string, { role_id: string; title: string; company: string | null }>;
  revision: number; availability: Availability | null; items: ScheduleItem[]; today: string; timezone: DisplayTimezone; updated_at: string | null; imported_count?: number; /* 移出后被本次导入复活的条数；后端没给时按 0 处理。 */ restored_count?: number; item_id?: string; capacity?: { limit: number; used: number; removed: number } };
export type RoleFocus = { role_id: string; role_revision: number; role_sha256: string; profile_revision: number; profile_sha256: string };
export type SchedulePreview = { revision: number; today: string; availability: Availability; items: ScheduleItem[]; preview_digest: string; changes: { item_id: string; previous_date: string | null; proposed_date: string | null }[]; unscheduled: { item_id: string; reason: string }[]; conflicts: { day: string; reason: string }[]; focused_item_ids?: string[]; role_focus?: RoleFocus };
export type ScheduleEdit = { title: string; estimated_minutes: number; priority: number; scheduled_date: string | null };
export function scheduleEditChanges(item: ScheduleItem, draft: ScheduleEdit): Partial<ScheduleEdit> | null {
  const initial: ScheduleEdit = { title: editableTitle(item), estimated_minutes: item.estimated_minutes, priority: item.priority, scheduled_date: item.scheduled_date };
  const changes = Object.fromEntries(
    (Object.keys(initial) as (keyof ScheduleEdit)[])
      .filter((key) => draft[key] !== initial[key])
      .map((key) => [key, draft[key]]),
  ) as Partial<ScheduleEdit>;
  return Object.keys(changes).length ? changes : null;
}
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SHA256 = /^[a-f0-9]{64}$/;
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
function validFocusReference(v: unknown): v is FocusReference {
  return record(v) && typeof v.role_id === "string" && UUID.test(v.role_id) && typeof v.requirement_sha256 === "string" && SHA256.test(v.requirement_sha256);
}
function validRoleFocus(v: unknown): v is RoleFocus {
  return record(v) && typeof v.role_id === "string" && UUID.test(v.role_id) && integer(v.role_revision, 1, 100000) && typeof v.role_sha256 === "string" && SHA256.test(v.role_sha256) && integer(v.profile_revision, 1, 100000) && typeof v.profile_sha256 === "string" && SHA256.test(v.profile_sha256);
}
function validItem(v: unknown): v is ScheduleItem {
  if (!record(v)) return false;
  if (v.section_kind !== undefined && (v.origin === "manual" || !["gap_report", "skill_recommendations", "interview_checklist"].includes(v.section_kind as string))) return false;
  if (v.manual_role_id !== undefined && (v.origin !== "manual" || typeof v.manual_role_id !== "string" || !UUID.test(v.manual_role_id))) return false;
  const validSource = v.origin === "manual"
    ? v.source_task_id === null && v.source_report_id === null && v.focus === undefined
    : v.origin === "report"
      ? typeof v.source_task_id === "string" && UUID.test(v.source_task_id) && typeof v.source_report_id === "string" && UUID.test(v.source_report_id)
      : v.source_task_id === null && v.source_report_id === null && validFocusReference(v.focus);
  return typeof v.id === "string" && UUID.test(v.id) && typeof v.title === "string" && !!v.title.trim() && v.title.length <= 240 && typeof v.instructions === "string" && v.instructions.length <= 16000 && integer(v.estimated_minutes, 15, 480) && integer(v.priority, 1, 3) && ["manual", "report", "requirement"].includes(v.origin as string) && ["suggested", "accepted", "completed", "skipped"].includes(v.status as string) && (v.scheduled_date === null || validDay(v.scheduled_date)) && typeof v.user_override === "boolean" && typeof v.completion_note === "string" && v.completion_note.length <= 1000 && (v.completed_at === null || typeof v.completed_at === "string" && Number.isFinite(Date.parse(v.completed_at))) && (v.status === "completed") === (v.completed_at !== null) && (v.focus === undefined || validFocusReference(v.focus)) && validSource;
}
export function parseSchedule(value: unknown): Schedule {
  if (!record(value) || !integer(value.revision, 0, 1000000000) || !(value.availability === null || validAvailability(value.availability)) || !Array.isArray(value.items) || value.items.length > 500 || !value.items.every(validItem) || new Set(value.items.map((i) => i.id)).size !== value.items.length || !validDay(value.today) || !TIMEZONES.some((z) => z.value === value.timezone) || !(value.updated_at === null || typeof value.updated_at === "string" && Number.isFinite(Date.parse(value.updated_at)))) throw new Error("练习计划数据格式无法识别");
  const defaults = value.planning_defaults;
  if (defaults !== undefined && (!record(defaults) || !TIMEZONES.some((zone) => zone.value === defaults.timezone) ||
      !DAILY_MINUTES.some((minutes) => minutes === defaults.daily_minutes) || typeof defaults.notify_overdue !== "boolean" ||
      !Array.isArray(defaults.preferred_days) || !defaults.preferred_days.length || !defaults.preferred_days.every((day) => integer(day, 1, 7)) ||
      new Set(defaults.preferred_days).size !== defaults.preferred_days.length)) throw new Error("排期偏好格式无法识别");
  const links = value.report_roles;
  if (links !== undefined && (!record(links) || !Object.entries(links).every(([key, role]) => UUID.test(key) &&
      record(role) && typeof role.role_id === "string" && UUID.test(role.role_id) && typeof role.title === "string" &&
      (role.company === null || typeof role.company === "string")))) throw new Error("练习岗位格式无法识别");
  if (value.capacity !== undefined && (!record(value.capacity) || value.capacity.limit !== 500 || !integer(value.capacity.used, 0, 500) || !integer(value.capacity.removed, 0, value.capacity.used) || value.capacity.used - value.capacity.removed !== value.items.length)) throw new Error("练习计划容量数据格式无法识别");
  if (value.imported_count !== undefined && !integer(value.imported_count, 0, value.items.length)) throw new Error("练习计划加入数量无法识别");
  if (value.restored_count !== undefined && !integer(value.restored_count, 0, value.items.length)) throw new Error("练习计划恢复数量无法识别");
  if (value.item_id !== undefined && (typeof value.item_id !== "string" || !UUID.test(value.item_id) || !value.items.some((item) => item.id === value.item_id))) throw new Error("练习计划加入条目无法识别");
  return value as unknown as Schedule;
}
function parsePreview(value: unknown): SchedulePreview {
  if (!record(value)) throw new Error("排程预览格式无法识别");
  const items = value.items;
  if (!validAvailability(value.availability) || !integer(value.revision, 0, 1000000000) || !validDay(value.today) || typeof value.preview_digest !== "string" || !SHA256.test(value.preview_digest) || !Array.isArray(items) || items.length > 500 || !items.every((item) => record(item) && (item.status === "removed" || validItem(item))) || !Array.isArray(value.changes) || !value.changes.every((v) => record(v) && typeof v.item_id === "string" && UUID.test(v.item_id) && (v.previous_date === null || validDay(v.previous_date)) && (v.proposed_date === null || validDay(v.proposed_date))) || !Array.isArray(value.unscheduled) || !value.unscheduled.every((v) => record(v) && typeof v.item_id === "string" && UUID.test(v.item_id) && ["exceeds_daily_budget", "insufficient_capacity"].includes(v.reason as string)) || !Array.isArray(value.conflicts) || !value.conflicts.every((v) => record(v) && validDay(v.day) && ["outside_preferred_days", "daily_budget_exceeded", "weekly_budget_exceeded"].includes(v.reason as string))) throw new Error("排程预览格式无法识别");
  const hasRoleFocus = value.role_focus !== undefined;
  const focusedIds = value.focused_item_ids;
  if (hasRoleFocus !== (focusedIds !== undefined)) throw new Error("岗位重点预览格式无法识别");
  if (hasRoleFocus) {
    const roleFocus = value.role_focus;
    if (!validRoleFocus(roleFocus) || !Array.isArray(focusedIds) || !focusedIds.every((itemId) => typeof itemId === "string" && UUID.test(itemId)) || new Set(focusedIds).size !== focusedIds.length || !focusedIds.every((itemId) => items.some((item) => record(item) && item.id === itemId && validFocusReference(item.focus) && item.focus.role_id === roleFocus.role_id))) throw new Error("岗位重点预览格式无法识别");
  }
  return value as unknown as SchedulePreview;
}
export class ScheduleApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  constructor(status: number, code?: string) {
    super(code === "SCHEDULE_ITEM_LIMIT" ? "每日练习已达到 500 条记录上限（包含已移除记录）。现有练习仍可调整。" : code === "SCHEDULE_ROLE_NOT_FOUND" ? "当前岗位已归档、已删除或不属于此账户。" : code === "SCHEDULE_PROFILE_NOT_FOUND" ? "当前个人背景暂不可用，请先完善个人背景。" : code === "SCHEDULE_ROLE_FOCUS_STALE" ? "岗位或个人背景已更新，请重新读取后再预览。" : code === "SCHEDULE_REPORT_ITEM_NOT_FOUND" ? "这条建议不在当前报告中，请重新读取报告。" : code === "SCHEDULE_REPORT_NOT_FOUND" ? "当前报告暂时无法加入每日安排，请重新读取报告。" : status === 409 ? "计划已发生变化，请重新读取后再操作。" : "每日练习暂时无法保存，请检查连接后重新读取，核对操作是否已生效。");
    this.status = status;
    this.code = code ?? null;
  }
}
async function request(path = "", method = "GET", body?: unknown): Promise<unknown> {
  const response = await readFetch(ORIGIN + "/v1/preparation-schedule" + path, { method, cache: "no-store", credentials: API_CREDENTIALS, ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}) }, { timeoutMs: 10000 });
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const code = record(body) && record(body.error) && typeof body.error.code === "string" ? body.error.code : undefined;
    throw new ScheduleApiError(response.status, code);
  }
  return response.json();
}
export async function fetchSchedule(): Promise<Schedule> { return parseSchedule(await request()); }
export async function addScheduleItem(revision: number, item: { id: string; title: string; estimated_minutes: number; priority: number; scheduled_date: string | null; role_id?: string | null }): Promise<Schedule> { return parseSchedule(await request("/items", "POST", { expected_revision: revision, ...item })); }
export async function changeScheduleItem(revision: number, id: string, action: "edit" | "accept" | "complete" | "skip" | "reopen" | "remove" | "restore", fields: Record<string, unknown> = {}): Promise<Schedule> {
  if (!UUID.test(id)) throw new Error("任务标识无效");
  return parseSchedule(await request("/items/" + id, "PATCH", { ...fields, expected_revision: revision, action }));
}
export async function removeScheduleItems(revision: number, ids: string[]): Promise<Schedule> {
  const item_ids = [...new Set(ids)];
  if (!item_ids.length || item_ids.length > 500 || item_ids.some((id) => !UUID.test(id))) throw new Error("练习标识无效");
  return parseSchedule(await request("/remove-items", "POST", { expected_revision: revision, item_ids }));
}

export type GapSelection = { role_id: string; requirement_line: number; requirement_sha256: string };
export async function importDiagnosticGaps(revision: number, requirements: GapSelection[]): Promise<Schedule> {
  if (!requirements.length || requirements.length > 500) throw new Error("单次可加入 1 至 500 项练习");
  return parseSchedule(await request("/diagnostic-gaps", "POST", { expected_revision: revision, requirements }));
}

export async function previewSchedule(revision: number, availability: Availability, roleFocus?: RoleFocus): Promise<SchedulePreview> { return parsePreview(await request("/preview", "POST", { expected_revision: revision, availability, ...(roleFocus ? { role_focus: roleFocus } : {}) })); }
export async function applySchedule(preview: SchedulePreview): Promise<Schedule> { return parseSchedule(await request("/apply", "POST", { expected_revision: preview.revision, availability: preview.availability, preview_digest: preview.preview_digest, role_focus: preview.role_focus })); }
export async function importReportSchedule(revision: number, taskId: string): Promise<Schedule> {
  if (!UUID.test(taskId)) throw new Error("报告标识无效");
  return parseSchedule(await request("/import-report", "POST", { expected_revision: revision, task_id: taskId }));
}
export async function importReportItem(revision: number, taskId: string, sectionKind: "gap_report" | "skill_recommendations" | "interview_checklist", requirementLine: number): Promise<Schedule> {
  if (!UUID.test(taskId) || !integer(requirementLine, 1, 100000)) throw new Error("报告建议标识无效");
  const payload = await request("/import-report-item", "POST", { expected_revision: revision, task_id: taskId, section_kind: sectionKind, requirement_line: requirementLine });
  /* item_id 必须指向视图里的某一条；后端返回了视图外的 id 时整份计划都解析失败，
     用户只会看到一句「格式无法识别」，所以这里按视图实际内容丢掉它。 */
  if (record(payload) && typeof payload.item_id === "string" && Array.isArray(payload.items)
    && !payload.items.some((item) => record(item) && item.id === payload.item_id)) {
    const { item_id: _removed, ...rest } = payload;
    return parseSchedule(rest);
  }
  return parseSchedule(payload);
}
export async function importRequirementItem(revision: number, roleId: string, requirementLine: number, kind: "gap_report" | "skill_recommendations" | "interview_checklist" = "gap_report"): Promise<Schedule> {
  if (!UUID.test(roleId) || !integer(requirementLine, 1, 100000)) throw new Error("岗位要求标识无效");
  return parseSchedule(await request("/requirement-items", "POST", { expected_revision: revision, role_id: roleId, requirement_line: requirementLine, kind }));
}
// 首页与准备页共用同一份“本周已排定”口径：跳过已移除、已跳过和早于今天仍未完成的条目，
// 已完成项按实际完成日期归属。否则同一份计划会在两个页面显示不同分钟数。
export function scheduleWeekItems(schedule: Schedule): ScheduleItem[] {
  const { start, end } = scheduleWeek(schedule.today);
  const completionDate = new Intl.DateTimeFormat("en", {
    timeZone: schedule.timezone, year: "numeric", month: "2-digit", day: "2-digit",
  });
  const items: ScheduleItem[] = [];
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
    if (day && day >= start && day <= end) items.push({ ...item, scheduled_date: day });
  }
  return items;
}
export function scheduleWeekMinutes(schedule: Schedule): number {
  return scheduleWeekItems(schedule).reduce((sum, item) => sum + item.estimated_minutes, 0);
}
export function scheduleWeek(today: string): { start: string; end: string } {
  const day = new Date(today + "T00:00:00Z");
  day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
  const start = day.toISOString().slice(0, 10);
  day.setUTCDate(day.getUTCDate() + 6);
  return { start, end: day.toISOString().slice(0, 10) };
}
/* 「安排」就是从待安排里挑一项排进日程。日期留空等于把选日期这件事全推给用户：
   点开抽屉还要自己翻日历，选完才能保存。已排到今天或之后的条目保持原日期；
   过期或还没排的条目默认排到今天，用户仍然可以改。 */
export function scheduleEditDate(item: { scheduled_date: string | null } | undefined, today: string, suggestedDate?: string): string {
  if (!item) return "";
  if (item.scheduled_date && item.scheduled_date >= today) return item.scheduled_date;
  return suggestedDate || today;
}
/* 抽屉标题叫「调整练习 / 添加练习」，按钮原来叫「保存行动」：
   同一件事在同一个面板里用了两个名字。按钮跟着标题走，并把两种场景分开说。 */
export function scheduleEditSaveLabel(hasOriginal: boolean): string {
  return hasOriginal ? "保存修改" : "添加练习";
}
/* 什么都没改时保存按钮原来可点，点了既不提示也不关闭，用户只会以为按钮坏了。
   按钮置灰之外还要就地说明原因，否则灰按钮同样让人猜。 */
export function scheduleEditHint(hasOriginal: boolean, changeCount: number): string {
  return hasOriginal && changeCount === 0 ? "还没有改动，改完再保存。" : "";
}
