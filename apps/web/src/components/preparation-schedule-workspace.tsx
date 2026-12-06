"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import PageHeader, { Panel, Surface, SurfaceHead } from "./ui/page-header";
import SideDrawer, { ConfirmDialog } from "./ui/overlays";
import { EmptyState, ErrorNotice, LoadingRegion } from "./ui/states";
import Icon from "./ui/icon";
import { Button } from "./ui/shadcn";
import { WeekdayPicker } from "./ui/weekday-picker";
import { segmentedGroupClass, segmentedItemClass } from "./ui/segmented";
import { readPreparation, type PreparationItem as LocalItem } from "../lib/preparation";
import { TIMEZONES } from "../lib/preferences-api";
import { addScheduleItem, applySchedule, changeScheduleItem, fetchSchedule, previewSchedule, scheduleWeek, scheduleWeekMinutes, ScheduleApiError, validDay, type Availability, type RoleFocus, type Schedule, type ScheduleItem, type SchedulePreview } from "../lib/preparation-schedule-api";
import { fetchRolePreparationContext, roleContextMatches, RoleApiError, type RolePreparationContext } from "../lib/roles-api";

type Draft = {
  id: string;
  title: string;
  estimated_minutes: number;
  priority: number;
  scheduled_date: string;
};
const scheduleTabs = [
  { value: "today", label: "今天" },
  { value: "week", label: "本周" },
  { value: "future", label: "后续安排" },
  { value: "pending", label: "待安排" },
  { value: "all", label: "全部" },
] as const;
type ScheduleTab = (typeof scheduleTabs)[number]["value"];
const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const statuses = {
  suggested: "系统建议",
  accepted: "已安排",
  completed: "已完成",
  skipped: "已跳过",
};

function queueTitle(item: { title: string }): string {
  const index = item.title.indexOf(" · ");
  return index > 0 ? item.title.slice(index + 3) : item.title;
}
function readableError(e: unknown, fallback: string): string {
  if (e instanceof ScheduleApiError || e instanceof RoleApiError) return e.message;
  if (e instanceof Error && e.name === "TimeoutError") return "请求超时，请检查连接后重新读取。";
  return fallback;
}
const reasons: Record<string, string> = {
  exceeds_daily_budget: "超过单日可投入时间",
  insufficient_capacity: "准备期内时间不足",
  outside_preferred_days: "已有安排不在偏好日",
  daily_budget_exceeded: "已有安排超过单日预算",
  weekly_budget_exceeded: "已有安排超过本周预算",
};
function initialAvailability(today: string): Availability {
  const end = new Date(today + "T00:00:00Z");
  end.setUTCDate(end.getUTCDate() + 27);
  return {
    timezone: "Asia/Shanghai",
    start_date: today,
    target_date: end.toISOString().slice(0, 10),
    daily_minutes: 60,
    weekly_minutes: 300,
    preferred_weekdays: [1, 2, 3, 4, 5],
  };
}

function availabilityProblem(value: Availability | null): string {
  if (!value) return "";
  if (!validDay(value.start_date) || !validDay(value.target_date)) return "请填写有效的开始日期与目标日期。";
  const days = (Date.parse(value.target_date) - Date.parse(value.start_date)) / 86400000;
  if (days < 0 || days > 365) return "目标日期须在开始日期之后，准备期最多 366 天。";
  if (!Number.isInteger(value.daily_minutes) || value.daily_minutes < 15 || value.daily_minutes > 480) return "每天可投入时间须为 15 至 480 的整数分钟。";
  if (!Number.isInteger(value.weekly_minutes) || value.weekly_minutes < 15 || value.weekly_minutes > 3360) return "每周可投入时间须为 15 至 3360 的整数分钟。";
  return value.preferred_weekdays.length ? "" : "请至少选择一个方便准备的日子。";
}

export default function PreparationScheduleWorkspace() {
  const searchParams = useSearchParams();
  const requestedView = searchParams.get("view");
  const roleId = searchParams.get("roleId")?.trim() || null;
  const requestVersion = useRef(0);
  const roleRequestVersion = useRef(0);
  const mutationActive = useRef(false);
  const [plan, setPlan] = useState<Schedule | null>(null);
  const [roleContext, setRoleContext] = useState<RolePreparationContext | null>(null);
  const [roleLoading, setRoleLoading] = useState(Boolean(roleId));
  const [roleError, setRoleError] = useState<"profile" | "role" | "service" | null>(null);
  const [error, setError] = useState("");
  const [refreshRequired, setRefreshRequired] = useState(false);
  const reloadLabel = refreshRequired && roleId ? "读取最新岗位与计划" : "读取最新计划";
  const [notice, setNotice] = useState("");
  const [feedbackSaved, setFeedbackSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<ScheduleTab>("week");
  const [local, setLocal] = useState<LocalItem[]>([]);
  const [availability, setAvailability] = useState<Availability | null>(null);
  const [schedulingMode, setSchedulingMode] = useState<"preview" | "settings">("settings");
  const [emptyAvailability, setEmptyAvailability] = useState<Availability | null>(null);
  const [preview, setPreview] = useState<SchedulePreview | null>(null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [editingOriginal, setEditingOriginal] = useState<ScheduleItem>();
  const [finishing, setFinishing] = useState<ScheduleItem | null>(null);
  const [note, setNote] = useState("");
  const [removing, setRemoving] = useState<ScheduleItem | null>(null);
  const [expandedGroup, setExpandedGroup] = useState<string | null>(null);
  const currentRoleContext = roleId && roleContext && roleContextMatches(roleId, roleContext) ? roleContext : null;
  const roleFocus: RoleFocus | null = currentRoleContext
    ? {
        role_id: currentRoleContext.role.id,
        role_revision: currentRoleContext.role.revision,
        role_sha256: currentRoleContext.role.content_sha256,
        profile_revision: currentRoleContext.profile.revision,
        profile_sha256: currentRoleContext.profile.content_sha256,
      }
    : null;
  const roleFocusPending = Boolean(roleId) && !roleFocus;
  const reload = useCallback(async () => {
    if (mutationActive.current) return;
    const version = ++requestVersion.current;
    setError("");
    setRefreshRequired(false);
    setPreview(null);
    try {
      const next = await fetchSchedule();
      if (version === requestVersion.current) setPlan(next);
    } catch (e) {
      if (version === requestVersion.current) setError(readableError(e, "计划读取失败，请检查连接后重新读取。"));
    }
  }, []);
  const reloadRole = useCallback(async () => {
    const version = ++roleRequestVersion.current;
    if (!roleId) {
      setRoleContext(null);
      setRoleError(null);
      setRoleLoading(false);
      return;
    }
    setRoleLoading(true);
    setRoleError(null);
    try {
      const next = await fetchRolePreparationContext(roleId);
      if (version !== roleRequestVersion.current) return;
      if (roleContextMatches(roleId, next)) {
        setRoleContext(next);
      } else {
        setRoleContext(null);
        setRoleError("role");
      }
    } catch (e) {
      if (version !== roleRequestVersion.current) return;
      setRoleContext(null);
      if (e instanceof RoleApiError && e.status === 409) setRoleError("profile");
      else if (e instanceof RoleApiError && e.status === 404) setRoleError("role");
      else setRoleError("service");
    } finally {
      if (version === roleRequestVersion.current) setRoleLoading(false);
    }
  }, [roleId]);
  const reloadAll = useCallback(async () => {
    await Promise.all([reload(), reloadRole()]);
  }, [reload, reloadRole]);
  useEffect(() => {
    setLocal(readPreparation());
    void reloadAll();
    return () => {
      requestVersion.current += 1;
      roleRequestVersion.current += 1;
    };
  }, [reloadAll]);
  useEffect(() => {
    setTab(scheduleTabs.find(({ value }) => value === requestedView)?.value ?? "week");
  }, [requestedView]);
  function selectTab(value: ScheduleTab) {
    setTab(value);
    const url = new URL(window.location.href);
    url.searchParams.set("view", value);
    window.history.pushState(null, "", url.pathname + url.search + url.hash);
  }
  useEffect(() => {
    if (busy || editing || availability || finishing || removing) return;
    const refresh = () => {
      if (document.visibilityState !== "hidden") void reloadAll();
    };
    const timer = window.setInterval(refresh, 60000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [busy, editing, availability, finishing, removing, reloadAll]);
  async function mutate(operation: () => Promise<Schedule>, message: string, feedback = false) {
    if (mutationActive.current) return false;
    mutationActive.current = true;
    requestVersion.current += 1;
    setBusy(true);
    setError("");
    setNotice("");
    setFeedbackSaved(false);
    setRefreshRequired(false);
    try {
      const next = await operation();
      setPlan(next);
      setPreview(null);
      setNotice(message);
      setFeedbackSaved(feedback);
      if (feedback && next.availability && next.items.some((item) => item.status === "suggested" && !item.user_override)) {
        if (roleId && !roleFocus) {
          setNotice(message + "岗位重点暂未核对，因此没有自动预览剩余安排。");
          setFeedbackSaved(false);
        } else {
          try {
            const proposed = await previewSchedule(next.revision, next.availability, roleFocus ?? undefined);
            if (proposed.changes.length || proposed.unscheduled.length || proposed.conflicts.length) {
              setAvailability(next.availability);
              setPreview(proposed);
            } else {
              setNotice(message + (proposed.role_focus && !proposed.focused_item_ids?.length ? "当前岗位没有匹配到可调整行动。" : "剩余安排无需调整。"));
              setFeedbackSaved(false);
            }
          } catch (e) {
            setRefreshRequired(e instanceof ScheduleApiError && e.status === 409);
            setError(message + "剩余安排暂时无法预览。你可以稍后重新预览。");
          }
        }
      }
      return true;
    } catch (e) {
      setPreview(null);
      setRefreshRequired(e instanceof ScheduleApiError && e.status === 409);
      setError(readableError(e, "保存失败，请重新读取并核对操作是否已生效。"));
      return false;
    } finally {
      mutationActive.current = false;
      setBusy(false);
    }
  }
  function edit(item?: ScheduleItem, suggestedDate?: string) {
    setError("");
    setEditingOriginal(item);
    setEditing({
      id: item?.id ?? crypto.randomUUID(),
      title: item?.title ?? "",
      estimated_minutes: item?.estimated_minutes ?? 30,
      priority: item?.priority ?? 2,
      scheduled_date: item?.scheduled_date || suggestedDate || "",
    });
  }
  const editValues = editing
    ? {
        title: editing.title,
        estimated_minutes: editing.estimated_minutes,
        priority: editing.priority,
        scheduled_date: editing.scheduled_date || null,
      }
    : null;
  const editChanges = editValues && editingOriginal ? Object.fromEntries((Object.keys(editValues) as (keyof typeof editValues)[]).filter((key) => editValues[key] !== editingOriginal[key]).map((key) => [key, editValues[key]])) : null;
  const priorityOnly = !!editChanges && Object.keys(editChanges).length === 1 && "priority" in editChanges;
  async function saveEdit() {
    if (!editing || !editValues || !plan || invalidEdit) return;
    if (editingOriginal && (!editChanges || !Object.keys(editChanges).length)) return;
    const replan = priorityOnly && editingOriginal?.status === "suggested" && !editingOriginal.user_override;
    const saved = await mutate(() => (editChanges ? changeScheduleItem(plan.revision, editing.id, "edit", editChanges) : addScheduleItem(plan.revision, { ...editValues, id: editing.id })), priorityOnly ? "优先级已更新。" : "行动已保存。", replan);
    if (saved) {
      setEditing(null);
      if (!editingOriginal && !editing.scheduled_date) selectTab("pending");
    }
  }
  const week = plan ? scheduleWeek(plan.today) : null;
  const emptyForm = emptyAvailability ?? initialAvailability(plan?.today ?? new Date().toISOString().slice(0, 10));
  const emptySpan = Math.round((Date.parse(emptyForm.target_date) - Date.parse(emptyForm.start_date)) / 86400000);
  const emptyProblem = availabilityProblem(emptyForm);
  const emptyPlan = (() => {
    const start = new Date(`${emptyForm.start_date}T00:00:00Z`);
    const end = new Date(`${emptyForm.target_date}T00:00:00Z`);
    const weeks: {
      label: string;
      range: string;
      days: number;
      minutes: number;
      cells: { key: string; day: number; active: boolean; inRange: boolean }[];
    }[] = [];
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end < start) return { sessions: 0, minutes: 0, weeks };
    const cursor = new Date(start);
    cursor.setUTCDate(cursor.getUTCDate() - ((cursor.getUTCDay() === 0 ? 7 : cursor.getUTCDay()) - 1));
    let sessions = 0;
    let index = 0;
    while (cursor <= end && index < 12) {
      const weekStart = new Date(cursor);
      let days = 0;
      const cells: { key: string; day: number; active: boolean; inRange: boolean }[] = [];
      for (let offset = 0; offset < 7; offset += 1) {
        const weekday = cursor.getUTCDay() === 0 ? 7 : cursor.getUTCDay();
        const key = cursor.toISOString().slice(0, 10);
        const inRange = cursor >= start && cursor <= end;
        const active = inRange && emptyForm.preferred_weekdays.includes(weekday);
        cells.push({ key, day: weekday, active, inRange });
        if (active) days += 1;
        cursor.setUTCDate(cursor.getUTCDate() + 1);
      }
      const weekEnd = new Date(cursor);
      weekEnd.setUTCDate(weekEnd.getUTCDate() - 1);
      sessions += days;
      const from = weekStart < start ? start : weekStart;
      const to = weekEnd > end ? end : weekEnd;
      weeks.push({
        label: `第 ${index + 1} 周`,
        range: `${from.toISOString().slice(5, 10).replace("-", "/")} – ${to.toISOString().slice(5, 10).replace("-", "/")}`,
        days,
        minutes: days * emptyForm.daily_minutes,
        cells,
      });
      index += 1;
    }
    return { sessions, minutes: sessions * emptyForm.daily_minutes, weeks };
  })();
  const previewWeekDays = (() => {
    if (!preview) return [];
    const { start } = scheduleWeek(preview.today);
    const base = new Date(start + "T00:00:00Z");
    const { availability: proposed } = preview;
    return Array.from({ length: 7 }, (_, index) => {
      const date = new Date(base);
      date.setUTCDate(base.getUTCDate() + index);
      const key = date.toISOString().slice(0, 10);
      const items = preview.items.filter((item) => item.scheduled_date === key);
      const weekday = index + 1;
      const inRange = key >= proposed.start_date && key <= proposed.target_date;
      const planned = inRange && proposed.preferred_weekdays.includes(weekday) ? proposed.daily_minutes : 0;
      return {
        key,
        label: ["一", "二", "三", "四", "五", "六", "日"][index]!,
        isToday: key === preview.today,
        items,
        minutes: items.reduce((sum, item) => sum + item.estimated_minutes, 0),
        planned,
      };
    });
  })();
  const visible = (plan?.items ?? [])
    .filter(({ scheduled_date: date, status }) => {
      if (!plan || !week) return false;
      const open = status === "accepted" || status === "suggested";
      switch (tab) {
        case "all":
          return true;
        case "today":
          return date === plan.today;
        case "week":
          return !!date && date >= week.start && date <= week.end;
        case "future":
          return open && !!date && date > week.end;
        case "pending":
          return open && (!date || date < plan.today);
      }
    })
    .sort((a, b) => (a.scheduled_date ?? "9999").localeCompare(b.scheduled_date ?? "9999") || a.priority - b.priority);
  const plannedMinutes = plan ? scheduleWeekMinutes(plan) : 0;
  const pending = (plan?.items ?? []).filter((i) => (!i.scheduled_date || i.scheduled_date < plan!.today) && !["completed", "skipped"].includes(i.status)).length;
  const weekDays = (() => {
    if (!plan || !week) return [];
    const day = new Date(week.start + "T00:00:00Z");
    const today = plan.today;
    return Array.from({ length: 7 }, (_, index) => {
      const date = new Date(day);
      date.setUTCDate(day.getUTCDate() + index);
      const key = date.toISOString().slice(0, 10);
      const items = (plan.items ?? []).filter((item) => item.scheduled_date === key && item.status !== "skipped");
      const minutes = items.reduce((sum, item) => sum + item.estimated_minutes, 0);
      return {
        key,
        label: ["一", "二", "三", "四", "五", "六", "日"][index]!,
        weekday: index + 1,
        minutes,
        count: items.length,
        items,
        isToday: key === today,
      };
    });
  })();

  const queueItems = (plan?.items ?? []).filter(
    (item) => (item.status === "accepted" || item.status === "suggested") && (!item.scheduled_date || item.scheduled_date < plan!.today),
  );
  const queueMinutes = queueItems.reduce((sum, item) => sum + item.estimated_minutes, 0);
  const queueGroups = (() => {
    const order: string[] = [];
    const map = new Map<string, { title: string; selfAdded: boolean; kinds: Array<{ label: string; item: ScheduleItem }> }>();
    for (const item of queueItems) {
      const body = queueTitle(item);
      const selfAdded = item.origin !== "report";
      const key = selfAdded ? `self:${item.id}` : body;
      if (!map.has(key)) {
        order.push(key);
        map.set(key, { title: body, selfAdded, kinds: [] });
      }
      const kind = item.title.includes(" · ") ? item.title.split(" · ")[0]! : "安排";
      map.get(key)!.kinds.push({ label: kind, item });
    }
    return order.map((key) => ({ key, ...map.get(key)! }));
  })();
  const showQueueSide = tab === "today" || tab === "future";
  const dateGroups = (() => {
    const groups = new Map<string, ScheduleItem[]>();
    for (const item of visible) {
      const key = item.scheduled_date ?? "";
      groups.set(key, [...(groups.get(key) ?? []), item]);
    }
    return [...groups.entries()].sort(([a], [b]) => (a || "9999").localeCompare(b || "9999"));
  })();
  function renderScheduleItem(item: ScheduleItem, revision: number) {
    const tone =
      item.status === "completed"
        ? "bg-success-tint text-success"
        : item.status === "accepted" && !item.scheduled_date
          ? "bg-warning-tint text-warning"
          : "bg-neutral-tint text-neutral";
    return (
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-5 gap-y-2 py-2.5 max-lg:grid-cols-1" key={item.id}>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h3 className="m-0 text-14 font-semibold leading-[1.5] [overflow-wrap:anywhere]">{item.title}</h3>
            <span className={`inline-flex items-center gap-1 rounded-tag px-1.5 py-0.5 text-11 font-semibold leading-snug whitespace-nowrap ${tone}`}>
              {item.status === "accepted" && !item.scheduled_date ? "待排期" : statuses[item.status]}
            </span>
          </div>
          <p className="m-0 mt-0.5 text-12 tabular-nums text-ink-muted">
            {item.estimated_minutes} 分钟 · {item.priority === 1 ? "优先" : item.priority === 3 ? "稍后" : "常规"} · {item.origin === "report" ? "来自成果" : "自己添加"}
            {item.user_override && item.origin === "report" ? " · 已手动调整" : ""}
          </p>
          {item.instructions ? (
            <details className="mt-1 text-13 leading-[1.7] text-ink-secondary">
              <summary className="w-fit cursor-pointer">查看建议行动</summary>
              <p className="my-2 whitespace-pre-line [overflow-wrap:anywhere]">{item.instructions}</p>
              {item.source_task_id ? (
                <Link className="text-12 font-semibold text-action no-underline hover:underline" href={`/research/${item.source_task_id}/report`}>
                  查看原成果
                </Link>
              ) : null}
            </details>
          ) : null}
          {item.completion_note ? <p className="m-0 mt-1 text-12 text-ink-muted">复盘：{item.completion_note}</p> : null}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1 max-lg:justify-start">
          {item.status === "completed" || item.status === "skipped" ? (
            <Button variant="quiet" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(revision, item.id, "reopen"), "行动已重新打开。")}>
              重新打开
            </Button>
          ) : (
            <>
              {item.status === "suggested" ? (
                <Button variant="secondary" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(revision, item.id, "accept"), "已接受建议，后续排程会保留这项安排。")}>
                  接受建议
                </Button>
              ) : null}
              <Button
                variant="secondary"
                size="sm"
                disabled={busy}
                onClick={() => {
                  setFinishing(item);
                  setNote("");
                }}
              >
                完成
              </Button>
              <Button variant="quiet" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(revision, item.id, "skip"), "已跳过。", true)}>
                跳过
              </Button>
            </>
          )}
          <Button variant="quiet" size="sm" disabled={busy} onClick={() => edit(item)}>
            调整
          </Button>
          <Button variant="quiet" size="sm" className="text-danger hover:bg-danger-tint hover:text-danger" disabled={busy} onClick={() => setRemoving(item)}>
            移除
          </Button>
        </div>
      </div>
    );
  }
  const config = plan?.availability;
  const projectedDays = (() => {
    if (!config || !week || !queueItems.length) return [];
    const remaining = [...queueItems];
    const days: { key: string; label: string; isToday: boolean; items: ScheduleItem[] }[] = [];
    const start = new Date(plan!.today + "T00:00:00Z");
    for (let offset = 0; offset < 14; offset += 1) {
      if (!remaining.length || days.length >= 5) break;
      const date = new Date(start);
      date.setUTCDate(start.getUTCDate() + offset);
      const key = date.toISOString().slice(0, 10);
      const weekday = date.getUTCDay() === 0 ? 7 : date.getUTCDay();
      if (!config.preferred_weekdays.includes(weekday)) continue;
      let capacity = config.daily_minutes;
      const picked: ScheduleItem[] = [];
      // A single action longer than the daily budget still has to land on a day;
      // otherwise the queue can never be projected and the board looks empty.
      while (remaining.length && (remaining[0]!.estimated_minutes <= capacity || picked.length === 0)) {
        const next = remaining.shift()!;
        picked.push(next);
        capacity -= next.estimated_minutes;
      }
      if (picked.length) {
        days.push({
          key,
          label: ["一", "二", "三", "四", "五", "六", "日"][weekday - 1]!,
          isToday: key === plan!.today,
          items: picked,
        });
      }
    }
    return days;
  })();
  const isEmptyPlan = !!plan && (plan.items ?? []).length === 0;
  const weekAgenda = weekDays
    .map((day) => {
      const suggested = day.items.length === 0;
      const entries = day.items.length ? day.items : (projectedDays.find((entry) => entry.key === day.key)?.items ?? []);
      return { day, entries, suggested };
    })
    .filter(({ entries }) => entries.length > 0);
  const weekBoard = weekDays.map((day) => {
    const agenda = weekAgenda.find((entry) => entry.day.key === day.key);
    return { day, entries: agenda?.entries ?? [], suggested: agenda?.suggested ?? false };
  });
  const hasWeekEntries = weekBoard.some(({ entries }) => entries.length > 0);
  const projectedMinutes = projectedDays.reduce(
    (sum, day) => sum + day.items.reduce((minutes, item) => minutes + item.estimated_minutes, 0),
    0,
  );
  const invalidAvailability = availabilityProblem(availability);
  const invalidEdit = editing && (!editing.title.trim() || !Number.isInteger(editing.estimated_minutes) || editing.estimated_minutes < 15 || editing.estimated_minutes > 480 || (editing.scheduled_date !== "" && !validDay(editing.scheduled_date))) ? "请填写具体行动、15 至 480 的整数分钟，以及有效日期（可留空）。" : "";
  const updateAvailability = (value: Availability) => {
    if (mutationActive.current) return;
    setAvailability(value);
    setPreview(null);
  };
  async function requestPreview(value: Availability) {
    if (!plan || mutationActive.current || availabilityProblem(value)) return;
    if (roleId && !roleFocus) {
      setError(roleLoading ? "正在核对当前岗位与个人背景版本，请稍后再预览。" : "岗位重点暂不可用，请重新读取岗位与个人背景后再预览。");
      return;
    }
    mutationActive.current = true;
    requestVersion.current += 1;
    setBusy(true);
    setError("");
    setNotice("");
    setPreview(null);
    setRefreshRequired(false);
    try {
      setPreview(await previewSchedule(plan.revision, value, roleFocus ?? undefined));
    } catch (e) {
      setRefreshRequired(e instanceof ScheduleApiError && e.status === 409);
      setError(readableError(e, "预览失败，请检查连接后重新读取。"));
    } finally {
      mutationActive.current = false;
      setBusy(false);
    }
  }
  function openPreview(value: Availability) {
    setSchedulingMode("preview");
    updateAvailability(value);
    void requestPreview(value);
  }
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-5 max-md:gap-4">
      <PageHeader
        title="准备计划"
        subtitle={
          config && week
            ? `本周 ${week.start.slice(5).replace("-", "/")} – ${week.end.slice(5).replace("-", "/")}，把要练的事排进每天的时间里；接受预览前不会写入日程。`
            : "把要练的事排进每天的时间里，接受前不会写入日程。"
        }
        className="mb-0"
        actions={
          config ? (
            <div className="flex flex-wrap items-center gap-2">
              {queueItems.length ? (
                <Button disabled={busy || roleFocusPending} onClick={() => openPreview(config)}>
                  {roleLoading ? "正在核对岗位…" : "排进本周"}
                </Button>
              ) : null}
              <Button variant="secondary" disabled={busy} onClick={() => { setSchedulingMode("settings"); updateAvailability(config); }}>
                调整时间与安排
              </Button>
            </div>
          ) : undefined
        }
      />
      {error ? (
        <ErrorNotice
          title={refreshRequired ? "计划需要重新读取" : "计划暂未更新"}
          actions={
            <Button variant="secondary" size="sm" onClick={() => void reloadAll()} disabled={busy}>
              {reloadLabel}
            </Button>
          }
        >
          {error}
        </ErrorNotice>
      ) : null}
      {roleError ? (
        <ErrorNotice
          title={roleError === "role" ? "岗位上下文不可用" : roleError === "profile" ? "个人背景版本不可用" : "岗位上下文暂未读取"}
          actions={
            <Button variant="secondary" size="sm" onClick={() => void reloadAll()} disabled={busy || roleLoading}>
              重新读取
            </Button>
          }
        >
          {roleError === "role" ? "该岗位可能已归档、已删除或不属于当前账户。请返回目标岗位重新选择。" : roleError === "profile" ? "岗位或个人背景已更新，也可能尚未保存个人背景。重新读取后再预览准备安排。" : "岗位重点服务暂时无法连接。计划本身没有被更改。"}
        </ErrorNotice>
      ) : null}
      {notice ? (
        <div className="p-3 px-4 m-0 bg-success-tint text-success text-14 leading-[1.6]">
          <span role="status">{notice}</span>
          {feedbackSaved && config && plan?.items.some((item) => item.status === "suggested" && !item.user_override) ? (
            <>
              {" "}
              <Button variant="link" disabled={busy || roleFocusPending} onClick={() => openPreview(config)}>
                预览剩余安排
              </Button>
            </>
          ) : null}
        </div>
      ) : null}
      {!plan && !error ? <LoadingRegion label="正在读取准备计划…" /> : null}
      {plan ? (
        <>
          {plan.capacity && plan.capacity.used >= 450 ? (
            <p className="m-0 p-3 px-4 text-ink-secondary bg-surface-muted text-14 leading-[1.7]" role="status">
              准备计划已使用 {plan.capacity.used} / {plan.capacity.limit} 条记录，其中 {plan.capacity.removed} 条已移除。移除记录会保留你的决定，防止重复加入，因此仍计入上限。
            </p>
          ) : null}
          {!config && isEmptyPlan && !preview ? (
            <div className="grid min-w-0 gap-5">
              <Surface className="flex min-w-0 flex-col">
                <SurfaceHead
                  title="先定一个准备节奏"
                  note="选好起止日期与练习日，下方会即时算出总量；确认预览后才会写入日程。"
                  action={
                    <Button disabled={busy || !!emptyProblem} onClick={() => void requestPreview(emptyForm)}>
                      {busy ? "正在生成…" : "生成安排预览"}
                    </Button>
                  }
                />
                <div className="grid min-w-0 content-start gap-6 py-6">
                  <div className="grid min-w-0 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    <label className="flex min-w-0 flex-col gap-1.5">
                      <span className="text-12 text-ink-secondary">开始日期</span>
                      <input
                        aria-label="准备开始日期"
                        className="h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper px-2.5 text-13 tabular-nums text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                        type="date"
                        value={emptyForm.start_date}
                        onChange={(e) =>
                          setEmptyAvailability({
                            ...emptyForm,
                            start_date: e.target.value,
                          })
                        }
                      />
                    </label>
                    <label className="flex min-w-0 flex-col gap-1.5">
                      <span className="text-12 text-ink-secondary">目标日期</span>
                      <input
                        aria-label="目标日期"
                        className="h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper px-2.5 text-13 tabular-nums text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                        type="date"
                        value={emptyForm.target_date}
                        onChange={(e) =>
                          setEmptyAvailability({
                            ...emptyForm,
                            target_date: e.target.value,
                          })
                        }
                      />
                    </label>
                    <label className="flex min-w-0 flex-col gap-1.5">
                      <span className="text-12 text-ink-secondary">每天最多</span>
                      <span className="relative flex min-w-0 items-center">
                        <input
                          aria-label="每天最多投入分钟数"
                          className="h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper pl-2.5 pr-10 text-13 tabular-nums text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                          type="number"
                          min={15}
                          max={480}
                          value={emptyForm.daily_minutes}
                          onChange={(e) =>
                            setEmptyAvailability({
                              ...emptyForm,
                              daily_minutes: Number(e.target.value),
                            })
                          }
                        />
                        <span className="pointer-events-none absolute right-2.5 text-12 text-ink-muted">分钟</span>
                      </span>
                    </label>
                    <label className="flex min-w-0 flex-col gap-1.5">
                      <span className="text-12 text-ink-secondary">每周最多</span>
                      <span className="relative flex min-w-0 items-center">
                        <input
                          aria-label="每周最多投入分钟数"
                          className="h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper pl-2.5 pr-10 text-13 tabular-nums text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                          type="number"
                          min={15}
                          max={3360}
                          value={emptyForm.weekly_minutes}
                          onChange={(e) =>
                            setEmptyAvailability({
                              ...emptyForm,
                              weekly_minutes: Number(e.target.value),
                            })
                          }
                        />
                        <span className="pointer-events-none absolute right-2.5 text-12 text-ink-muted">分钟</span>
                      </span>
                    </label>
                  </div>
                  <div className="min-w-0 border-t border-line-quiet pt-5">
                    <div className="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                      <span id="empty-weekday-label" className="text-13 font-(--weight-control) text-ink">固定练习日</span>
                      <span className="text-12 tabular-nums text-ink-muted">每周 {emptyForm.preferred_weekdays.length} 天</span>
                    </div>
                    <WeekdayPicker
                      label="固定练习日"
                      value={emptyForm.preferred_weekdays}
                      minutesPerDay={emptyForm.daily_minutes}
                      onChange={(next) => setEmptyAvailability({ ...emptyForm, preferred_weekdays: next })}
                    />
                  </div>
                  {emptyProblem ? (
                    <p className="m-0 text-12 text-danger" role="alert">
                      {emptyProblem}
                    </p>
                  ) : null}
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-x-8 gap-y-3 border-t border-line bg-surface-soft py-4">
                  <dl className="m-0 flex flex-wrap items-baseline gap-x-8 gap-y-2">
                    {[
                      ["准备期", `${emptySpan}`, "天"],
                      ["练习次数", `${emptyPlan.sessions}`, "次"],
                      ["合计投入", `${Math.round((emptyPlan.minutes / 60) * 10) / 10}`, "小时"],
                    ].map(([label, value, unit]) => (
                      <div key={label} className="flex items-baseline gap-2">
                        <dt className="text-12 text-ink-muted">{label}</dt>
                        <dd className="m-0 flex items-baseline gap-1 text-16 leading-none font-(--weight-title) tabular-nums text-ink">
                          {value}<span className="text-11 font-normal text-ink-muted">{unit}</span>
                        </dd>
                      </div>
                    ))}
                  </dl>
                  <p className="m-0 text-12 leading-[1.6] text-ink-muted">确认预览后才会写入日程。</p>
                </div>
              </Surface>
              <Surface labelledBy="empty-weeks-heading" className="min-w-0">
                <SurfaceHead id="empty-weeks-heading" title="按周分布"
                  action={<Link className="text-12 text-ink-muted no-underline hover:text-action" href="/results">也可以从已有成果开始</Link>} />
                {emptyPlan.weeks.length ? (
                  <ol className="m-0 grid list-none grid-cols-2 gap-x-8 pb-4 pt-1 sm:grid-cols-3 lg:grid-cols-5">
                    {emptyPlan.weeks.map((week) => (
                      <li key={week.label} className="min-w-0 border-t border-line-quiet py-2.5">
                        <span className="block text-12 tabular-nums text-ink-muted">{week.range}</span>
                        <span className="mt-1 block text-13 tabular-nums text-ink-secondary">{week.days} 天 · {week.minutes} 分钟</span>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="m-0 pb-4 text-12 leading-[1.6] text-ink-muted">填好开始与目标日期后，这里会按周列出练习量。</p>
                )}
              </Surface>
            </div>
          ) : preview ? (
            <Surface>
                <div>
                  <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2 pt-4 max-md:px-5">
                    <h3 className="m-0 text-13 font-(--weight-section) text-ink">安排预览</h3>
                    <p className="m-0 text-12 tabular-nums text-ink-muted">
                      {preview.availability.start_date} 至 {preview.availability.target_date} · 每周 {preview.availability.preferred_weekdays.length} 天 · 每天 {preview.availability.daily_minutes} 分钟
                    </p>
                  </div>
                  {preview.items.length === 0 ? (
                    <p className="m-0 border-t border-line-quiet py-3 text-13 leading-[1.65] text-ink-secondary max-md:px-5">
                      这个节奏可以保存。现在还没有准备行动，保存后到「准备任务」添加，系统会按这七天分配。
                    </p>
                  ) : null}
                  <ol className="m-0 grid list-none grid-cols-7 border-t border-line-quiet p-0 max-md:grid-cols-4">
                    {previewWeekDays.map((day) => (
                      <li key={day.key} className={`min-w-0 border-r border-line-quiet px-3 pb-3 pt-2.5 last:border-r-0 ${day.isToday ? "bg-surface-soft" : ""}`}>
                        <div className="flex items-baseline gap-1.5">
                          <span className={`text-11 ${day.isToday ? "font-(--weight-section) text-ink" : "text-ink-secondary"}`}>周{day.label}</span>
                          <span className="text-11 tabular-nums text-ink-muted">{day.key.slice(5).replace("-", "/")}</span>
                        </div>
                        <p className={`m-0 mt-1.5 text-12 tabular-nums ${day.planned ? "text-ink" : "text-ink-muted"}`}>{day.planned ? `${day.planned} 分钟` : "休息"}</p>
                        <p className="m-0 mt-0.5 truncate text-11 text-ink-muted">{day.items.length ? `${day.items.length} 项 · ${day.minutes} 分钟` : ""}</p>
                      </li>
                    ))}
                  </ol>
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line-quiet py-4 max-md:px-5">
                    <p className="m-0 text-12 text-ink-muted">已接受的安排不会被覆盖。</p>
                    <div className="flex items-center gap-2">
                      <Button variant="secondary" disabled={busy} onClick={() => setPreview(null)}>
                        重新设定
                      </Button>
                      <Button
                        disabled={busy}
                        onClick={async () => {
                          if (await mutate(() => applySchedule(preview), "准备安排已写入日程。")) {
                            setPreview(null);
                            setAvailability(null);
                          }
                        }}
                      >
                        {busy ? "正在写入…" : "接受这版安排"}
                      </Button>
                    </div>
                  </div>
                </div>
            </Surface>
          ) : null}
          {config || !isEmptyPlan ? (
            <>
              {!isEmptyPlan ? (
                <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 border-b border-line pb-3">
                  <div
                    className={segmentedGroupClass}
                    role="tablist"
                    aria-label="计划时间范围"
                    onKeyDown={(event) => {
                      const count = scheduleTabs.length;
                      const current = scheduleTabs.findIndex(({ value }) => value === tab);
                      const next = event.key === "Home" ? 0 : event.key === "End" ? count - 1 : event.key === "ArrowRight" ? (current + 1) % count : event.key === "ArrowLeft" ? (current + count - 1) % count : -1;
                      if (next < 0) return;
                      event.preventDefault();
                      selectTab(scheduleTabs[next]!.value);
                      event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
                    }}
                  >
                    {scheduleTabs.map(({ value, label }) => (
                      <button
                        key={value}
                        id={`schedule-tab-${value}`}
                        role="tab"
                        aria-selected={tab === value}
                        aria-controls="schedule-actions"
                        tabIndex={tab === value ? 0 : -1}
                        className={segmentedItemClass(tab === value, "cursor-pointer")}
                        onClick={() => selectTab(value)}
                      >
                        {label}
                        {value === "pending" && pending > 0 ? (
                          <span className="text-11 tabular-nums text-ink-muted">
                            {pending}
                          </span>
                        ) : null}
                      </button>
                    ))}
                  </div>
                  <Button variant="secondary" size="sm" disabled={!plan || busy} onClick={() => edit()}>
                    <Icon name="plus" size={14} />
                    添加行动
                  </Button>
                </div>
              ) : null}
            <Surface id="schedule-actions" className="flex flex-1 flex-col border-t-0 pt-0">
              <div role="tabpanel" aria-labelledby={`schedule-tab-${tab}`} className="flex min-w-0 flex-1 flex-col">
                {isEmptyPlan ? (
                  <div className="flex flex-wrap items-start justify-between gap-x-8 gap-y-4 py-6">
                    <div className="min-w-0 max-w-[60ch]">
                      <h2 className="m-0 text-18 leading-[1.3] font-(--weight-section) tracking-[-0.016em] text-ink">还没有准备行动</h2>
                      <p className="m-0 mt-1.5 text-13 leading-[1.65] text-ink-secondary">准备行动是这段时间要练的具体事情。可以先从已有成果里挑，也可以自己写一条，例如「复盘上次面试的追问」。</p>
                      <p className="m-0 mt-1 text-12 text-ink-muted">{config ? "已设定可投入时间，添加后可以预览排期。" : "还没有设定可投入时间，添加的行动会先进入待安排。"}</p>
                    </div>
                    <div className="flex flex-none flex-wrap items-center gap-2">
                      <Button disabled={!plan || busy} onClick={() => edit()}>
                        添加第一条行动
                      </Button>
                      <Button variant="link" asChild>
                        <Link href="/results">从成果加入</Link>
                      </Button>
                    </div>
                  </div>
                ) : (
                  <>
                    {tab === "pending" ? (
                      <div className="flex min-w-0 flex-col">
                        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-line py-3.5">
                          <div className="flex items-baseline gap-2.5">
                            <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">待安排</h2>
                            <span className="text-12 tabular-nums text-ink-muted">
                              {queueItems.length ? `${queueItems.length} 项 · ${queueMinutes} 分钟` : "已清空"}
                            </span>
                          </div>
                          {config && queueItems.length ? (
                            <span className="text-12 tabular-nums text-ink-muted">
                              每天 {config.daily_minutes} 分钟 · 排完约需{" "}
                              {Math.max(Math.ceil(queueMinutes / Math.max(config.daily_minutes, 1)), 1)} 天
                            </span>
                          ) : null}
                        </div>
                        {queueItems.length ? (
                          <ul className="m-0 list-none p-0">
                            {queueGroups.map((group) => {
                              const groupMinutes = group.kinds.reduce((sum, kind) => sum + kind.item.estimated_minutes, 0);
                              const open = expandedGroup === group.key;
                              const kinds = [...new Set(group.kinds.map(({ label }) => label))];
                              return (
                                <li key={group.key} className="border-b border-line-quiet last:border-b-0">
                                  <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-6 py-3">
                                    <div className="min-w-0">
                                      <p className="m-0 text-14 leading-[1.5] text-ink [overflow-wrap:anywhere]">{group.title}</p>
                                      <p className="m-0 mt-0.5 text-12 text-ink-muted">
                                        {kinds.length > 1 ? `${kinds.join(" / ")} · ${group.kinds.length} 项` : kinds[0]}
                                      </p>
                                    </div>
                                    <div className="flex flex-none items-center gap-4">
                                      <span className="text-13 tabular-nums text-ink-secondary">{groupMinutes} 分钟</span>
                                      {group.kinds.length === 1 ? (
                                        <Button variant="quiet" size="sm" disabled={busy} onClick={() => edit(group.kinds[0]!.item)}>
                                          安排
                                        </Button>
                                      ) : (
                                        <Button
                                          variant="quiet"
                                          size="sm"
                                          disabled={busy}
                                          aria-expanded={open}
                                          aria-label={open ? `收起 ${group.title} 的练习类型` : `展开 ${group.title} 的练习类型`}
                                          onClick={() => setExpandedGroup(open ? null : group.key)}
                                        >
                                          <span className="max-sm:hidden">{open ? "收起" : "选择练习"}</span>
                                          <Icon name="chevron" size={12} className={open ? "rotate-90 transition-transform" : "transition-transform"} />
                                        </Button>
                                      )}
                                    </div>
                                  </div>
                                  {open ? (
                                    <ul className="m-0 mb-3 list-none border-t border-line-quiet p-0">
                                      {group.kinds.map(({ label, item }) => (
                                        <li key={item.id} className="border-b border-line-quiet last:border-b-0">
                                          <button
                                            type="button"
                                            disabled={busy}
                                            onClick={() => edit(item)}
                                            className="flex w-full cursor-pointer items-start justify-between gap-x-6 py-2.5 text-left hover:text-action disabled:opacity-50"
                                          >
                                            <span className="flex min-w-0 flex-col gap-0.5">
                                              <span className="flex flex-wrap items-center gap-x-2 text-11 text-ink-muted">
                                                <span className="rounded-[3px] border border-line px-1.5 py-px text-ink-secondary">{label}</span>
                                                <span className="tabular-nums">{item.estimated_minutes} 分钟</span>
                                              </span>
                                              <span className="line-clamp-2 text-13 leading-[1.5] text-ink [overflow-wrap:anywhere]">
                                                {item.instructions.split("\n").find((line) => line.trim()) ?? "点开安排时间"}
                                              </span>
                                            </span>
                                            <span className="flex-none pt-3 text-12 text-action">安排</span>
                                          </button>
                                        </li>
                                      ))}
                                    </ul>
                                  ) : null}
                                </li>
                              );
                            })}
                          </ul>
                        ) : (
                          <div className="py-6">
                            <p className="m-0 text-14 text-ink">待安排的行动都排进日程了。</p>
                            <p className="m-0 mt-1 text-13 leading-[1.6] text-ink-secondary">可以去本周安排里确认每天的练习内容。</p>
                            <Button variant="secondary" size="sm" className="mt-3" onClick={() => selectTab("week")}>
                              查看本周安排
                            </Button>
                          </div>
                        )}
                      </div>
                    ) : (
                    <div className="flex min-w-0 flex-1 flex-col">
                      {tab === "week" ? (
                        hasWeekEntries ? (
                        <div className="grid min-w-0 gap-8 py-4 xl:grid-cols-[minmax(0,1fr)_300px] xl:items-start">
                          <div className="flex min-w-0 flex-col">
                            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                              <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">本周排期</h2>
                              <span className="text-12 tabular-nums text-ink-muted">
                                已排定 <strong className="text-15 font-(--weight-title) text-ink">{plannedMinutes}</strong>
                                {config ? ` / ${config.weekly_minutes}` : ""} 分钟
                              </span>
                            </div>
                            <p className="m-0 mt-1.5 text-12 leading-[1.6] text-ink-muted">
                              {week ? `${week.start.slice(5).replace("-", "/")} – ${week.end.slice(5).replace("-", "/")}` : ""}
                              {config ? ` · 每天 ${config.daily_minutes} 分钟` : ""}
                              {weekAgenda.some((entry) => entry.suggested) ? " · 标为「建议」的条目按当前节奏推算，尚未写入日程" : ""}
                              {config && plannedMinutes > config.weekly_minutes ? " · 已超出可投入时间，预览会提示顺延" : ""}
                            </p>
                            <ol className="m-0 mt-3 list-none border-t border-line-quiet p-0">
                              {weekBoard.map(({ day, entries, suggested }) => {
                                const dayMinutes = entries.reduce((sum, item) => sum + item.estimated_minutes, 0);
                                return (
                                  <li key={day.key} className={`grid min-w-0 grid-cols-[76px_minmax(0,1fr)] items-start gap-x-5 border-b border-line-quiet px-0 py-3 ${day.isToday ? "bg-surface-soft" : ""}`}>
                                    <div className="min-w-0 pl-3">
                                      <p className={`m-0 text-13 font-(--weight-control) ${day.isToday ? "text-action-text" : "text-ink"}`}>周{day.label}</p>
                                      <p className="m-0 mt-0.5 text-11 tabular-nums text-ink-muted">{day.key.slice(5).replace("-", "/")}</p>
                                      <p className="m-0 mt-0.5 text-11 tabular-nums text-ink-muted">{dayMinutes ? `${dayMinutes} 分钟` : "未安排"}</p>
                                    </div>
                                    {entries.length ? (
                                      <ul className="m-0 flex list-none flex-col gap-1 p-0 pr-3">
                                        {entries.map((item) => (
                                          <li key={item.id}>
                                            <button
                                              type="button"
                                              disabled={busy}
                                              onClick={() => edit(item, day.key)}
                                              title={`${item.title}，${item.estimated_minutes} 分钟`}
                                              className={`flex w-full cursor-pointer items-baseline justify-between gap-4 rounded-control px-2 py-1.5 text-left transition-colors hover:bg-paper disabled:opacity-50 ${suggested ? "text-ink-secondary" : "text-ink"}`}
                                            >
                                              <span className="min-w-0 text-13 leading-[1.5]">{queueTitle(item)}</span>
                                              <span className="flex-none text-11 tabular-nums text-ink-muted">{item.estimated_minutes}′</span>
                                            </button>
                                          </li>
                                        ))}
                                      </ul>
                                    ) : (
                                      <p className="m-0 py-1.5 text-12 text-ink-muted">休息</p>
                                    )}
                                  </li>
                                );
                              })}
                            </ol>
                          </div>
                          <div className="flex min-w-0 flex-col border-t border-line pt-4 xl:border-l xl:border-t-0 xl:pl-6 xl:pt-0">
                            <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
                              <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                                <h3 className="m-0 text-14 font-(--weight-section) text-ink">待排进行动</h3>
                                <span className="text-12 tabular-nums text-ink-muted">
                                  {queueItems.length ? `${queueItems.length} 项 · ${queueMinutes} 分钟` : "已清空"}
                                </span>
                              </div>
                              {queueItems.length ? (
                                <button type="button" className="cursor-pointer text-12 font-(--weight-control) text-action hover:underline" onClick={() => selectTab("pending")}>
                                  逐项处理
                                </button>
                              ) : null}
                            </div>
                            {queueItems.length ? (
                              <ul className="m-0 mt-2 list-none p-0">
                                {queueGroups.slice(0, 7).map((group) => {
                                  const groupMinutes = group.kinds.reduce((sum, kind) => sum + kind.item.estimated_minutes, 0);
                                  const kinds = [...new Set(group.kinds.map(({ label }) => label))];
                                  return (
                                    <li key={group.key} className="border-b border-line-quiet last:border-b-0">
                                      <button type="button" disabled={busy} onClick={() => edit(group.kinds[0]!.item)} className="block w-full cursor-pointer py-2.5 text-left hover:text-action disabled:opacity-50">
                                        <span className="line-clamp-2 block text-13 leading-[1.45] text-ink">{group.title}</span>
                                        <span className="mt-0.5 flex items-baseline justify-between gap-3 text-11 text-ink-muted">
                                          <span className="truncate">{kinds.length > 1 ? `${kinds[0]} 等 ${group.kinds.length} 项` : kinds[0] ?? ""}</span>
                                          <span className="flex-none tabular-nums">{groupMinutes} 分钟</span>
                                        </span>
                                      </button>
                                    </li>
                                  );
                                })}
                              </ul>
                            ) : (
                              <p className="m-0 mt-2 text-13 leading-[1.65] text-ink-secondary">待安排的行动都排进日程了。</p>
                            )}
                            {queueGroups.length > 7 ? (
                              <p className="m-0 mt-2 text-12 text-ink-muted">另有 {queueGroups.length - 7} 组在「待安排」里。</p>
                            ) : null}
                            <Button variant="link" size="sm" className="mt-3 self-start" onClick={() => edit()}>
                              <Icon name="plus" size={13} />添加行动
                            </Button>
                          </div>
                        </div>
                        ) : (
                        <div className="flex min-w-0 flex-col pt-4 pb-2">
                          <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
                            <div className="min-w-0">
                              <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">本周还没排定</h2>
                              <p className="m-0 mt-1 text-13 leading-[1.6] text-ink-secondary">
                                {queueItems.length
                                  ? `按当前节奏推算，${queueItems.length} 项要练 ${Math.max(Math.ceil(queueMinutes / Math.max(config?.daily_minutes ?? 60, 1)), 1)} 天。下面是前 ${Math.min(projectedDays.length, 5)} 天，接受前不写入日程。`
                                  : "先去准备任务里生成内容，再回来安排时间。"}
                              </p>
                            </div>
                            {queueItems.length ? (
                              <Button variant="quiet" size="sm" disabled={busy} onClick={() => selectTab("pending")}>
                                逐项安排
                              </Button>
                            ) : (
                              <Button variant="secondary" size="sm" asChild>
                                <Link href="/research/history">去准备任务</Link>
                              </Button>
                            )}
                          </div>
                          {config ? (
                            <dl className="m-0 mt-5 grid min-w-0 grid-cols-[repeat(3,minmax(0,1fr))_auto] divide-x divide-line-quiet border-y border-line-quiet">
                              {[
                                ["待排", `${queueItems.length}`, "项", `${queueMinutes} 分钟`],
                                ["每天可投入", `${config.daily_minutes}`, "分钟", null],
                                ["每周可投入", `${config.weekly_minutes}`, "分钟", null],
                              ].map(([label, value, unit, note], index) => (
                                <div key={label} className={index === 0 ? "min-w-0 px-0 py-3" : "min-w-0 px-6 py-3"}>
                                  <dt className="text-11 tracking-[0.04em] text-ink-muted">{label}</dt>
                                  <dd className="m-0 mt-1 flex items-baseline gap-1.5">
                                    <span className="text-20 font-(--weight-section) leading-none tabular-nums text-ink">{value}</span>
                                    <span className="text-12 text-ink-secondary">{unit}</span>
                                    {note ? <span className="ml-1 text-12 tabular-nums text-ink-muted">{note}</span> : null}
                                  </dd>
                                </div>
                              ))}
                              <div className="min-w-0 py-3 pl-6">
                                <dt className="text-11 tracking-[0.04em] text-ink-muted">练习日</dt>
                                <dd className="m-0 mt-1 flex items-center gap-1">
                                  {config.preferred_weekdays.length ? (
                                    [1, 2, 3, 4, 5, 6, 7].map((day) => (
                                      <span
                                        key={day}
                                        className={
                                          config.preferred_weekdays.includes(day)
                                            ? "grid size-5 place-items-center rounded-[3px] bg-ink text-11 text-paper"
                                            : "grid size-5 place-items-center rounded-[3px] text-11 text-ink-muted"
                                        }
                                      >
                                        {"一二三四五六日"[day - 1]}
                                      </span>
                                    ))
                                  ) : (
                                    <span className="text-12 text-ink-muted">未设置</span>
                                  )}
                                </dd>
                              </div>
                            </dl>
                          ) : null}
                          {projectedDays.length ? (
                            <ol className="m-0 mt-2 list-none border-t border-line-quiet p-0">
                              {projectedDays.map((day) => {
                                const dayMinutes = day.items.reduce((sum, item) => sum + item.estimated_minutes, 0);
                                return (
                                  <li key={day.key} className="grid min-w-0 grid-cols-[104px_minmax(0,1fr)_64px] items-baseline gap-x-6 border-b border-line-quiet py-3.5">
                                    <p className="m-0 min-w-0 text-13 text-ink">
                                      <span className="font-(--weight-control)">周{day.label}</span>
                                      <span className="ml-2 text-12 tabular-nums text-ink-muted">{day.key.slice(5).replace("-", "/")}</span>
                                    </p>
                                    <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
                                      {day.items.reduce<Array<{ label: string; items: typeof day.items }>>((groups, item) => {
                                        const label = item.title.includes(" · ") ? item.title.split(" · ")[0]! : "行动";
                                        const current = groups[groups.length - 1];
                                        if (current && current.label === label) current.items.push(item);
                                        else groups.push({ label, items: [item] });
                                        return groups;
                                      }, []).map((group) => (
                                        <li key={`${group.label}-${group.items[0]!.id}`} className="grid min-w-0 grid-cols-[64px_minmax(0,1fr)] items-start gap-x-3">
                                          <span className="truncate pt-px text-right text-11 leading-[1.55] text-ink-muted">{group.label}</span>
                                          <span className="flex min-w-0 flex-col gap-1">
                                            {group.items.map((item) => (
                                              <span key={item.id} className="min-w-0 text-13 leading-[1.55] text-ink-secondary [overflow-wrap:anywhere]">{queueTitle(item)}</span>
                                            ))}
                                          </span>
                                        </li>
                                      ))}
                                    </ul>
                                    <span className="text-right text-12 tabular-nums text-ink-muted">{dayMinutes} 分钟</span>
                                  </li>
                                );
                              })}
                            </ol>
                          ) : null}
                        </div>
                        )
                      ) : visible.length ? (
                        <div className="flex min-w-0 flex-col py-4">
                          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                            <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">
                              {tab === "today" ? "今天的安排" : tab === "future" ? "本周之后" : "全部安排"}
                            </h2>
                            <p className="m-0 text-12 tabular-nums text-ink-muted">
                              {`${visible.length} 项 · ${visible.reduce((sum, item) => sum + item.estimated_minutes, 0)} 分钟`}
                            </p>
                          </div>
                          <ol className="m-0 mt-3 list-none p-0">
                            {dateGroups.map(([date, items]) => (
                              <li key={date || "unscheduled"} className="border-t border-line-quiet py-2.5">
                                <span className="block text-11 tabular-nums text-ink-muted">{date ? date.slice(5).replace("-", " / ") : "未排期"}</span>
                                <div className="mt-1 min-w-0 divide-y divide-line-quiet">{items.map((item) => renderScheduleItem(item, plan.revision))}</div>
                              </li>
                            ))}
                          </ol>
                        </div>
                      ) : (
                        <div className="py-4">
                          <p className="m-0 mt-3 border-t border-line-quiet pt-3 text-13 leading-[1.7] text-ink-secondary">
                            {tab === "today" ? "今天没有安排。可以从待安排里挑一项排进来。" : tab === "future" ? "本周之后还没有安排。" : "这里没有行动。"}
                          </p>
                        </div>
                      )}
                      {tab !== "week" && showQueueSide ? (
                        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-t border-line py-3">
                          <p className="m-0 text-13 text-ink-secondary">
                            {queueItems.length ? `另有 ${queueItems.length} 项待安排，共 ${queueMinutes} 分钟` : "所有行动都已排进日程"}
                          </p>
                          {queueItems.length ? (
                            <button type="button" className="cursor-pointer text-13 text-action hover:underline" onClick={() => selectTab("pending")}>
                              去待安排
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                    )}
                  </>
                )}
              </div>
            </Surface>
            </>
          ) : null}
          {local.length ? (
            <Panel title="此浏览器的旧清单" caption="原内容会保留。逐项导入后在工作区保存，已完成记录需你再次确认。">
              <ul className="list-none p-0 m-0">
                {local.map((item) => (
                  <li key={item.id} className="flex justify-between items-center gap-4 py-3 border-b border-line-quiet">
                    <span className="[overflow-wrap:anywhere] min-w-0">
                      {item.text}
                      {item.done ? " · 本机标记已完成" : ""}
                    </span>
                    <Button
                      variant="link"
                      className="shrink-0"
                      disabled={busy || plan.items.some((i) => i.id === item.id)}
                      onClick={() =>
                        void mutate(
                          () =>
                            addScheduleItem(plan.revision, {
                              id: item.id,
                              title: item.text,
                              estimated_minutes: 30,
                              priority: 2,
                              scheduled_date: null,
                            }),
                          "已导入行动，原浏览器记录已保留。",
                        )
                      }
                    >
                      {plan.items.some((i) => i.id === item.id) ? "已导入" : "导入到计划"}
                    </Button>
                  </li>
                ))}
              </ul>
            </Panel>
          ) : null}
        </>
      ) : null}
      <SideDrawer
        open={!!availability}
        title={schedulingMode === "preview" ? "排进本周" : "调整时间与安排"}
        caption={schedulingMode === "preview" ? "按下方时间预算生成安排预览；确认保存前不会写入日程。" : "设置你的学习与练习时间，独立于单次 Agent 执行预算。"}
        onClose={() => {
          if (!busy) {
            setAvailability(null);
            setPreview(null);
          }
        }}
        footer={
          <>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => {
                setAvailability(null);
                setPreview(null);
              }}
            >
              取消
            </Button>
            {preview ? (
              <Button
                disabled={busy}
                onClick={async () => {
                  if (await mutate(() => applySchedule(preview), "准备安排已更新。")) setAvailability(null);
                }}
              >
                确认保存安排
              </Button>
            ) : (
              <Button
                disabled={busy || roleFocusPending || !!invalidAvailability}
                onClick={() => {
                  if (availability) void requestPreview(availability);
                }}
              >
                {busy ? "正在预览…" : roleFocusPending ? "正在核对岗位上下文…" : "预览安排"}
              </Button>
            )}
          </>
        }
      >
        {availability ? (
          <div className="grid gap-5">
            {(
              [
                ["start_date", "准备开始日期"],
                ["target_date", "目标日期"],
              ] as const
            ).map(([key, label]) => (
              <label className="flex flex-col gap-1 min-w-0" key={key}>
                <span>{label}</span>
                <input
                  className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                  type="date"
                  value={availability[key]}
                  onChange={(e) =>
                    updateAvailability({
                      ...availability,
                      [key]: e.target.value,
                    })
                  }
                />
              </label>
            ))}
            {(
              [
                ["daily_minutes", "每天最多投入（分钟）", 480],
                ["weekly_minutes", "每周最多投入（分钟）", 3360],
              ] as const
            ).map(([key, label, max]) => (
              <label className="flex flex-col gap-1 min-w-0" key={key}>
                <span>{label}</span>
                <input
                  className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                  type="number"
                  min={15}
                  max={max}
                  value={availability[key]}
                  onChange={(e) =>
                    updateAvailability({
                      ...availability,
                      [key]: Number(e.target.value),
                    })
                  }
                />
              </label>
            ))}
            <fieldset className="border-0 m-0 p-0 min-w-0">
              <legend className="mb-1.5 p-0 text-12 text-ink-secondary">通常方便的日子</legend>
              <WeekdayPicker
                label="通常方便的日子"
                value={availability.preferred_weekdays}
                minutesPerDay={availability.daily_minutes}
                onChange={(next) => updateAvailability({ ...availability, preferred_weekdays: next })}
              />
            </fieldset>
            <label className="flex flex-col gap-1 min-w-0">
              <span>计划时区</span>
              <select
                className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                value={availability.timezone}
                onChange={(e) =>
                  updateAvailability({
                    ...availability,
                    timezone: e.target.value as Availability["timezone"],
                  })
                }
              >
                {TIMEZONES.map((z) => (
                  <option key={z.value} value={z.value}>
                    {z.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : null}
        {preview ? (
          <section className="pt-6 mt-6 border-t border-line text-14 leading-[1.7]">
            <h3 className="mt-0">安排预览</h3>
            {preview.role_focus && currentRoleContext ? (
              <p className="text-12 text-ink-muted">
                依据岗位“{currentRoleContext.role.title}”第 {preview.role_focus.role_revision} 版和个人背景第 {preview.role_focus.profile_revision} 版；岗位重点只调整同一优先级内的未接受建议。
              </p>
            ) : null}
            {preview.role_focus ? (
              <p className="text-12 text-ink-muted" role="status">
                {preview.focused_item_ids?.length ? `找到 ${preview.focused_item_ids.length} 项与当前岗位准备重点匹配的待调整行动。` : "已核对当前岗位和个人背景，但计划中没有匹配到待调整行动。"}
              </p>
            ) : null}
            <p>
              {preview.changes.length} 项建议调整 · {preview.unscheduled.length} 项尚未排入 · 已接受与手动调整的行动保留
            </p>
            <ul className="list-none p-0">
              {preview.changes.map((change) => (
                <li key={change.item_id} className="grid gap-2 py-3 border-b border-line-quiet">
                  <div className="flex min-w-0 items-baseline justify-between gap-x-4">
                    <strong className="min-w-0 font-medium [overflow-wrap:anywhere]">{preview.items.find((i) => i.id === change.item_id)?.title}</strong>
                    <span className="flex-none text-12 tabular-nums text-ink-secondary">
                      {change.previous_date ?? "未安排"} → {change.proposed_date ?? "暂不安排"}
                    </span>
                  </div>
                  {preview.items.find((i) => i.id === change.item_id)?.instructions.trim() ? (
                    <p className="m-0 line-clamp-2 text-12 leading-[1.55] text-ink-muted [overflow-wrap:anywhere]">
                      {preview.items.find((i) => i.id === change.item_id)!.instructions.split("\n").find((line) => line.trim())}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
            {preview.unscheduled.length ? (
              <details className="mt-4 text-12 text-ink-muted [&_summary]:cursor-pointer">
                <summary>查看 {preview.unscheduled.length} 项尚未排入的行动</summary>
                <ul className="m-0 mt-2 list-none p-0">
                  {preview.unscheduled.map((item) => (
                    <li key={item.item_id} className="border-b border-line-quiet py-2 last:border-b-0">
                      <p className="m-0 text-13 text-ink [overflow-wrap:anywhere]">{preview.items.find((i) => i.id === item.item_id)?.title}</p>
                      <p className="m-0 text-11 text-ink-muted">{reasons[item.reason]}</p>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
            {preview.conflicts.map((conflict, index) => (
              <p key={index}>
                {conflict.day}：{reasons[conflict.reason]}
              </p>
            ))}
          </section>
        ) : null}
        {invalidAvailability ? <p role="alert">{invalidAvailability}</p> : null}
        {error ? (
          <div>
            <p role="alert">{error}</p>
            <Button variant="link" disabled={busy} onClick={() => void reloadAll()}>
              {reloadLabel}
            </Button>
          </div>
        ) : null}
      </SideDrawer>
      <SideDrawer
        open={!!editing}
        title={editingOriginal ? "调整行动" : "添加准备行动"}
        onClose={() => {
          if (!busy) setEditing(null);
        }}
        footer={
          <Button disabled={busy || !!invalidEdit || !editing || (!!editChanges && Object.keys(editChanges).length === 0)} onClick={() => void saveEdit()}>
            保存行动
          </Button>
        }
      >
        {editing ? (
          <div className="grid gap-5">
            {editingOriginal?.instructions.trim() ? (
              <div className="border-l-2 border-line-strong pl-3">
                <p className="m-0 text-11 tracking-[0.04em] text-ink-muted">练习说明</p>
                <p className="m-0 mt-1 whitespace-pre-line text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{editingOriginal.instructions}</p>
              </div>
            ) : null}
            <label className="flex flex-col gap-1 min-w-0">
              <span id="schedule-action-label">具体行动</span>
              <textarea aria-labelledby="schedule-action-label" className="w-full min-w-0 min-h-[110px] rounded-control border border-line-strong bg-paper px-2 py-2 text-13 leading-normal text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" maxLength={240} value={editing.title} onChange={(e) => setEditing({ ...editing, title: e.target.value })} />
            </label>
            <label className="flex flex-col gap-1 min-w-0">
              <span>预计投入（分钟）</span>
              <input
                className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                type="number"
                min={15}
                max={480}
                value={editing.estimated_minutes}
                onChange={(e) =>
                  setEditing({
                    ...editing,
                    estimated_minutes: Number(e.target.value),
                  })
                }
              />
            </label>
            <label className="flex flex-col gap-1 min-w-0">
              <span>日期（可留空）</span>
              <input className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" type="date" value={editing.scheduled_date} onChange={(e) => setEditing({ ...editing, scheduled_date: e.target.value })} />
            </label>
            <label className="flex flex-col gap-1 min-w-0">
              <span id="schedule-priority-label">优先级</span>
              <select aria-labelledby="schedule-priority-label" className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" value={editing.priority} onChange={(e) => setEditing({ ...editing, priority: Number(e.target.value) })}>
                <option value={1}>优先</option>
                <option value={2}>常规</option>
                <option value={3}>稍后</option>
              </select>
            </label>
            <p className="text-12 text-ink-muted">手动修改的安排会保留，自动排程不会覆盖。</p>
          </div>
        ) : null}
        {invalidEdit ? <p role="alert">{invalidEdit}</p> : null}
        {error ? (
          <div>
            <p role="alert">{error}</p>
            <Button variant="link" disabled={busy} onClick={() => void reloadAll()}>
              {reloadLabel}
            </Button>
          </div>
        ) : null}
      </SideDrawer>
      <ConfirmDialog
        open={!!finishing}
        title="记录这次练习完成"
        confirmLabel="确认完成"
        busy={busy}
        onClose={() => setFinishing(null)}
        onConfirm={async () => {
          if (
            finishing &&
            plan &&
            (await mutate(
              () =>
                changeScheduleItem(plan.revision, finishing.id, "complete", {
                  completion_note: note,
                }),
              "练习完成已记录。",
              true,
            ))
          )
            setFinishing(null);
        }}
      >
        <p>{finishing?.title}</p>
        <label className="flex flex-col gap-1 min-w-0">
          <span id="schedule-reflection-label">练习收获或复盘（选填）</span>
          <textarea aria-labelledby="schedule-reflection-label" className="w-full min-w-0 min-h-28 rounded-control border border-line-strong bg-paper px-2 py-2 text-13 leading-normal text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        {error ? (
          <div>
            <p role="alert">{error}</p>
            <Button variant="link" disabled={busy} onClick={() => void reloadAll()}>
              {reloadLabel}
            </Button>
          </div>
        ) : null}
      </ConfirmDialog>
      <ConfirmDialog
        open={!!removing}
        title="移除这项行动？"
        confirmLabel="移除行动"
        danger
        busy={busy}
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          if (removing && plan && (await mutate(() => changeScheduleItem(plan.revision, removing.id, "remove"), "行动已移除，再次导入同一成果不会重新添加。"))) setRemoving(null);
        }}
      >
        <p>{removing?.title}</p>
        {error ? (
          <div>
            <p role="alert">{error}</p>
            <Button variant="link" disabled={busy} onClick={() => void reloadAll()}>
              {reloadLabel}
            </Button>
          </div>
        ) : null}
      </ConfirmDialog>
    </div>
  );
}
