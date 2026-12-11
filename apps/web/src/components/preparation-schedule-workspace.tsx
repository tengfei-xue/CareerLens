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
import { addScheduleItem, applySchedule, changeScheduleItem, fetchSchedule, previewSchedule, scheduleWeek, ScheduleApiError, validDay, type Availability, type RoleFocus, type Schedule, type ScheduleItem, type SchedulePreview } from "../lib/preparation-schedule-api";
import { fetchRolePreparationContext, roleContextMatches, RoleApiError, type RolePreparationContext } from "../lib/roles-api";
import { editableTitle, fallbackTitle, practiceLine } from "../lib/practice-label";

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
] as const;
type ScheduleTab = (typeof scheduleTabs)[number]["value"];
const viewAnchors: Record<string, string> = { pending: "schedule-backlog", future: "schedule-later", all: "schedule-backlog" };
const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const statuses = {
  suggested: "系统建议",
  accepted: "已安排",
  completed: "已完成",
  skipped: "已跳过",
};

const queueTitle = fallbackTitle;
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
  const requestedDate = searchParams.get("date");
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
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<ScheduleTab>("week");
  const [weekOffset, setWeekOffset] = useState(0);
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
  const [backlogExpanded, setBacklogExpanded] = useState(false);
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
    const matched = scheduleTabs.find(({ value }) => value === requestedView)?.value;
    setTab(matched ?? "week");
    if (!matched && requestedView && viewAnchors[requestedView]) {
      const timer = window.setTimeout(() => document.getElementById(viewAnchors[requestedView]!)?.scrollIntoView({ block: "start" }), 300);
      return () => window.clearTimeout(timer);
    }
  }, [requestedView]);
  useEffect(() => {
    if (requestedView === "week" && requestedDate && validDay(requestedDate) && plan) {
      const weekStart = scheduleWeek(plan.today).start;
      const offset = Math.round((Date.parse(requestedDate + "T00:00:00Z") - Date.parse(weekStart + "T00:00:00Z")) / (7 * 86400000));
      setWeekOffset(Math.min(Math.max(offset, -8), 8));
      const timer = window.setTimeout(() => document.getElementById("schedule-day-" + requestedDate)?.scrollIntoView({ block: "center" }), 300);
      return () => window.clearTimeout(timer);
    }
  }, [requestedView, requestedDate, plan?.today]);
  function selectTab(value: ScheduleTab) {
    setTab(value);
    const url = new URL(window.location.href);
    url.searchParams.set("view", value);
    window.history.pushState(null, "", url.pathname + url.search + url.hash);
  }
  function shiftWeek(delta: number) {
    setWeekOffset((offset) => Math.min(Math.max(offset + delta, -8), 8));
    selectTab("week");
  }
  function scrollToSection(id: string) {
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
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
  async function mutate(operation: () => Promise<Schedule>, message: string) {
    if (mutationActive.current) return false;
    mutationActive.current = true;
    requestVersion.current += 1;
    setBusy(true);
    setError("");
    setNotice("");
    setRefreshRequired(false);
    try {
      const next = await operation();
      setPlan(next);
      setPreview(null);
      setNotice(message);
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
      title: item ? editableTitle(item) : "",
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
  async function saveEdit() {
    if (!editing || !editValues || !plan || invalidEdit) return;
    if (editingOriginal && (!editChanges || !Object.keys(editChanges).length)) return;
    const priorityOnly = !!editChanges && Object.keys(editChanges).length === 1 && "priority" in editChanges;
    const saved = await mutate(() => (editChanges ? changeScheduleItem(plan.revision, editing.id, "edit", editChanges) : addScheduleItem(plan.revision, { ...editValues, id: editing.id })), priorityOnly ? "优先级已更新。" : "行动已保存。");
    if (saved) {
      setEditing(null);
      if (!editingOriginal && !editing.scheduled_date) scrollToSection("schedule-backlog");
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
  const todayItems = (plan?.items ?? [])
    .filter((item) => item.scheduled_date === plan?.today)
    .sort((a, b) => a.priority - b.priority);
  const laterItems = (plan?.items ?? [])
    .filter((item) => (item.status === "accepted" || item.status === "suggested") && !!item.scheduled_date && !!week && item.scheduled_date > week.end)
    .sort((a, b) => (a.scheduled_date ?? "").localeCompare(b.scheduled_date ?? "") || a.priority - b.priority);
  const laterGroups = (() => {
    const groups = new Map<string, ScheduleItem[]>();
    for (const item of laterItems) {
      const key = item.scheduled_date!;
      groups.set(key, [...(groups.get(key) ?? []), item]);
    }
    return [...groups.entries()];
  })();
  const viewStart = (() => {
    if (!week) return null;
    const start = new Date(week.start + "T00:00:00Z");
    start.setUTCDate(start.getUTCDate() + weekOffset * 7);
    return start.toISOString().slice(0, 10);
  })();
  const viewEnd = (() => {
    if (!viewStart) return null;
    const end = new Date(viewStart + "T00:00:00Z");
    end.setUTCDate(end.getUTCDate() + 6);
    return end.toISOString().slice(0, 10);
  })();
  const viewLabel = weekOffset === 0 ? "本周" : weekOffset === 1 ? "下周" : `${weekOffset} 周后`;
  const viewLabelPast = weekOffset === -1 ? "上周" : `${-weekOffset} 周前`;
  const viewItems = (plan?.items ?? []).filter((item) => !!item.scheduled_date && !!viewStart && !!viewEnd && item.scheduled_date >= viewStart && item.scheduled_date <= viewEnd);
  const plannedMinutes = viewItems.reduce((sum, item) => sum + item.estimated_minutes, 0);
  const weekDays = (() => {
    if (!plan || !viewStart) return [];
    const day = new Date(viewStart + "T00:00:00Z");
    const today = plan.today;
    return Array.from({ length: 7 }, (_, index) => {
      const date = new Date(day);
      date.setUTCDate(day.getUTCDate() + index);
      const key = date.toISOString().slice(0, 10);
      const items = viewItems.filter((item) => item.scheduled_date === key);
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
  function renderScheduleItem(item: ScheduleItem, revision: number) {
    const tone =
      item.status === "completed"
        ? "bg-success-tint text-success"
        : item.status === "accepted" && !item.scheduled_date
          ? "bg-warning-tint text-warning"
          : "bg-neutral-tint text-neutral";
    const editedAction = item.user_override && item.origin === "report" && fallbackTitle(item.title).trim() !== practiceLine(item).trim() ? fallbackTitle(item.title) : null;
    return (
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-5 gap-y-2 py-2.5 max-lg:grid-cols-1" key={item.id}>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h3 className="m-0 text-14 font-semibold leading-[1.5] [overflow-wrap:anywhere]">{practiceLine(item)}</h3>
            <span className={`inline-flex items-center gap-1 rounded-tag px-1.5 py-0.5 text-11 font-semibold leading-snug whitespace-nowrap ${tone}`}>
              {item.status === "accepted" && !item.scheduled_date ? "待排期" : statuses[item.status]}
            </span>
          </div>
          <p className="m-0 mt-0.5 text-12 tabular-nums text-ink-muted">
            {item.estimated_minutes} 分钟 · {item.priority === 1 ? "优先" : item.priority === 3 ? "稍后" : "常规"} · {item.origin === "report" ? "来自报告" : "自己添加"}
            {item.user_override && item.origin === "report" ? " · 已手动调整" : ""}
          </p>
          {item.instructions ? (
            <details className="mt-1 text-13 leading-[1.7] text-ink-secondary">
              <summary className="w-fit cursor-pointer">查看建议行动</summary>
              {editedAction ? <p className="my-2 rounded-control bg-action-tint px-3 py-2 text-13 leading-[1.6] text-ink [overflow-wrap:anywhere]"><span className="mr-2 text-11 font-(--weight-control) text-action-text">你调整后的行动</span>{editedAction}</p> : null}
              <p className="my-2 whitespace-pre-line [overflow-wrap:anywhere]">{item.instructions}</p>
              {item.source_task_id ? (
                <Link className="text-12 font-semibold text-action no-underline hover:underline" href={`/research/${item.source_task_id}/report`}>
                  查看原报告
                </Link>
              ) : null}
            </details>
          ) : null}
          {item.completion_note ? <p className="m-0 mt-1 text-12 text-ink-muted">复盘：{item.completion_note}</p> : null}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1 max-lg:justify-start">
          {item.status === "completed" || item.status === "skipped" ? (
            <>
              {item.status === "completed" ? (
                <Button variant="quiet" size="sm" disabled={busy} onClick={() => { setFinishing(item); setNote(item.completion_note); }}>
                  修改复盘
                </Button>
              ) : null}
              <Button variant="quiet" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(revision, item.id, "reopen"), "行动已重新打开。")}>
                重新打开
              </Button>
            </>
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
              <Button variant="quiet" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(revision, item.id, "skip"), "已跳过。")}>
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
  // 未来几周的排期只需要浏览和少量调整，把次要操作收进“更多”，
  // 避免每条练习平铺一排按钮把页面撑成按钮墙。
  function renderCompactItem(item: ScheduleItem, revision: number) {
    const tone =
      item.status === "completed"
        ? "bg-success-tint text-success"
        : item.status === "accepted" && !item.scheduled_date
          ? "bg-warning-tint text-warning"
          : "bg-neutral-tint text-neutral";
    const active = item.status !== "completed" && item.status !== "skipped";
    const editedAction = item.user_override && item.origin === "report" && fallbackTitle(item.title).trim() !== practiceLine(item).trim() ? fallbackTitle(item.title) : null;
    return (
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-2 py-2.5 max-lg:grid-cols-1" key={item.id}>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h3 className="m-0 text-13 font-(--weight-control) leading-[1.5] text-ink [overflow-wrap:anywhere]">{practiceLine(item)}</h3>
            <span className={`inline-flex items-center gap-1 rounded-tag px-1.5 py-0.5 text-11 font-semibold leading-snug whitespace-nowrap ${tone}`}>
              {item.status === "accepted" && !item.scheduled_date ? "待排期" : statuses[item.status]}
            </span>
          </div>
          <p className="m-0 mt-0.5 text-11 tabular-nums text-ink-muted">{item.estimated_minutes} 分钟 · {item.origin === "report" ? "来自报告" : "自己添加"}</p>
          {item.instructions ? (
            <details className="mt-1 text-12 leading-[1.7] text-ink-secondary">
              <summary className="w-fit cursor-pointer text-12 text-ink-muted hover:text-ink">查看建议行动</summary>
              {editedAction ? <p className="my-2 rounded-control bg-action-tint px-3 py-2 text-12 leading-[1.6] text-ink [overflow-wrap:anywhere]"><span className="mr-2 text-11 font-(--weight-control) text-action-text">你调整后的行动</span>{editedAction}</p> : null}
              <p className="my-2 whitespace-pre-line [overflow-wrap:anywhere]">{item.instructions}</p>
              {item.source_task_id ? <Link className="text-12 font-semibold text-action no-underline hover:underline" href={`/research/${item.source_task_id}/report`}>查看原报告</Link> : null}
            </details>
          ) : null}
        </div>
        <div className="flex flex-none items-center justify-end gap-1 max-lg:justify-start">
          {active
            ? <Button variant="secondary" size="sm" disabled={busy} onClick={() => { setFinishing(item); setNote(""); }}>完成</Button>
            : <Button variant="quiet" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(revision, item.id, "reopen"), "行动已重新打开。")}>重新打开</Button>}
          <details className="group relative">
            <summary className="flex min-h-8 cursor-pointer list-none items-center rounded-control px-2 text-12 font-(--weight-control) text-ink-secondary hover:bg-surface-muted hover:text-ink [&::-webkit-details-marker]:hidden">更多</summary>
            <div className="absolute right-0 z-10 mt-1 flex min-w-40 flex-col rounded-control border border-line bg-paper p-1 shadow-(--shadow-float)">
              {item.status === "suggested" && active ? (
                <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); void mutate(() => changeScheduleItem(revision, item.id, "accept"), "已接受建议，后续排程会保留这项安排。"); }}>接受建议</button>
              ) : null}
              {active ? (
                <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); void mutate(() => changeScheduleItem(revision, item.id, "skip"), "已跳过。"); }}>跳过这项</button>
              ) : null}
              <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); edit(item); }}>调整时间</button>
              {item.status === "completed" ? (
                <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); setFinishing(item); setNote(item.completion_note); }}>修改复盘</button>
              ) : null}
              <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-danger hover:bg-danger-tint disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); setRemoving(item); }}>移除</button>
            </div>
          </details>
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
      if (weekOffset !== 0) return { day, entries: day.items, suggested: false };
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
      setError(roleLoading ? "正在核对当前岗位与简历经历版本，请稍后再预览。" : "岗位重点暂不可用，请重新读取岗位与简历经历后再预览。");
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
        title="每日练习"
        className="mb-0"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {config && queueItems.length ? (
              <Button variant="quiet" disabled={busy || roleFocusPending} onClick={() => openPreview(config)}>
                {roleLoading ? "正在核对岗位…" : "自动排进本周"}
              </Button>
            ) : null}
            {config ? (
              <Button variant="quiet" size="sm" disabled={busy} onClick={() => { setSchedulingMode("settings"); updateAvailability(config); }}>
                可投入时间
              </Button>
            ) : null}
          </div>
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
          {roleError === "role" ? "该岗位可能已归档、已删除或不属于当前账户。请返回目标岗位重新选择。" : roleError === "profile" ? "岗位或个人背景已更新，也可能尚未保存个人背景。重新读取后再预览安排。" : "岗位重点服务暂时无法连接。计划本身没有被更改。"}
        </ErrorNotice>
      ) : null}
      {notice ? (
        <div className="p-3 px-4 m-0 bg-success-tint text-success text-14 leading-[1.6]">
          <span role="status">{notice}</span>
          {config && plan?.items.some((item) => item.status === "suggested" && !item.user_override) ? (
            <>
              {" "}
              <Button variant="link" disabled={busy || roleFocusPending} onClick={() => openPreview(config)}>
                预览剩余安排
              </Button>
            </>
          ) : null}
        </div>
      ) : null}
      {!plan && !error ? <LoadingRegion label="正在读取每日练习…" /> : null}
      {plan ? (
        <>
          {plan.capacity && plan.capacity.used >= 450 ? (
            <p className="m-0 rounded-card bg-surface-muted px-4 py-3 text-14 leading-[1.7] text-ink-secondary" role="status">
              每日练习已使用 {plan.capacity.used} / {plan.capacity.limit} 条记录，其中 {plan.capacity.removed} 条已移除。移除记录会保留你的决定，防止重复加入，因此仍计入上限。
            </p>
          ) : null}
          {!config && isEmptyPlan && !preview ? (
            <div className="grid min-w-0 gap-5">
              <Surface className="flex min-w-0 flex-col">
                <SurfaceHead
                  title="先定一个准备节奏"
                  note="选好起止日期与练习日，下方会即时算出总量；确认预览后才会写入日程。"
                  action={
                    <Button variant="secondary" disabled={busy || !!emptyProblem} onClick={() => void requestPreview(emptyForm)}>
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
                <div className="flex flex-wrap items-baseline justify-between gap-x-8 gap-y-3 rounded-control bg-surface-row px-4 py-4">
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
        action={<Link className="text-12 text-ink-muted no-underline hover:text-action" href="/results">也可以从已有报告开始</Link>} />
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
                      这个节奏可以保存。现在还没有练习条目，点「添加练习」加入后，系统会按这七天分配。
                    </p>
                  ) : null}
                  <ol className="m-0 grid list-none grid-cols-7 gap-1 p-0 max-md:grid-cols-4">
                    {previewWeekDays.map((day) => (
                      <li key={day.key} className={`min-w-0 rounded-[8px] px-3 pb-3 pt-2.5 ${day.isToday ? "bg-action-tint" : day.planned ? "bg-surface-soft" : ""}`}>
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
                          if (await mutate(() => applySchedule(preview), "练习已写入日程。")) {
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
                <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3">
                  <div className="flex min-w-0 flex-wrap items-center gap-x-5 gap-y-2">
                    <div
                      className={segmentedGroupClass}
                      role="tablist"
                      aria-label="日程范围"
                      onKeyDown={(event) => {
                        const current = scheduleTabs.findIndex(({ value }) => value === tab);
                        const next = event.key === "Home" ? 0 : event.key === "End" ? scheduleTabs.length - 1 : event.key === "ArrowRight" ? (current + 1) % scheduleTabs.length : event.key === "ArrowLeft" ? (current + scheduleTabs.length - 1) % scheduleTabs.length : -1;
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
                          onClick={() => { if (value === "week") setWeekOffset(0); selectTab(value); }}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                    {tab === "week" ? (
                      <div className="flex items-center gap-0.5">
                        <button type="button" aria-label="上一周" disabled={weekOffset <= -8} onClick={() => shiftWeek(-1)} className="grid size-7 cursor-pointer place-items-center rounded-control text-ink-secondary hover:bg-surface-muted disabled:cursor-default disabled:opacity-35">
                          <Icon name="arrowLeft" size={14} />
                        </button>
                        <span className="min-w-12 text-center text-13 font-(--weight-control) text-ink">{weekOffset < 0 ? viewLabelPast : viewLabel}</span>
                        <button type="button" aria-label="下一周" disabled={weekOffset >= 8} onClick={() => shiftWeek(1)} className="grid size-7 cursor-pointer place-items-center rounded-control text-ink-secondary hover:bg-surface-muted disabled:cursor-default disabled:opacity-35">
                          <Icon name="chevron" size={14} />
                        </button>
                        {weekOffset !== 0 ? (
                          <button type="button" onClick={() => { setWeekOffset(0); selectTab("week"); }} className="ml-1 cursor-pointer text-12 font-(--weight-control) text-action hover:underline">
                            回到本周
                          </button>
                        ) : null}
                      </div>
                    ) : null}
                    {queueItems.length ? (
                      <button type="button" onClick={() => scrollToSection("schedule-backlog")} className="cursor-pointer text-13 text-action hover:underline">
                        待安排 {queueItems.length} 项 ↓
                      </button>
                    ) : null}
                  </div>
                  {!isEmptyPlan ? (
                    <Button variant="secondary" size="sm" disabled={!plan || busy} onClick={() => edit()}>
                      <Icon name="plus" size={14} />
                      添加练习
                    </Button>
                  ) : null}
                </div>
              ) : null}
            <Surface id="schedule-actions" className="flex flex-1 flex-col">
              <div role="tabpanel" aria-labelledby={`schedule-tab-${tab}`} className="flex min-w-0 flex-1 flex-col">
                {isEmptyPlan ? (
                  <div className="flex flex-wrap items-start justify-between gap-x-8 gap-y-4 py-6">
                    <div className="min-w-0 max-w-[60ch]">
                      <h2 className="m-0 text-18 leading-[1.3] font-(--weight-section) tracking-[-0.016em] text-ink">还没有练习条目</h2>
          <p className="m-0 mt-1.5 text-13 leading-[1.65] text-ink-secondary">可以先从已有报告里挑，也可以自己写一条，例如「复盘上次面试的追问」。</p>
                      <p className="m-0 mt-1 text-12 text-ink-muted">{config ? "已设定可投入时间，添加后可以预览排期。" : "还没有设定可投入时间，添加的练习会先进入待安排。"}</p>
                    </div>
                    <div className="flex flex-none flex-wrap items-center gap-2">
                      <Button disabled={!plan || busy} onClick={() => edit()}>
                        添加第一条练习
                      </Button>
                      <Button variant="link" asChild>
              <Link href="/results">从报告加入</Link>
                      </Button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="flex min-w-0 flex-1 flex-col">
                      {tab === "week" ? (
                        hasWeekEntries ? (
                        <div className="flex min-w-0 flex-col">
                          <div className="flex min-w-0 flex-col">
                            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                              <h2 className="m-0 text-16 font-(--weight-section) leading-[1.35] text-ink">{weekOffset < 0 ? viewLabelPast : viewLabel}排期{viewStart && viewEnd ? <span className="ml-2 text-12 font-normal tabular-nums text-ink-muted">{viewStart.slice(5).replace("-", "/")} – {viewEnd.slice(5).replace("-", "/")}</span> : null}</h2>
                              <span className="text-12 tabular-nums text-ink-muted">
                                已排定 <strong className="text-15 font-(--weight-title) text-ink">{plannedMinutes}</strong>
                                {config && weekOffset === 0 ? ` / ${config.weekly_minutes}` : ""} 分钟
                              </span>
                            </div>
                            <ol className="m-0 mt-3 list-none overflow-hidden rounded-[10px] bg-surface-row p-0">
                              {weekBoard.map(({ day, entries, suggested }) => {
                                const dayMinutes = entries.reduce((sum, item) => sum + item.estimated_minutes, 0);
                                return (
                                  <li key={day.key} id={"schedule-day-" + day.key} className={`grid min-w-0 grid-cols-[132px_minmax(0,1fr)] items-baseline gap-x-4 px-3 py-3 [&+&]:border-t [&+&]:border-line-quiet ${day.isToday ? "bg-action-tint" : ""}`}>
                                    <div className="flex min-w-0 items-baseline gap-2 whitespace-nowrap pt-0.5">
                                      <span className={`text-13 font-(--weight-control) ${day.isToday ? "text-action-text" : "text-ink"}`}>周{day.label}</span>
                                      <span className="text-11 tabular-nums text-ink-muted">{day.key.slice(5).replace("-", "/")}</span>
                                      <span className="text-11 tabular-nums text-ink-muted">{dayMinutes ? `${dayMinutes} 分钟` : "未安排"}</span>
                                    </div>
                                    {entries.length ? (
                                      <ul className="m-0 flex list-none flex-col gap-0.5 p-0">
                                        {entries.map((item) => (
                                          <li key={item.id}>
                                            <button
                                              type="button"
                                              disabled={busy}
                                              onClick={() => edit(item, day.key)}
                                              title={`${practiceLine(item)}，${item.estimated_minutes} 分钟`}
                                              className={`flex w-full cursor-pointer items-baseline justify-between gap-4 rounded-[8px] px-2 py-1.5 text-left transition-colors hover:bg-paper disabled:opacity-50 ${suggested ? "text-ink-secondary" : "text-ink"}`}
                                            >
                                              <span className="min-w-0 text-13 leading-[1.5]">{practiceLine(item)}</span>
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
                        </div>
                        ) : (
                        <div className="flex min-w-0 flex-col pt-4 pb-2">
                          {weekOffset !== 0 ? (
                            <p className="m-0 text-13 leading-[1.7] text-ink-secondary">{weekOffset < 0 ? `${viewLabelPast}没有安排记录。可以回本周查看。` : `${viewLabel}还没有安排。可以回本周查看，或从下方待安排里挑一项排到这一周。`}</p>
                          ) : (
                          <>
                          <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
                            <div className="min-w-0">
                              <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">本周还没排定</h2>
                              <p className="m-0 mt-1 text-13 leading-[1.6] text-ink-secondary">
                                {queueItems.length
                                  ? `${queueItems.length} 项待安排，按每天 ${config?.daily_minutes ?? 60} 分钟约需 ${Math.max(Math.ceil(queueMinutes / Math.max(config?.daily_minutes ?? 60, 1)), 1)} 天。可以逐项安排，或一键排进本周。`
                                  : "先去「面试准备」生成报告，报告里的内容可以加入练习。"}
                              </p>
                            </div>
                            {queueItems.length ? (
                              <div className="flex flex-wrap items-center gap-2">
                                {config ? (
                                  <Button size="sm" disabled={busy || roleFocusPending} onClick={() => openPreview(config)}>一键排进本周</Button>
                                ) : (
                                  <Button size="sm" disabled={busy} onClick={() => { setAvailability(initialAvailability(plan!.today)); setSchedulingMode("settings"); }}>
                                    设置可投入时间
                                  </Button>
                                )}
                                <Button variant="quiet" size="sm" disabled={busy} onClick={() => scrollToSection("schedule-backlog")}>逐项安排</Button>
                              </div>
                            ) : (
                              <Button variant="secondary" size="sm" asChild>
                                <Link href="/research/history">查看面试准备</Link>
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
                                              <span key={item.id} className="min-w-0 text-13 leading-[1.55] text-ink-secondary [overflow-wrap:anywhere]">{practiceLine(item)}</span>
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
                          </>
                          )}
                        </div>
                        )
                      ) : todayItems.length ? (
                        <div className="flex min-w-0 flex-col py-4">
                          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                            <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">
                              今天的安排
                            </h2>
                            <p className="m-0 text-12 tabular-nums text-ink-muted">
                              {`${todayItems.length} 项 · ${todayItems.reduce((sum, item) => sum + item.estimated_minutes, 0)} 分钟`}
                            </p>
                          </div>
                          <div className="mt-3 min-w-0 divide-y divide-line-quiet border-t border-line-quiet">{todayItems.map((item) => renderScheduleItem(item, plan.revision))}</div>
                        </div>
                      ) : (
                        <div className="py-4">
                          <p className="m-0 text-13 leading-[1.7] text-ink-secondary">今天没有安排。可以从下方待安排里挑一项排进来。</p>
                        </div>
                      )}
                    </div>
                  </>
                )}
              </div>
            </Surface>
            {queueItems.length ? (
              <Surface id="schedule-backlog" className="flex min-w-0 scroll-mt-24 flex-col">
                <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 pb-2">
                  <div className="flex items-baseline gap-2.5">
                    <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">待安排</h2>
                    <span className="text-12 tabular-nums text-ink-muted">{queueItems.length} 项 · {queueMinutes} 分钟</span>
                  </div>
                  {config ? (
                    <span className="text-12 tabular-nums text-ink-muted">
                      每天 {config.daily_minutes} 分钟 · 排完约需 {Math.max(Math.ceil(queueMinutes / Math.max(config.daily_minutes, 1)), 1)} 天
                    </span>
                  ) : null}
                </div>
                <p className="m-0 pb-1 text-12 leading-[1.6] text-ink-muted">报告建议的练习先放在这里，点“安排”选一天开始练。</p>
                <ul className="m-0 list-none p-0">
                  {(backlogExpanded ? queueItems : queueItems.slice(0, 8)).map((item) => (
                    <li key={item.id} className="border-b border-line-quiet last:border-b-0">
                      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-6 py-3">
                        <div className="min-w-0">
                          <p className="m-0 text-14 leading-[1.5] text-ink [overflow-wrap:anywhere]">{practiceLine(item)}</p>
                          {item.origin === "report" ? <p className="m-0 mt-0.5 line-clamp-1 text-12 text-ink-muted">{queueTitle(item.title)}</p> : null}
                        </div>
                        <div className="flex flex-none items-center gap-4">
                          <span className="text-13 tabular-nums text-ink-secondary">{item.estimated_minutes} 分钟</span>
                          <Button variant="quiet" size="sm" disabled={busy} onClick={() => edit(item)}>安排</Button>
                        </div>
                      </div>
                    </li>
                  ))}
                </ul>
                {queueItems.length > 8 ? (
                  <div className="pt-3">
                    <button
                      type="button"
                      disabled={busy}
                      className="cursor-pointer border-0 bg-transparent p-0 text-13 font-(--weight-control) text-action hover:underline"
                      onClick={() => setBacklogExpanded((value) => !value)}
                    >
                      {backlogExpanded ? "只看前 8 项" : `展开全部 ${queueItems.length} 项练习`}
                    </button>
                  </div>
                ) : null}
              </Surface>
            ) : null}
            {laterItems.length ? (
              <Surface id="schedule-later" className="flex min-w-0 scroll-mt-24 flex-col">
                <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                  <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">本周之后</h2>
                  <p className="m-0 text-12 tabular-nums text-ink-muted">
                    {laterItems.length} 项 · {laterItems.reduce((sum, item) => sum + item.estimated_minutes, 0)} 分钟
                  </p>
                </div>
                <p className="m-0 mt-1 text-12 leading-[1.6] text-ink-muted">已经排进未来几周的练习，按天列出。需要改动时点「完成」记录进度，或点「更多」调整。</p>
                <ol className="m-0 mt-3 list-none p-0">
                  {laterGroups.map(([date, items]) => (
                    <li key={date} className="border-t border-line-quiet py-2.5">
                      <span className="block text-11 tabular-nums text-ink-muted">{date.slice(5).replace("-", " / ")}</span>
                      <div className="mt-1 min-w-0 divide-y divide-line-quiet">{items.map((item) => renderCompactItem(item, plan.revision))}</div>
                    </li>
                  ))}
                </ol>
              </Surface>
            ) : null}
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
        caption={schedulingMode === "preview" ? "按下方时间预算生成安排预览；确认保存前不会写入日程。" : "设置你每天和每周能投入多少时间，以及通常在哪些天练习。"}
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
                  if (await mutate(() => applySchedule(preview), "每日练习已更新。")) setAvailability(null);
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
          <section className="mt-6 rounded-card bg-surface-muted p-5 text-14 leading-[1.7]">
            <h3 className="mt-0">安排预览</h3>
            {preview.role_focus && currentRoleContext ? (
              <p className="text-12 text-ink-muted">
                按“{currentRoleContext.role.title}”和你的个人背景排定；已接受和手动调整的安排不会被改动。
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
                    <strong className="min-w-0 font-medium [overflow-wrap:anywhere]">{(() => { const target = preview.items.find((i) => i.id === change.item_id); return target ? practiceLine(target) : ""; })()}</strong>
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
                      <p className="m-0 text-13 text-ink [overflow-wrap:anywhere]">{(() => { const target = preview.items.find((i) => i.id === item.item_id); return target ? practiceLine(target) : ""; })()}</p>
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
      {editing ? <SideDrawer
        key={editing.id}
        open={!!editing}
        title={editingOriginal ? "调整练习" : "添加练习"}
        onClose={() => {
          if (!busy) setEditing(null);
        }}
        footer={
          <>
            {editingOriginal ? <Button variant="quiet" className="mr-auto text-danger" disabled={busy} onClick={() => { setRemoving(editingOriginal); setEditing(null); }}>移除这项练习</Button> : null}
            <Button disabled={busy || !!invalidEdit || !editing || (!!editChanges && Object.keys(editChanges).length === 0)} onClick={() => void saveEdit()}>
              保存行动
            </Button>
          </>
        }
      >
        {editing ? (
          <div className="grid gap-5">
            {editingOriginal?.status === "completed" ? (
              <div className="rounded-control bg-surface-row px-3 py-2.5">
                <p className="m-0 text-11 tracking-[0.04em] text-ink-muted">练习复盘</p>
                <p className="m-0 mt-1 whitespace-pre-line text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{editingOriginal.completion_note || "还没有记录复盘。"}</p>
                <Button variant="quiet" size="sm" className="mt-1.5" disabled={busy} onClick={() => { setFinishing(editingOriginal); setNote(editingOriginal.completion_note); setEditing(null); }}>
                  修改复盘
                </Button>
              </div>
            ) : null}
            {editingOriginal?.instructions.trim() ? (
              <div className="rounded-control bg-surface-row px-3 py-2.5">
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
              <input className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" type="date" value={editing.scheduled_date} onChange={(e) => setEditing({ ...editing, scheduled_date: e.target.value })} onInput={(e) => setEditing({ ...editing, scheduled_date: e.currentTarget.value })} onBlur={(e) => { if (e.currentTarget.value !== editing.scheduled_date) setEditing({ ...editing, scheduled_date: e.currentTarget.value }); }} />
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
      </SideDrawer> : null}
      <ConfirmDialog
        open={!!finishing}
        title={finishing?.status === "completed" ? "修改练习复盘" : "记录这次练习完成"}
        confirmLabel={finishing?.status === "completed" ? "保存复盘" : "确认完成"}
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
              finishing?.status === "completed" ? "复盘已更新。" : "练习完成已记录。",
            ))
          )
            setFinishing(null);
        }}
      >
        <p>{finishing ? practiceLine(finishing) : ""}</p>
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
      if (removing && plan && (await mutate(() => changeScheduleItem(plan.revision, removing.id, "remove"), "行动已移除，再次导入同一报告不会重新添加。"))) setRemoving(null);
        }}
      >
        <p>{removing ? practiceLine(removing) : ""}</p>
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
