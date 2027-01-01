"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { CalendarDays, Check, ChevronDown, Minus, Plus, X } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "./ui/shadcn/dialog";
import SchedulePlanner from "./schedule-planner";
import { ErrorNotice, LoadingRegion } from "./ui/states";
import { cn } from "./ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, FIELD_LABEL, SAAS_INPUT, SURFACE_CARD } from "./ui/saas-surface";
import { addScheduleItem, applySchedule, changeScheduleItem, fetchSchedule, scheduleEditChanges, ScheduleApiError, validDay, type Schedule, type ScheduleItem, type SchedulePreview } from "../lib/preparation-schedule-api";
import { editableTitle, practiceInstructions, practiceLine } from "../lib/practice-label";
import { fetchRoles, type RoleRecord } from "../lib/roles-api";
import { addDays, filterPreparationItems, nextMonday, pendingItem, preparationDateLabel, type PreparationScope, type PreparationStatus } from "../lib/preparation-table";

type Draft = { priority: number; id: string; title: string; estimated_minutes: number; scheduled_date: string; status: "pending" | "completed" | "skipped" };
type Toast = { key: number; message: string; undo?: () => void };
const FOCUS = "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";
const CONTROL = "h-9 px-3";

function errorMessage(cause: unknown): string {
  if (cause instanceof ScheduleApiError) return cause.message;
  if (cause instanceof Error && cause.name === "TimeoutError") return "请求超时，请检查连接后重试。";
  return "操作没有完成，请重新读取并核对结果。";
}

export default function PreparationScheduleWorkspace() {
  const searchParams = useSearchParams();
  const requestedView = searchParams.get("view");
  const requestedDate = searchParams.get("date");
  const requestedRole = searchParams.get("roleId");
  const [plan, setPlan] = useState<Schedule | null>(null);
  const [roles, setRoles] = useState<RoleRecord[]>([]);
  const [reportRoles, setReportRoles] = useState<Record<string, string>>({});
  const [reportRoleLabels, setReportRoleLabels] = useState<Record<string, string>>({});
  const [roleFilter, setRoleFilter] = useState("all");
  const [scope, setScope] = useState<PreparationScope>("all");
  const [status, setStatus] = useState<PreparationStatus>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [original, setOriginal] = useState<ScheduleItem | null>(null);
  const [editRole, setEditRole] = useState("personal");
  const [planning, setPlanning] = useState(false);
  const mutation = useRef(false);
  const loadVersion = useRef(0);
  const toastTimer = useRef<number | null>(null);
  const scheduleRef = useRef<Schedule | null>(null);

  const showToast = useCallback((message: string, undo?: () => void) => {
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    setToast({ key: Date.now(), message, ...(undo ? { undo } : {}) });
    toastTimer.current = window.setTimeout(() => setToast(null), undo ? 4500 : 3000);
  }, []);

  useEffect(() => () => { if (toastTimer.current) window.clearTimeout(toastTimer.current); }, []);

  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    setLoading(true); setError("");
    try {
      const next = await fetchSchedule();
      if (version === loadVersion.current) {
        scheduleRef.current = next;
        setPlan(next);
        const links = Object.entries(next.report_roles ?? {});
        setReportRoles(Object.fromEntries(links.map(([id, role]) => [id, role.role_id])));
        setReportRoleLabels(Object.fromEntries(links.map(([id, role]) => [id, role.company ? role.company + " · " + role.title : role.title])));
      }
    } catch (cause) {
      if (version === loadVersion.current) setError(errorMessage(cause));
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    let active = true;
    void fetchRoles().then((items) => { if (active) setRoles(items); }).catch(() => {});
    return () => { active = false; loadVersion.current += 1; };
  }, [load]);

  useEffect(() => {
    if (requestedView === "week" && requestedDate === plan?.today) setScope("today");
    else if (requestedView === "pending") setScope("backlog");
    if (requestedRole) setRoleFilter(requestedRole);
  }, [requestedView, requestedDate, requestedRole, plan?.today]);

  async function mutate(operation: (current: Schedule) => Promise<Schedule>, message: string): Promise<Schedule | null> {
    const current = scheduleRef.current;
    if (!current || mutation.current) return null;
    mutation.current = true; setBusy(true); setError("");
    try {
      const next = await operation(current);
      scheduleRef.current = next; setPlan(next); showToast(message);
      return next;
    } catch (cause) {
      setError(errorMessage(cause));
      return null;
    } finally { mutation.current = false; setBusy(false); }
  }

  const roleOf = useCallback((item: ScheduleItem) => item.manual_role_id ?? item.focus?.role_id ?? (item.source_task_id ? reportRoles[item.source_task_id] : undefined) ?? "personal", [reportRoles]);
  const roleLabel = useCallback((key: string) => {
    if (key === "personal") return "个人练习";
    const role = roles.find((item) => item.id === key);
    return role ? (role.company ? `${role.company} · ${role.title}` : role.title) : "岗位信息暂不可用";
  }, [roles]);
  const items = plan?.items ?? [];
  const todayItems = items.filter((item) => item.scheduled_date === plan?.today && pendingItem(item));
  const todayMinutes = todayItems.reduce((sum, item) => sum + item.estimated_minutes, 0);
  const backlog = items.filter((item) => !item.scheduled_date && pendingItem(item));
  const roleOptions = [...new Set(items.map(roleOf))];
  if (roleFilter !== "all" && !roleOptions.includes(roleFilter)) roleOptions.push(roleFilter);
  const rows = plan ? filterPreparationItems(items, scope, status, roleFilter, plan.today, roleOf) : [];
  const dirty = editing && (!original || editing.priority !== original.priority ||
    editRole !== roleOf(original) || editing.title.trim() !== editableTitle(original) ||
    editing.estimated_minutes !== original.estimated_minutes ||
    (editing.scheduled_date || null) !== original.scheduled_date ||
    editing.status !== (pendingItem(original) ? "pending" : original.status));
  const editInvalid = editing && (!editing.title.trim() || !Number.isInteger(editing.estimated_minutes) || editing.estimated_minutes < 15 || editing.estimated_minutes > 480 || (editing.scheduled_date !== "" && !validDay(editing.scheduled_date)));
  function openEditor(item?: ScheduleItem, date?: string) {
    setError("");
    setOriginal(item ?? null);
    setEditRole(item ? roleOf(item) : roles.some((role) => role.id === roleFilter) ? roleFilter : "personal");
    setEditing({
      id: item?.id ?? crypto.randomUUID(),
      title: item ? editableTitle(item) : "",
      estimated_minutes: item?.estimated_minutes ?? 15,
      priority: item?.priority ?? 2,
      scheduled_date: item ? item.scheduled_date ?? "" : date ?? plan?.today ?? "",
      status: item?.status === "completed" || item?.status === "skipped" ? item.status : "pending",
    });
  }

  async function saveEditor() {
    if (!editing || !plan || editInvalid || original && !dirty) return;
    const next = await mutate(async (current) => {
      const roleId = editRole === "personal" ? null : editRole;
      if (!original) return addScheduleItem(current.revision, {
        id: editing.id, title: editing.title.trim(), estimated_minutes: editing.estimated_minutes,
        priority: editing.priority, scheduled_date: editing.scheduled_date || null, role_id: roleId,
      });
      const changes = scheduleEditChanges(original, {
        title: editing.title.trim(), estimated_minutes: editing.estimated_minutes,
        priority: editing.priority, scheduled_date: editing.scheduled_date || null,
      });
      return changeScheduleItem(current.revision, original.id, "edit", {
        ...changes, target_status: editing.status,
        ...(original.origin === "manual" && editRole !== roleOf(original) ? { role_id: roleId } : {}),
      });
    }, original ? "练习已保存" : editing.scheduled_date ? `已添加到 ${preparationDateLabel(editing.scheduled_date, plan.today)}` : "已设为未排期");
    if (next) setEditing(null);
  }

  async function toggleComplete(item: ScheduleItem) {
    await mutate((current) => changeScheduleItem(current.revision, item.id, pendingItem(item) ? "complete" : "reopen"), pendingItem(item) ? "已完成，已移至末尾" : "已重新打开");
  }

  async function remove(item: ScheduleItem) {
    const next = await mutate((current) => changeScheduleItem(current.revision, item.id, "remove"), "练习已移除");
    if (!next) return;
    showToast("练习已移除", () => {
      void mutate(() => changeScheduleItem(next.revision, item.id, "restore"), "已撤销移除");
    });
  }

  async function confirmPreview(preview: SchedulePreview) {
    const next = await mutate(() => applySchedule(preview), "排期已写入");
    if (next) setPlanning(false);
  }

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-[1080px] flex-1 flex-col gap-5">
      <header className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
        <div>
          <h1 className="m-0 text-[22px] leading-tight font-semibold tracking-[-0.02em] text-slate-900">每日安排</h1>
          <p className="m-0 mt-1 text-[13.5px] tabular-nums text-slate-500">{plan ? todayItems.length ? `今天 ${plan.today.slice(5).replace("-", "/")} 待完成 ${todayItems.length} 项 · 约 ${todayMinutes} 分钟` : "今天的练习已全部处理完，已完成和已跳过会自动排在列表末尾。" : "正在读取今天的练习安排…"}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button type="button" className={cn(BTN_GHOST, "h-9 cursor-pointer px-3.5 text-[13px] font-medium", FOCUS)} disabled={!plan || busy} onClick={() => { setError(""); setPlanning(true); }}><CalendarDays className="size-3.5" />自动排期</button>
          <button type="button" className={cn(BTN_PRIMARY, "h-9 cursor-pointer px-4 text-[13px] font-medium", FOCUS)} disabled={!plan} onClick={() => openEditor()}><Plus className="size-3.5" />添加练习</button>
        </div>
      </header>

      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div className="inline-flex h-9 w-fit items-center rounded-lg bg-[#eceff4] p-0.5" role="group" aria-label="范围筛选">
          {([{ key: "all", label: "全部" }, { key: "today", label: `今天 ${todayItems.length || ""}` }, { key: "backlog", label: `未排期 ${backlog.length || ""}` }] as const).map((option) => <button key={option.key} type="button" aria-pressed={scope === option.key} onClick={() => setScope(option.key)} className={cn("h-8 cursor-pointer rounded-md px-3.5 text-[12.5px] font-medium whitespace-nowrap transition-colors", FOCUS, scope === option.key ? "bg-white font-semibold text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900")}>{option.label}</button>)}
        </div>
        <div className="flex items-center gap-2">
          <Select value={roleFilter} onChange={setRoleFilter} label="岗位筛选" options={[{ value: "all", label: "全部岗位" }, ...roleOptions.map((key) => ({ value: key, label: roleLabel(key) }))]} />
          <Select value={status} onChange={(value) => setStatus(value as PreparationStatus)} label="状态筛选" options={[{ value: "all", label: "全部状态" }, { value: "pending", label: "待完成" }, { value: "completed", label: "已完成" }, { value: "skipped", label: "已跳过" }]} />
        </div>
      </div>

      {error ? <ErrorNotice actions={<button type="button" className={cn(BTN_PRIMARY, "h-8 px-3 text-[12px]", FOCUS)} onClick={() => void load()}>重新读取</button>}>{error}</ErrorNotice> : null}
      <div className={cn(SURFACE_CARD, "overflow-hidden")}>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[700px] border-collapse text-left">
            <thead><tr className="border-b border-slate-900/[0.07] bg-[#fafbfc] text-[12px] font-semibold text-slate-500"><th className="px-5 py-3">练习内容</th><th className="w-[160px] px-4 py-3 whitespace-nowrap">关联岗位</th><th className="w-[150px] px-4 py-3 whitespace-nowrap">安排日期</th><th className="w-[84px] px-4 py-3 whitespace-nowrap">状态</th><th className="w-[124px] py-3 pr-5 pl-4 text-right whitespace-nowrap">操作</th></tr></thead>
            <tbody className="divide-y divide-slate-900/[0.06] text-[13.5px]">
              {rows.map((item) => {
                const done = item.status === "completed";
                const skipped = item.status === "skipped";
                const overdue = plan?.planning_defaults?.notify_overdue && pendingItem(item) && item.scheduled_date && item.scheduled_date < plan!.today;
                return <tr key={item.id} className="transition-colors hover:bg-slate-50/70">
                  <td className="w-auto max-w-0 px-5 py-3.5"><div className="flex items-start gap-3"><button type="button" disabled={busy || skipped} aria-label={done ? `重新打开 ${practiceLine(item)}` : skipped ? `${practiceLine(item)} 已跳过，可在编辑中重开` : `完成 ${practiceLine(item)}`} onClick={() => void toggleComplete(item)} className={cn("mt-0.5 inline-flex size-[17px] shrink-0 cursor-pointer items-center justify-center rounded-full border-[1.5px] border-slate-300 bg-white transition-colors hover:border-[#0066ff] hover:bg-blue-50 disabled:cursor-not-allowed", FOCUS, done && "border-emerald-500 bg-emerald-500 text-white hover:border-emerald-500 hover:bg-emerald-500", skipped && "bg-slate-100 text-slate-400")}>{done ? <Check className="size-2.5" /> : skipped ? <Minus className="size-2.5" /> : null}</button><div className="min-w-0"><button type="button" onClick={() => openEditor(item)} className={cn("block max-w-full cursor-pointer truncate rounded text-left font-medium transition-colors hover:text-[#0066ff]", FOCUS, pendingItem(item) ? "text-slate-900" : "text-slate-400 line-through")} title={practiceLine(item)}>{practiceLine(item)}</button><div className="mt-0.5 text-[12px] tabular-nums text-slate-400">{item.estimated_minutes} 分钟{item.origin === "report" ? " · 报告建议" : item.origin === "requirement" ? " · 岗位要求" : ""}</div></div></div></td>
                  <td className="max-w-[160px] truncate px-4 py-3.5 text-[13px] text-slate-600" title={roleLabel(roleOf(item))}>{item.source_task_id && reportRoleLabels[item.source_task_id] ? reportRoleLabels[item.source_task_id] : roleLabel(roleOf(item))}</td>
                  <td className={cn("px-4 py-3.5 text-[13px] tabular-nums whitespace-nowrap", overdue ? "font-medium text-amber-700" : item.scheduled_date ? "text-slate-500" : "text-slate-400")}>{overdue ? `已逾期 · ${preparationDateLabel(item.scheduled_date, plan!.today)}` : preparationDateLabel(item.scheduled_date, plan!.today)}</td>
                  <td className={cn("px-4 py-3.5 text-[12px] whitespace-nowrap", done ? "font-medium text-emerald-700" : skipped ? "text-slate-400" : "font-medium text-[#0066ff]")}>{done ? "已完成" : skipped ? "已跳过" : "待完成"}</td>
                  <td className="py-3.5 pr-5 pl-4 text-right whitespace-nowrap"><div className="inline-flex items-center justify-end gap-1"><button type="button" onClick={() => openEditor(item)} className={cn("cursor-pointer rounded-md px-2 py-1 text-[12.5px] font-medium text-[#0066ff] hover:bg-blue-50", FOCUS)}>编辑</button><button type="button" disabled={busy} onClick={() => void remove(item)} className={cn("cursor-pointer rounded-md px-2 py-1 text-[12.5px] text-slate-400 hover:bg-red-50 hover:text-red-600 disabled:opacity-45", FOCUS)}>移除</button></div></td>
                </tr>;
              })}
            </tbody>
          </table>
        </div>
        {loading ? <LoadingRegion label="正在读取每日安排…" /> : null}
        {!loading && !rows.length ? <div className="space-y-2 px-5 py-16 text-center text-[13.5px] text-slate-500"><p className="m-0">{roleFilter !== "all" || status !== "all" ? "没有符合筛选条件的练习" : scope === "today" ? "今天还没有安排练习" : scope === "backlog" ? "所有练习都已排期" : "还没有练习安排"}</p>{roleFilter !== "all" || status !== "all" ? <button type="button" className={cn("cursor-pointer text-[13px] font-medium text-[#0066ff] hover:underline", FOCUS)} onClick={() => { setRoleFilter("all"); setStatus("all"); }}>清空筛选</button> : scope === "today" || scope === "all" ? <button type="button" className={cn("cursor-pointer text-[13px] font-medium text-[#0066ff] hover:underline", FOCUS)} onClick={() => openEditor(undefined, scope === "today" ? plan?.today : undefined)}>{scope === "today" ? "+ 添加到今天" : "+ 添加第一条练习"}</button> : null}</div> : null}
      </div>

      <Dialog open={Boolean(editing)} onOpenChange={(open) => { if (!open && !busy) setEditing(null); }}>
        <DialogContent className="max-h-[calc(100vh-48px)] max-w-[540px] gap-5 overflow-y-auto rounded-2xl p-7" showCloseButton={false}>
          {editing ? <><div className="flex items-start justify-between gap-4"><div><DialogTitle className="text-[17px] text-slate-900">{original ? "编辑练习" : "添加练习"}</DialogTitle><DialogDescription className="mt-0.5 text-[12.5px] text-slate-500">可排到任意日期，或暂存为未排期。</DialogDescription></div><button type="button" aria-label="关闭" disabled={busy} onClick={() => setEditing(null)} className={cn("cursor-pointer rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700", FOCUS)}><X className="size-4" /></button></div>
            {error ? <p role="alert" className="text-sm text-rose-700">{error}</p> : null}
            <div className="space-y-4"><Field label="练习内容"><input className={cn(SAAS_INPUT, "h-10 px-3.5")} maxLength={240} value={editing.title} onChange={(event) => setEditing({ ...editing, title: event.target.value })} placeholder="例如：口述演练 Redis 缓存击穿与雪崩" /></Field>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2"><Field label="关联岗位"><select className={cn(SAAS_INPUT, "h-10 px-3")} disabled={Boolean(original && original.origin !== "manual")} value={editRole} onChange={(event) => setEditRole(event.target.value)}><option value="personal">个人练习</option>{roles.map((role) => <option key={role.id} value={role.id}>{roleLabel(role.id)}</option>)}{editRole !== "personal" && !roles.some((role) => role.id === editRole) ? <option value={editRole}>关联岗位</option> : null}</select></Field><Field label="预计时长"><select className={cn(SAAS_INPUT, "h-10 px-3")} value={editing.estimated_minutes} onChange={(event) => setEditing({ ...editing, estimated_minutes: Number(event.target.value) })}>{[...new Set([15, 20, 30, 45, 60, 90, editing.estimated_minutes])].sort((a, b) => a - b).map((value) => <option value={value} key={value}>{value} 分钟</option>)}</select></Field></div>
              <div className="space-y-2"><div className="flex items-center justify-between"><span className={FIELD_LABEL}>安排日期</span><label className="inline-flex cursor-pointer items-center gap-1.5 text-[12.5px] text-slate-500"><input type="checkbox" className="rounded border-slate-300" checked={!editing.scheduled_date} onChange={(event) => setEditing({ ...editing, scheduled_date: event.target.checked ? "" : plan?.today ?? "" })} />暂不排期</label></div><input type="date" aria-label="安排日期" disabled={!editing.scheduled_date} className={cn(SAAS_INPUT, "h-10 px-3.5 tabular-nums")} value={editing.scheduled_date} onChange={(event) => setEditing({ ...editing, scheduled_date: event.target.value })} /><div className="flex items-center gap-2 pt-0.5">{[{ label: "今天", value: plan?.today ?? "" }, { label: "明天", value: addDays(plan?.today ?? "", 1) }, { label: "下周一", value: nextMonday(plan?.today ?? "") }].map((option) => <button type="button" key={option.label} disabled={!option.value} onClick={() => setEditing({ ...editing, scheduled_date: option.value })} className={cn(BTN_GHOST, "h-8 cursor-pointer px-3 text-[12px] font-medium", FOCUS)}>{option.label}</button>)}</div></div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="排期优先级">
                  <select className={cn(SAAS_INPUT, "h-10 px-3")} value={editing.priority} onChange={(event) => setEditing({ ...editing, priority: Number(event.target.value) })}>
                    <option value={1}>高</option><option value={2}>普通</option><option value={3}>低</option>
                  </select>
                </Field>
                {original ? <Field label="状态"><select className={cn(SAAS_INPUT, "h-10 px-3")} value={editing.status} onChange={(event) => setEditing({ ...editing, status: event.target.value as Draft["status"] })}><option value="pending">待完成</option><option value="completed">已完成</option><option value="skipped">已跳过</option></select></Field> : null}
              </div>
              {original && practiceInstructions(original.instructions) ? <details className="rounded-lg bg-slate-50 px-3 py-2 text-[12px] text-slate-500"><summary className="cursor-pointer">查看练习说明</summary><p className="mt-2 mb-0 whitespace-pre-line leading-relaxed">{practiceInstructions(original.instructions)}</p></details> : null}
            </div>
            <div className="flex items-center justify-end gap-2.5 border-t border-slate-900/[0.06] pt-3">{original && !dirty ? <span className="mr-auto text-[12px] text-slate-400">还没有改动</span> : null}<button type="button" className={cn(BTN_GHOST, "h-10 cursor-pointer px-4 text-[13px] font-medium", FOCUS)} disabled={busy} onClick={() => setEditing(null)}>取消</button><button type="button" className={cn(BTN_PRIMARY, "h-10 cursor-pointer px-5 text-[13px] font-medium", FOCUS)} disabled={busy || Boolean(editInvalid) || Boolean(original && !dirty)} onClick={() => void saveEditor()}>{busy ? "正在保存…" : "保存"}</button></div>
          </> : null}
        </DialogContent>
      </Dialog>

      {planning && plan ? (
        <SchedulePlanner plan={plan} busy={busy} error={error} onConfirm={confirmPreview}
          onClose={() => { setPlanning(false); setError(""); }} />
      ) : null}

      {toast ? <div key={toast.key} role="status" aria-live="polite" className="fixed bottom-6 left-1/2 z-[90] flex max-w-[calc(100vw-32px)] -translate-x-1/2 items-center gap-3 rounded-[9px] bg-slate-900 px-3.5 py-2.5 text-[12.5px] font-medium text-white shadow-xl"><span>{toast.message}</span>{toast.undo ? <button type="button" className={cn("shrink-0 cursor-pointer rounded text-blue-400 hover:text-blue-300", FOCUS)} onClick={() => { setToast(null); toast.undo?.(); }}>撤销</button> : null}</div> : null}
    </div>
  );
}

function Select({ value, onChange, options, label }: { value: string; onChange: (value: string) => void; options: Array<{ value: string; label: string }>; label: string }) {
  return <span className="relative inline-flex"><select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} className={cn(SAAS_INPUT, CONTROL, "max-w-[220px] cursor-pointer appearance-none pr-8 text-[13px]")}>{options.map((option) => <option value={option.value} key={option.value}>{option.label}</option>)}</select><ChevronDown className="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-slate-400" /></span>;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="grid min-w-0 gap-1.5"><span className={FIELD_LABEL}>{label}</span>{children}</label>;
}
