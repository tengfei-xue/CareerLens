"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, ArrowUpRight, Check, ChevronDown, Clock, Target, X } from "lucide-react";
import { Button } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { cn } from "../ui/lib/utils";
import {
  changeScheduleItem,
  type Schedule,
  type ScheduleItem,
} from "../../lib/preparation-schedule-api";
import { practiceDetail, practiceLine } from "../../lib/practice-label";
import { homeBacklog, withItemStatus, type HomeToday } from "../../lib/home-workspace";
import { BTN_GHOST, ICON, SURFACE_CARD } from "./home-surface";

type Mutation = "complete" | "skip" | "reopen";
type Toast = { key: number; message: string; undo: { itemId: string; label: string } | null };

/* 副信息压成一行纯文本：只说耗时和这条练习的来历，不堆灰底胶囊。 */
function itemMeta(item: ScheduleItem): string {
  return `${item.estimated_minutes} 分钟 · ${item.origin === "report" ? "报告建议" : item.origin === "requirement" ? "岗位要求" : "自己添加"}`;
}

/* 一条练习：左侧快速勾选圈，中间左栏是行动句、副信息和可展开的要点，右侧是固定在首行高度的两个操作。
   要点默认收起，展开时只在左栏内撑高，右栏不跟着下坠，也不会被挤成窄中列。 */
function PracticeRow({
  item,
  busy,
  busyAction,
  disabled,
  onRun,
}: {
  item: ScheduleItem;
  busy: boolean;
  busyAction: Mutation | null;
  disabled: boolean;
  onRun: (itemId: string, action: Mutation) => void;
}) {
  const [open, setOpen] = useState(false);
  const resolved = item.status === "completed" || item.status === "skipped";
  const detail = practiceDetail(item);
  const line = practiceLine(item);
  /* 展开后逐条编号：行动句之外的每一条补充各占一行，不挤成一整段纯文本。 */
  const points = detail.split("\n").map((text) => text.trim()).filter(Boolean);
  const hasPoints = Boolean(points.length || item.source_task_id);
  const panelId = `home-practice-points-${item.id}`;
  const completed = item.status === "completed";
  return (
    <li className="flex items-start gap-3.5 [&+&]:border-t [&+&]:border-slate-900/[0.05]">
      {/* 快速勾选圈：点它等同于点「完成」，已完成时再点一次是撤销。 */}
      <button
        type="button"
        disabled={disabled}
        onClick={() => onRun(item.id, completed ? "reopen" : "complete")}
        aria-label={completed ? `重新打开：${line}` : `完成：${line}`}
        className={cn(
          "mt-0.5 grid size-5 shrink-0 cursor-pointer place-items-center rounded-full border transition-colors disabled:cursor-not-allowed",
          completed
            ? "border-emerald-500 bg-emerald-500 text-white"
            : item.status === "skipped"
              ? "border-dashed border-slate-300 bg-transparent text-transparent"
              : "border-slate-300 bg-transparent text-transparent hover:border-[#0066ff] hover:bg-blue-50",
        )}
      >
        <Check className="size-3" />
      </button>

      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <p
              className={cn(
                "m-0 line-clamp-1 text-[14.5px] leading-snug font-medium",
                completed ? "text-slate-400 line-through" : resolved ? "text-slate-400" : "text-slate-900",
              )}
              title={line}
            >
              {line}
            </p>
            <div className="mt-1.5 flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-slate-500">
              <span className="inline-flex items-center gap-1 tabular-nums">
                <Clock className="size-3 text-slate-400" />
                {itemMeta(item)}
              </span>
              {completed ? (
                <span className="font-medium text-emerald-600">已完成</span>
              ) : item.status === "skipped" ? (
                <span className="font-medium text-slate-400">已跳过</span>
              ) : null}
              {hasPoints ? (
                <button
                  type="button"
                  aria-expanded={open}
                  aria-controls={panelId}
                  onClick={() => setOpen((value) => !value)}
                  className="inline-flex cursor-pointer items-center gap-0.5 font-medium text-[#0066ff] transition-colors hover:text-[#0052cc]"
                >
                  要点
                  <ChevronDown className={cn("size-3.5 transition-transform duration-200", open && "rotate-180")} />
                </button>
              ) : null}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
            {resolved ? (
              <button
                type="button"
                disabled={disabled}
                onClick={() => onRun(item.id, "reopen")}
                aria-label={`重新打开：${line}`}
                className="inline-flex h-[30px] cursor-pointer items-center rounded-md px-2.5 text-[12px] font-medium text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-800 disabled:cursor-not-allowed"
              >
                {busy ? "处理中…" : "重新打开"}
              </button>
            ) : (
              <>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => onRun(item.id, "complete")}
                  aria-label={`完成：${line}`}
                  className={`${BTN_GHOST} h-[30px] cursor-pointer px-2.5 text-[12px] font-medium hover:text-emerald-700 disabled:cursor-not-allowed`}
                >
                  {busy && busyAction === "complete" ? (
                    <span className="size-3 animate-spin rounded-full border-2 border-current border-r-transparent" aria-hidden="true" />
                  ) : (
                    <Check className="size-3.5 text-emerald-600" />
                  )}
                  {busy && busyAction === "complete" ? "处理中…" : "完成"}
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => onRun(item.id, "skip")}
                  aria-label={`跳过：${line}`}
                  /* 「跳过」是弱化操作：给灰字，不与「完成」争强调色。 */
                  className="inline-flex h-[30px] cursor-pointer items-center rounded-md px-2 text-[12px] font-medium text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed"
                >
                  {busy && busyAction === "skip" ? "处理中…" : "跳过"}
                </button>
              </>
            )}
          </div>
        </div>

        {/* 收起时高度为 0 并裁掉溢出，展开时在左栏内撑满整行宽度。 */}
        <div
          id={panelId}
          aria-hidden={!open}
          className={cn(
            "grid transition-[grid-template-rows] duration-[220ms] ease-[cubic-bezier(0.2,0,0,1)]",
            open ? "grid-rows-[1fr]" : "grid-rows-[0fr]",
          )}
        >
          <div className="overflow-hidden">
            {hasPoints ? (
              <div className="mt-3 space-y-2 rounded-xl bg-[#f8fafc] p-3.5 text-[12.5px] leading-relaxed text-slate-600 ring-1 ring-slate-900/[0.06]">
                {points.map((point, index) => (
                  <div key={index} className="flex items-start gap-2">
                    <span
                      aria-hidden="true"
                      className="mt-0.5 grid size-4 shrink-0 place-items-center rounded bg-white text-[10.5px] font-semibold text-slate-500 ring-1 ring-slate-900/[0.08]"
                    >
                      {index + 1}
                    </span>
                    <span className="min-w-0 [overflow-wrap:anywhere]">{point}</span>
                  </div>
                ))}
                {item.source_task_id ? (
                  <div className="flex items-center justify-between gap-3 border-t border-slate-900/[0.05] pt-2">
                    {/* 只写这条练习真实带得出来的来源；没有关联岗位信息就不写，不拿示例文案充数。 */}
                    <span className="min-w-0 truncate text-[11.5px] text-slate-400">
                      {item.origin === "report" ? "来源：报告建议" : item.origin === "requirement" ? "来源：岗位要求" : "来源：自己添加"}
                    </span>
                    <Link
                      className="inline-flex items-center gap-1 text-[12px] font-medium text-[#0066ff] no-underline hover:text-[#0052cc]"
                      href="/results"
                    >
                      查看原报告
                      <ArrowUpRight className="size-3" />
                    </Link>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </li>
  );
}

function UndoToast({ toast, onUndo, onDismiss }: { toast: Toast; onUndo: (itemId: string) => void; onDismiss: () => void }) {
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused) return;
    const timer = window.setTimeout(onDismiss, 10000);
    return () => window.clearTimeout(timer);
  }, [paused, onDismiss, toast.key]);
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-6 z-40 flex justify-center px-5">
      {/* 浮在内容之上，才用浮层阴影；指针和键盘停在上面时不自动消失。 */}
      <div
        className="pointer-events-auto flex max-w-full items-center gap-4 rounded-xl bg-slate-900 px-4 py-2.5 text-[12.5px] text-white shadow-[0_12px_32px_rgba(15,23,42,0.28)] ring-1 ring-white/10"
        onMouseEnter={() => setPaused(true)}
        onMouseLeave={() => setPaused(false)}
        onFocus={() => setPaused(true)}
        onBlur={() => setPaused(false)}
      >
        <p className="m-0 min-w-0 text-13 text-white">{toast.message}</p>
        {toast.undo ? (
          <button
            type="button"
            className="inline-flex min-h-7 flex-none cursor-pointer items-center rounded-md bg-white/15 px-2 text-13 font-medium text-white transition-colors hover:bg-white/25"
            onClick={() => toast.undo && onUndo(toast.undo.itemId)}
          >
            {toast.undo.label}
          </button>
        ) : null}
        <button
          type="button"
          aria-label="关闭提示"
          className="inline-flex size-7 flex-none cursor-pointer items-center justify-center rounded-md text-white/60 transition-colors hover:bg-white/15 hover:text-white"
          onClick={onDismiss}
        >
          <X className="size-3.5" />
        </button>
      </div>
    </div>
  );
}

/* 「今天的练习」：每项只有完成和跳过两个明确动作，都调用真实接口。
   界面先按预期结果更新，接口失败时整体回滚并说明失败，不假装成功。 */
export default function HomeTodayPractice({
  schedule,
  today,
  loading,
  failed,
  onRetry,
  onSchedule,
}: {
  schedule: Schedule | null;
  today: HomeToday | null;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  onSchedule: (next: Schedule) => void;
}) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<Mutation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const mutating = useRef(false);
  // 撤销必须基于此刻的最新计划：第一次请求可能已经让 revision 前进，
  // 拿着点击时的旧快照去撤销会被后端判为冲突，并把界面退回旧状态。
  const scheduleRef = useRef<Schedule | null>(schedule);
  useEffect(() => { scheduleRef.current = schedule; });
  const dismiss = useCallback(() => setToast(null), []);

  async function run(itemId: string, action: Mutation) {
    const current = scheduleRef.current;
    if (!current || mutating.current) return;
    mutating.current = true;
    const snapshot = current;
    setBusyId(itemId);
    setBusyAction(action);
    setError(null);
    setToast(null);
    onSchedule(withItemStatus(snapshot, itemId, action === "complete" ? "completed" : action === "skip" ? "skipped" : "accepted"));
    try {
      onSchedule(await changeScheduleItem(snapshot.revision, itemId, action));
      if (action === "reopen") {
        setToast({ key: Date.now(), message: "已撤销，练习重新打开。", undo: null });
      } else {
        const message = action === "complete" ? "已记为完成。" : "已跳过。";
        setToast({ key: Date.now(), message, undo: { itemId, label: action === "complete" ? "重新打开" : "撤销" } });
      }
    } catch (cause) {
      // 界面已经按预期结果改过，这里必须退回调用前的状态。
      onSchedule(snapshot);
      setError(cause instanceof Error && cause.message ? cause.message : "这次操作没有保存成功，请重新读取后再试。");
    } finally {
      mutating.current = false;
      setBusyId(null);
      setBusyAction(null);
    }
  }

  const items = today?.items ?? [];
  const pending = today?.pending ?? 0;
  const backlog = schedule ? homeBacklog(schedule) : 0;
  return (
    <section aria-labelledby="home-today-title" className={`${SURFACE_CARD} min-w-0 overflow-hidden`}>
      <div className="flex items-center justify-between gap-3 border-b border-slate-900/[0.06] px-5 py-3.5">
        <h2 id="home-today-title" className="flex min-w-0 items-center gap-2 text-[14px] font-semibold tracking-tight text-slate-900">
          <Target className={`${ICON} text-slate-500`} />
          今天的练习
          {pending > 0 ? (
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600 tabular-nums">
              {pending} 项待办
            </span>
          ) : items.length ? (
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600 tabular-nums">
              已处理 {items.length} 项
            </span>
          ) : null}
        </h2>
        <Link
          className="inline-flex shrink-0 items-center gap-1 text-[12.5px] font-medium text-slate-500 no-underline transition-colors hover:text-[#0066ff]"
          href="/preparation"
        >
          全部练习
          <ArrowRight className="size-3.5" />
        </Link>
      </div>

      {items.length ? (
        <ul className="m-0 list-none space-y-5 p-5">
          {items.map((item) => (
            <PracticeRow
              key={item.id}
              item={item}
              busy={busyId === item.id}
              busyAction={busyAction}
              disabled={busyId !== null}
              onRun={(itemId, action) => void run(itemId, action)}
            />
          ))}
        </ul>
      ) : null}

      {!items.length && !loading && !failed && schedule ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 p-5">
          <p className="m-0 text-[13px] text-slate-600">
            {backlog
              ? `今天还没有排定练习，另有 ${backlog} 项等着安排时间。`
              : "今天还没有排定练习。可以从报告里挑一项建议排进来。"}
          </p>
          <Link
            className="inline-flex items-center gap-1 text-[12.5px] font-medium text-[#0066ff] no-underline transition-colors hover:text-[#0052cc]"
            href="/preparation"
          >
            去安排练习
            <ArrowRight className="size-3.5" />
          </Link>
        </div>
      ) : null}

      {!items.length && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取今天的练习" className="grid gap-2.5 p-5">
          <Skeleton className="h-3.5 w-[30%]" />
          <Skeleton className="h-4 w-[64%]" />
          <Skeleton className="h-3.5 w-[42%]" />
        </div>
      ) : null}

      {!items.length && !loading && failed ? (
        <div className="px-5 pb-2">
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
            今天的练习没有读取成功。
          </ErrorNotice>
        </div>
      ) : null}

      {/* 一条已读到的计划里，操作失败只影响被点的那一项：列出失败原因并提供重读。 */}
      {error ? (
        <div className="px-5 pb-2">
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取安排</Button>}>
            {error}
          </ErrorNotice>
        </div>
      ) : null}

      {toast ? <UndoToast toast={toast} onUndo={(itemId) => void run(itemId, "reopen")} onDismiss={dismiss} /> : null}
    </section>
  );
}
