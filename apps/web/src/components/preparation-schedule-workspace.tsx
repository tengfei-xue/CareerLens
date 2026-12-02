"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import PageHeader, { Panel } from "./ui/page-header";
import SideDrawer, { ConfirmDialog } from "./ui/overlays";
import { EmptyState, ErrorNotice, LoadingRegion } from "./ui/states";
import { Button } from "./ui/shadcn";
import { readPreparation, type PreparationItem as LocalItem } from "../lib/preparation";
import { TIMEZONES } from "../lib/preferences-api";
import { addScheduleItem, applySchedule, changeScheduleItem, fetchSchedule, previewSchedule, scheduleWeek, scheduleWeekMinutes, ScheduleApiError, validDay, type Availability, type RoleFocus, type Schedule, type ScheduleItem, type SchedulePreview } from "../lib/preparation-schedule-api";
import { fetchRolePreparationContext, roleContextMatches, RoleApiError, type RolePreparationContext } from "../lib/roles-api";

type Draft = { id: string; title: string; estimated_minutes: number; priority: number; scheduled_date: string };
const scheduleTabs = [
  { value: "today", label: "今天" },
  { value: "week", label: "本周" },
  { value: "future", label: "后续安排" },
  { value: "pending", label: "待安排" },
  { value: "all", label: "全部" },
] as const;
type ScheduleTab = (typeof scheduleTabs)[number]["value"];
const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const statuses = { suggested: "系统建议", accepted: "已安排", completed: "已完成", skipped: "已跳过" };
const reasons: Record<string, string> = { exceeds_daily_budget: "超过单日可投入时间", insufficient_capacity: "准备期内时间不足", outside_preferred_days: "已有安排不在偏好日", daily_budget_exceeded: "已有安排超过单日预算", weekly_budget_exceeded: "已有安排超过本周预算" };
function initialAvailability(today: string): Availability {
  const end = new Date(today + "T00:00:00Z"); end.setUTCDate(end.getUTCDate() + 27);
  return { timezone: "Asia/Shanghai", start_date: today, target_date: end.toISOString().slice(0, 10), daily_minutes: 60, weekly_minutes: 300, preferred_weekdays: [1, 2, 3, 4, 5] };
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
  const [preview, setPreview] = useState<SchedulePreview | null>(null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [editingOriginal, setEditingOriginal] = useState<ScheduleItem>();
  const [finishing, setFinishing] = useState<ScheduleItem | null>(null);
  const [note, setNote] = useState("");
  const [removing, setRemoving] = useState<ScheduleItem | null>(null);
  const currentRoleContext = roleId && roleContext && roleContextMatches(roleId, roleContext) ? roleContext : null;
  const roleFocus: RoleFocus | null = currentRoleContext ? {
    role_id: currentRoleContext.role.id,
    role_revision: currentRoleContext.role.revision,
    role_sha256: currentRoleContext.role.content_sha256,
    profile_revision: currentRoleContext.profile.revision,
    profile_sha256: currentRoleContext.profile.content_sha256,
  } : null;
  const roleFocusPending = Boolean(roleId) && !roleFocus;
  const reload = useCallback(async () => {
    if (mutationActive.current) return;
    const version = ++requestVersion.current;
    setError("");
    setRefreshRequired(false);
    setPreview(null);
    try { const next = await fetchSchedule(); if (version === requestVersion.current) setPlan(next); }
    catch (e) { if (version === requestVersion.current) setError(e instanceof Error ? e.message : "计划读取失败"); }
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
  useEffect(() => { setTab(scheduleTabs.find(({ value }) => value === requestedView)?.value ?? "week"); }, [requestedView]);
  function selectTab(value: ScheduleTab) {
    setTab(value);
    const url = new URL(window.location.href);
    url.searchParams.set("view", value);
    window.history.pushState(null, "", url.pathname + url.search + url.hash);
  }
  useEffect(() => {
    if (busy || editing || availability || finishing || removing) return;
    const refresh = () => { if (document.visibilityState !== "hidden") void reloadAll(); };
    const timer = window.setInterval(refresh, 60000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); document.removeEventListener("visibilitychange", refresh); };
  }, [busy, editing, availability, finishing, removing, reloadAll]);
  async function mutate(operation: () => Promise<Schedule>, message: string, feedback = false) {
    if (mutationActive.current) return false;
    mutationActive.current = true; requestVersion.current += 1;
    setBusy(true); setError(""); setNotice(""); setFeedbackSaved(false); setRefreshRequired(false);
    try {
      const next = await operation();
      setPlan(next); setPreview(null); setNotice(message); setFeedbackSaved(feedback);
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
          }
          catch (e) {
            setRefreshRequired(e instanceof ScheduleApiError && e.status === 409);
            setError(message + "剩余安排暂时无法预览。你可以稍后重新预览。");
          }
        }
      }
      return true;
    }
    catch (e) {
      setPreview(null);
      setRefreshRequired(e instanceof ScheduleApiError && e.status === 409);
      setError(e instanceof Error ? e.message : "保存失败，请重新读取并核对");
      return false;
    }
    finally { mutationActive.current = false; setBusy(false); }
  }
  function edit(item?: ScheduleItem) {
    setError("");
    setEditingOriginal(item); setEditing({ id: item?.id ?? crypto.randomUUID(), title: item?.title ?? "", estimated_minutes: item?.estimated_minutes ?? 30, priority: item?.priority ?? 2, scheduled_date: item?.scheduled_date ?? "" });
  }
  const editValues = editing ? { title: editing.title, estimated_minutes: editing.estimated_minutes, priority: editing.priority, scheduled_date: editing.scheduled_date || null } : null;
  const editChanges = editValues && editingOriginal ? Object.fromEntries(
    (Object.keys(editValues) as (keyof typeof editValues)[])
      .filter((key) => editValues[key] !== editingOriginal[key])
      .map((key) => [key, editValues[key]])
  ) : null;
  const priorityOnly = !!editChanges && Object.keys(editChanges).length === 1 && "priority" in editChanges;
  async function saveEdit() {
    if (!editing || !editValues || !plan || invalidEdit) return;
    if (editingOriginal && (!editChanges || !Object.keys(editChanges).length)) return;
    const replan = priorityOnly && editingOriginal?.status === "suggested" && !editingOriginal.user_override;
    const saved = await mutate(
      () => editChanges ? changeScheduleItem(plan.revision, editing.id, "edit", editChanges) : addScheduleItem(plan.revision, { ...editValues, id: editing.id }),
      priorityOnly ? "优先级已更新。" : "行动已保存。",
      replan,
    );
    if (saved) setEditing(null);
  }
  const week = plan ? scheduleWeek(plan.today) : null;
  const visible = (plan?.items ?? []).filter(({ scheduled_date: date, status }) => {
    if (!plan || !week) return false;
    const open = status === "accepted" || status === "suggested";
    switch (tab) {
      case "all": return true;
      case "today": return date === plan.today;
      case "week": return !!date && date >= week.start && date <= week.end;
      case "future": return open && !!date && date > week.end;
      case "pending": return open && (!date || date < plan.today);
    }
  })
    .sort((a, b) => (a.scheduled_date ?? "9999").localeCompare(b.scheduled_date ?? "9999") || a.priority - b.priority);
  const plannedMinutes = plan ? scheduleWeekMinutes(plan) : 0;
  const pending = (plan?.items ?? []).filter((i) => (!i.scheduled_date || i.scheduled_date < plan!.today) && !["completed", "skipped"].includes(i.status)).length;
  const config = plan?.availability;
  const invalidAvailability = availabilityProblem(availability);
  const invalidEdit = editing && (!editing.title.trim() || !Number.isInteger(editing.estimated_minutes) || editing.estimated_minutes < 15 || editing.estimated_minutes > 480 || editing.scheduled_date !== "" && !validDay(editing.scheduled_date)) ? "请填写具体行动、15 至 480 的整数分钟，以及有效日期（可留空）。" : "";
  const updateAvailability = (value: Availability) => {
    if (mutationActive.current) return;
    setAvailability(value); setPreview(null);
  };
  async function requestPreview(value: Availability) {
    if (!plan || mutationActive.current || availabilityProblem(value)) return;
    if (roleId && !roleFocus) {
      setError(roleLoading ? "正在核对当前岗位与个人背景版本，请稍后再预览。" : "岗位重点暂不可用，请重新读取岗位与个人背景后再预览。");
      return;
    }
    mutationActive.current = true;
    requestVersion.current += 1;
    setBusy(true); setError(""); setNotice(""); setPreview(null); setRefreshRequired(false);
    try { setPreview(await previewSchedule(plan.revision, value, roleFocus ?? undefined)); }
    catch (e) {
      setRefreshRequired(e instanceof ScheduleApiError && e.status === 409);
      setError(e instanceof Error ? e.message : "预览失败");
    }
    finally { mutationActive.current = false; setBusy(false); }
  }
  function openPreview(value: Availability) {
    updateAvailability(value);
    void requestPreview(value);
  }
  return <div className="grid gap-6 min-w-0 max-md:gap-4">
    <PageHeader title="准备计划" subtitle="根据你的可投入时间持续安排，按练习进展调整。" className="mb-0" actions={<Button disabled={!plan || busy} onClick={() => edit()}>添加行动</Button>} />
    {error ? <ErrorNotice title={refreshRequired ? "计划需要重新读取" : "计划暂未更新"} actions={<Button variant="secondary" size="sm" onClick={() => void reloadAll()} disabled={busy}>{reloadLabel}</Button>}>{error}</ErrorNotice> : null}
    {roleError ? <ErrorNotice title={roleError === "role" ? "岗位上下文不可用" : roleError === "profile" ? "个人背景版本不可用" : "岗位上下文暂未读取"} actions={<Button variant="secondary" size="sm" onClick={() => void reloadAll()} disabled={busy || roleLoading}>重新读取</Button>}>
      {roleError === "role" ? "该岗位可能已归档、已删除或不属于当前账户。请返回目标岗位重新选择。" : roleError === "profile" ? "岗位或个人背景已更新，也可能尚未保存个人背景。重新读取后再预览准备安排。" : "岗位重点服务暂时无法连接。计划本身没有被更改。"}
    </ErrorNotice> : null}
    {notice ? <div className="p-3 px-4 m-0 bg-success-tint text-success text-14 leading-[1.6]"><span role="status">{notice}</span>{feedbackSaved && config && plan?.items.some((item) => item.status === "suggested" && !item.user_override) ? <> <Button variant="link" disabled={busy || roleFocusPending} onClick={() => openPreview(config)}>预览剩余安排</Button></> : null}</div> : null}
    {!plan && !error ? <LoadingRegion label="正在读取准备计划…" /> : null}
    {plan ? <>
      {plan.capacity && plan.capacity.used >= 450 ? <p className="m-0 p-3 px-4 text-ink-secondary bg-surface-muted text-14 leading-[1.7]" role="status">准备计划已使用 {plan.capacity.used} / {plan.capacity.limit} 条记录，其中 {plan.capacity.removed} 条已移除。移除记录会保留你的决定，防止重复加入，因此仍计入上限。</p> : null}
      <section className="flex items-center justify-between gap-6 p-4 px-6 bg-surface-muted rounded-control max-md:flex-col max-md:items-start max-md:gap-4 max-md:p-4" aria-label="可投入时间">
        <strong className="text-16 font-semibold [overflow-wrap:anywhere]">{config ? `每周 ${config.weekly_minutes} 分钟 · 每天最多 ${config.daily_minutes} 分钟` : "设置适合你的准备节奏"}</strong>
        <Button variant="secondary" className="shrink-0" disabled={busy} onClick={() => updateAvailability(config ?? initialAvailability(plan.today))}>调整时间与安排</Button>
      </section>
      <div className="flex items-center justify-between gap-4 max-lg:flex-col max-lg:items-start"><div className="flex gap-5 overflow-x-auto border-b border-line mb-0 max-lg:max-w-full [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" role="tablist" aria-label="计划时间范围" onKeyDown={(event) => {
        const count = scheduleTabs.length;
        const current = scheduleTabs.findIndex(({ value }) => value === tab);
        const next = event.key === "Home" ? 0 : event.key === "End" ? count - 1 : event.key === "ArrowRight" ? (current + 1) % count : event.key === "ArrowLeft" ? (current + count - 1) % count : -1;
        if (next < 0) return;
        event.preventDefault(); selectTab(scheduleTabs[next]!.value);
        event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
      }}>{scheduleTabs.map(({ value, label }) => <button key={value} id={`schedule-tab-${value}`} role="tab" aria-selected={tab === value} aria-controls="schedule-actions" tabIndex={tab === value ? 0 : -1} className={`inline-flex items-center gap-1 min-h-(--control-h) px-1 -mb-px border-0 border-b-2 border-b-transparent bg-transparent text-12 whitespace-nowrap cursor-pointer no-underline hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action ${tab === value ? "text-action border-action font-semibold" : "text-ink-muted"}`} onClick={() => selectTab(value)}>{label}{value === "pending" && pending > 0 ? ` ${pending}` : ""}</button>)}</div><span className="text-12 text-ink-muted">{plan.today} · {plan.timezone}</span></div>
      <section className="rounded-card border border-line bg-paper" id="schedule-actions" role="tabpanel" aria-labelledby={`schedule-tab-${tab}`}>
        {tab === "pending" && pending > 0 ? <div className="border border-line-quiet rounded-control bg-surface-row p-4 px-6 text-14 leading-[1.7] max-md:p-4 [&_p]:my-2 [&_p]:text-ink-secondary">
          <strong>{pending} 项待安排</strong>
          <p>可为尚未接受的系统建议重新排期。已接受和手动调整的练习保留原安排。</p>
          <Button variant="secondary" size="sm" disabled={busy || (!!config && roleFocusPending)} onClick={() => config ? openPreview(config) : updateAvailability(initialAvailability(plan.today))}>{config ? roleLoading ? "正在核对岗位上下文…" : "预览新安排" : "设置可投入时间"}</Button>
        </div> : null}
        {visible.length ? <div className="flex flex-col min-w-0">{visible.map((item) => <article className={`grid grid-cols-[90px_minmax(0,1fr)_auto] items-start gap-5 px-6 py-5 border-b border-line-quiet max-lg:grid-cols-[80px_minmax(0,1fr)] max-lg:gap-4 max-md:grid-cols-1 max-md:gap-3 max-md:px-4 [&.is-done_h2]:text-ink-secondary${item.status === "completed" ? " is-done" : ""}`} key={item.id}>
          <div className="grid gap-2 text-13 text-ink-secondary tabular-nums max-md:flex max-md:items-baseline max-md:gap-3"><strong className="text-ink text-16 font-semibold">{item.scheduled_date?.slice(5).replace("-", " / ") ?? "未安排"}</strong><span>{item.estimated_minutes} 分钟</span></div>
          <div className="min-w-0"><div className="flex flex-wrap gap-2 items-center"><span className={`inline-flex items-center gap-1 rounded-tag px-2 py-1 text-12 font-semibold leading-snug whitespace-nowrap before:h-1.5 before:w-1.5 before:rounded-full before:bg-current before:content-[''] ${item.status === "completed" ? "bg-success-tint text-success" : "bg-neutral-tint text-neutral"}`}>{statuses[item.status]}</span><span className="text-12 text-ink-muted">{item.priority === 1 ? "优先" : item.priority === 3 ? "稍后" : "常规"} · {item.origin === "report" ? "来自成果" : "自己添加"}{item.user_override && item.origin === "report" ? " · 已手动调整" : ""}</span></div><h2 className="text-16 font-semibold leading-[1.65] my-2 mb-1 [overflow-wrap:anywhere]">{item.title}</h2>
            {item.instructions ? <details className="mt-2 text-ink-secondary text-13 leading-[1.7]"><summary className="cursor-pointer w-fit">查看建议行动</summary><p className="whitespace-pre-line [overflow-wrap:anywhere] my-3">{item.instructions}</p>{item.source_task_id ? <Link className="inline-flex items-center gap-1 border-0 bg-none px-0 py-1 min-h-0 text-12 font-semibold whitespace-nowrap cursor-pointer no-underline text-action hover:text-action-hover hover:underline underline-offset-3" href={`/research/${item.source_task_id}/report`}>查看原成果</Link> : null}</details> : null}
            {item.completion_note ? <p className="text-12 text-ink-muted">复盘：{item.completion_note}</p> : null}
          </div>
          <div className="flex justify-end items-center gap-x-4 gap-y-2 flex-wrap pt-1 max-lg:col-start-2 max-lg:justify-start max-lg:pt-0 max-md:col-start-1 max-md:gap-x-5 [&_a]:text-13 [&_a]:max-md:min-h-[44px] [&_button]:max-md:min-h-[44px]">{item.status === "completed" || item.status === "skipped" ? <Button variant="link" className="max-md:text-13 max-md:min-h-[44px]" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(plan.revision, item.id, "reopen"), "行动已重新打开。")}>重新打开</Button> : <>
            {item.status === "suggested" ? <Button variant="secondary" size="sm" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(plan.revision, item.id, "accept"), "已接受建议，后续排程会保留这项安排。")}>接受建议</Button> : null}
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => { setFinishing(item); setNote(""); }}>完成</Button><Button variant="link" className="max-md:text-13 max-md:min-h-[44px]" disabled={busy} onClick={() => void mutate(() => changeScheduleItem(plan.revision, item.id, "skip"), "已跳过。", true)}>跳过</Button></>}
            <Button variant="link" className="max-md:text-13 max-md:min-h-[44px]" disabled={busy} onClick={() => edit(item)}>调整</Button><Button variant="destructive" className="max-md:min-h-[44px]" disabled={busy} onClick={() => setRemoving(item)}>移除</Button>
          </div>
        </article>)}</div> : <EmptyState title={tab === "today" ? "今天还没有安排" : tab === "week" ? "本周还没有安排" : tab === "future" ? "本周之后还没有安排" : "这里还没有行动"}>从准备成果加入建议，或添加自己的练习；设置可投入时间后预览安排。</EmptyState>}
        <div className="border border-line-quiet rounded-control bg-surface-row p-4 px-6 text-14 leading-[1.7] max-md:p-4 [&_p]:my-2 [&_p]:text-ink-secondary"><strong>{tab === "future" ? `本周之后：${visible.length} 项行动 · 预计 ${visible.reduce((sum, item) => sum + item.estimated_minutes, 0)} 分钟` : `本周已完成与待安排预计投入 ${plannedMinutes} 分钟${config ? ` · 可投入 ${config.weekly_minutes} 分钟` : ""}`}</strong><p>{tab !== "future" && config && plannedMinutes > config.weekly_minutes ? "已有安排超出本周可投入时间，可手动调整；系统不会覆盖你的决定。" : "完成或跳过后可重新预览后续建议；已接受与手动修改的安排会保留。"}</p>{config ? <Button variant="link" disabled={busy || roleFocusPending} onClick={() => updateAvailability(config)}>更新后续建议</Button> : null}</div>
      </section>
      <Panel title="从成果加入行动" caption="导入岗位要求对应的准备建议。预计时长初始为 30 分钟，可逐项调整。" headAction={<Link className="inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap no-underline text-action hover:text-action-hover" href="/results">选择准备成果</Link>}>
        <p className="text-12 text-ink-muted">在准备成果中选择“加入准备计划”，再回到这里按可投入时间安排。已完成、跳过或移除的行动会保留你的决定。</p>
      </Panel>
      {local.length ? <Panel title="此浏览器的旧清单" caption="原内容会保留。逐项导入后在工作区保存，已完成记录需你再次确认。"><ul className="list-none p-0 m-0">{local.map((item) => <li key={item.id} className="flex justify-between items-center gap-4 py-3 border-b border-line-quiet"><span className="[overflow-wrap:anywhere] min-w-0">{item.text}{item.done ? " · 本机标记已完成" : ""}</span><Button variant="link" className="shrink-0" disabled={busy || plan.items.some((i) => i.id === item.id)} onClick={() => void mutate(() => addScheduleItem(plan.revision, { id: item.id, title: item.text, estimated_minutes: 30, priority: 2, scheduled_date: null }), "已导入行动，原浏览器记录已保留。")}>{plan.items.some((i) => i.id === item.id) ? "已导入" : "导入到计划"}</Button></li>)}</ul></Panel> : null}
    </> : null}
    <SideDrawer open={!!availability} title="调整时间与安排" caption="设置你的学习与练习时间，独立于单次 Agent 执行预算。" onClose={() => { if (!busy) { setAvailability(null); setPreview(null); } }} footer={<><Button variant="secondary" disabled={busy} onClick={() => { setAvailability(null); setPreview(null); }}>取消</Button>{preview ? <Button disabled={busy} onClick={async () => { if (await mutate(() => applySchedule(preview), "准备安排已更新。")) setAvailability(null); }}>确认保存安排</Button> : <Button disabled={busy || roleFocusPending || !!invalidAvailability} onClick={() => { if (availability) void requestPreview(availability); }}>{busy ? "正在预览…" : roleFocusPending ? "正在核对岗位上下文…" : "预览安排"}</Button>}</>}>
      {availability ? <div className="grid gap-5">{([["start_date", "准备开始日期"], ["target_date", "目标日期"]] as const).map(([key, label]) => <label className="flex flex-col gap-1 min-w-0" key={key}><span>{label}</span><input className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" type="date" value={availability[key]} onChange={(e) => updateAvailability({ ...availability, [key]: e.target.value })} /></label>)}{([["daily_minutes", "每天最多投入（分钟）", 480], ["weekly_minutes", "每周最多投入（分钟）", 3360]] as const).map(([key, label, max]) => <label className="flex flex-col gap-1 min-w-0" key={key}><span>{label}</span><input className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" type="number" min={15} max={max} value={availability[key]} onChange={(e) => updateAvailability({ ...availability, [key]: Number(e.target.value) })} /></label>)}<fieldset className="border-0 m-0 p-0 min-w-0"><legend className="text-14 font-medium p-0 mb-2">通常方便的日子</legend><div className="flex flex-wrap gap-x-4 gap-y-2">{weekdays.map((label, index) => <label key={label} className="inline-flex items-center gap-1 min-h-[36px] text-14 max-md:min-h-[44px]"><input type="checkbox" checked={availability.preferred_weekdays.includes(index + 1)} onChange={(e) => updateAvailability({ ...availability, preferred_weekdays: e.target.checked ? [...availability.preferred_weekdays, index + 1].sort() : availability.preferred_weekdays.filter((d) => d !== index + 1) })} />{label}</label>)}</div></fieldset><label className="flex flex-col gap-1 min-w-0"><span>计划时区</span><select className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" value={availability.timezone} onChange={(e) => updateAvailability({ ...availability, timezone: e.target.value as Availability["timezone"] })}>{TIMEZONES.map((z) => <option key={z.value} value={z.value}>{z.label}</option>)}</select></label></div> : null}
      {preview ? <section className="pt-6 mt-6 border-t border-line text-14 leading-[1.7]"><h3 className="mt-0">安排预览</h3>{preview.role_focus && currentRoleContext ? <p className="text-12 text-ink-muted">依据岗位“{currentRoleContext.role.title}”第 {preview.role_focus.role_revision} 版和个人背景第 {preview.role_focus.profile_revision} 版；岗位重点只调整同一优先级内的未接受建议。</p> : null}{preview.role_focus ? <p className="text-12 text-ink-muted" role="status">{preview.focused_item_ids?.length ? `找到 ${preview.focused_item_ids.length} 项与当前岗位准备重点匹配的待调整行动。` : "已核对当前岗位和个人背景，但计划中没有匹配到待调整行动。"}</p> : null}<p>{preview.changes.length} 项建议调整 · {preview.unscheduled.length} 项尚未排入 · 已接受与手动调整的行动保留</p><ul className="list-none p-0">{preview.changes.map((change) => <li key={change.item_id} className="grid gap-2 py-3 border-b border-line-quiet"><strong className="font-medium [overflow-wrap:anywhere]">{preview.items.find((i) => i.id === change.item_id)?.title}</strong><span className="text-ink-secondary">{change.previous_date ?? "未安排"} → {change.proposed_date ?? "暂不安排"}</span></li>)}</ul>{preview.unscheduled.map((item) => <p key={item.item_id}>{preview.items.find((i) => i.id === item.item_id)?.title}：{reasons[item.reason]}</p>)}{preview.conflicts.map((conflict, index) => <p key={index}>{conflict.day}：{reasons[conflict.reason]}</p>)}</section> : null}
      {invalidAvailability ? <p role="alert">{invalidAvailability}</p> : null}
      {error ? <div><p role="alert">{error}</p><Button variant="link" disabled={busy} onClick={() => void reloadAll()}>{reloadLabel}</Button></div> : null}
    </SideDrawer>
    <SideDrawer open={!!editing} title={editingOriginal ? "调整行动" : "添加准备行动"} onClose={() => { if (!busy) setEditing(null); }} footer={<Button disabled={busy || !!invalidEdit || !editing || (!!editChanges && Object.keys(editChanges).length === 0)} onClick={() => void saveEdit()}>保存行动</Button>}>
      {editing ? <div className="grid gap-5"><label className="flex flex-col gap-1 min-w-0"><span id="schedule-action-label">具体行动</span><textarea aria-labelledby="schedule-action-label" className="w-full min-w-0 min-h-[110px] rounded-control border border-line-strong bg-paper px-2 py-2 text-13 leading-normal text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" maxLength={240} value={editing.title} onChange={(e) => setEditing({ ...editing, title: e.target.value })} /></label><label className="flex flex-col gap-1 min-w-0"><span>预计投入（分钟）</span><input className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" type="number" min={15} max={480} value={editing.estimated_minutes} onChange={(e) => setEditing({ ...editing, estimated_minutes: Number(e.target.value) })} /></label><label className="flex flex-col gap-1 min-w-0"><span>日期（可留空）</span><input className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" type="date" value={editing.scheduled_date} onChange={(e) => setEditing({ ...editing, scheduled_date: e.target.value })} /></label><label className="flex flex-col gap-1 min-w-0"><span id="schedule-priority-label">优先级</span><select aria-labelledby="schedule-priority-label" className="w-full min-w-0 min-h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" value={editing.priority} onChange={(e) => setEditing({ ...editing, priority: Number(e.target.value) })}><option value={1}>优先</option><option value={2}>常规</option><option value={3}>稍后</option></select></label><p className="text-12 text-ink-muted">手动修改的安排会保留，自动排程不会覆盖。</p></div> : null}{invalidEdit ? <p role="alert">{invalidEdit}</p> : null}{error ? <div><p role="alert">{error}</p><Button variant="link" disabled={busy} onClick={() => void reloadAll()}>{reloadLabel}</Button></div> : null}
    </SideDrawer>
    <ConfirmDialog open={!!finishing} title="记录这次练习完成" confirmLabel="确认完成" busy={busy} onClose={() => setFinishing(null)} onConfirm={async () => { if (finishing && plan && await mutate(() => changeScheduleItem(plan.revision, finishing.id, "complete", { completion_note: note }), "练习完成已记录。", true)) setFinishing(null); }}><p>{finishing?.title}</p><label className="flex flex-col gap-1 min-w-0"><span id="schedule-reflection-label">练习收获或复盘（选填）</span><textarea aria-labelledby="schedule-reflection-label" className="w-full min-w-0 min-h-28 rounded-control border border-line-strong bg-paper px-2 py-2 text-13 leading-normal text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></label>{error ? <div><p role="alert">{error}</p><Button variant="link" disabled={busy} onClick={() => void reloadAll()}>{reloadLabel}</Button></div> : null}</ConfirmDialog>
    <ConfirmDialog open={!!removing} title="移除这项行动？" confirmLabel="移除行动" danger busy={busy} onClose={() => setRemoving(null)} onConfirm={async () => { if (removing && plan && await mutate(() => changeScheduleItem(plan.revision, removing.id, "remove"), "行动已移除，再次导入同一成果不会重新添加。")) setRemoving(null); }}><p>{removing?.title}</p>{error ? <div><p role="alert">{error}</p><Button variant="link" disabled={busy} onClick={() => void reloadAll()}>{reloadLabel}</Button></div> : null}</ConfirmDialog>
  </div>;
}
