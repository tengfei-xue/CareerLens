"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  applySchedule,
  changeScheduleItem,
  fetchSchedule,
  previewSchedule,
  scheduleWeek,
  type Schedule,
  type ScheduleItem,
  type SchedulePreview,
} from "../lib/preparation-schedule-api";
import { ConfirmDialog } from "./ui/overlays";
import { LoadingRegion } from "./ui/states";
import { Button } from "./ui/shadcn";
import { segmentedGroupClass, segmentedItemClass } from "./ui/segmented";

const statusLabels = { suggested: "建议", accepted: "已安排", completed: "已完成", skipped: "已跳过" };

function dayLabel(value: string | null): string {
  return value ?? "未安排";
}

export default function ScheduleOverview() {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [tab, setTab] = useState("today");
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);
  const [finishing, setFinishing] = useState<ScheduleItem | null>(null);
  const [completionNote, setCompletionNote] = useState("");
  const [preview, setPreview] = useState<SchedulePreview | null>(null);
  const mutating = useRef(false);

  useEffect(() => {
    let disposed = false;
    let inFlight = false;
    async function refresh() {
      if (disposed || inFlight || busy || finishing || preview || document.visibilityState === "hidden") return;
      inFlight = true;
      try {
        const next = await fetchSchedule();
        if (!disposed) { setSchedule(next); setError(""); }
      } catch {
        if (!disposed) setError("准备安排暂时无法更新，请重新读取。");
      } finally { inFlight = false; }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      disposed = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [retry, busy, finishing, preview]);

  async function recordFeedback(item: ScheduleItem, action: "complete" | "skip") {
    if (!schedule || mutating.current) return;
    mutating.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    setPreview(null);
    try {
      const next = await changeScheduleItem(schedule.revision, item.id, action,
        action === "complete" ? { completion_note: completionNote } : {});
      setSchedule(next);
      setFinishing(null);
      setCompletionNote("");
      setNotice("练习进展已记录。");
      if (next.availability) {
        try {
          const proposed = await previewSchedule(next.revision, next.availability);
          if (proposed.changes.length || proposed.unscheduled.length || proposed.conflicts.length) {
            setPreview(proposed);
          } else {
            setNotice("练习进展已记录，剩余安排无需调整。");
          }
        } catch {
          setError("进展已记录，但暂时无法生成后续安排建议。可前往准备计划重新预览。");
        }
      } else {
        setNotice("练习进展已记录。设置可投入时间后可预览后续安排。");
      }
    } catch {
      setError("无法确认操作是否已保存。请重新读取计划核对后再继续。");
    } finally { mutating.current = false; setBusy(false); }
  }

  async function applyPreview() {
    if (!preview || mutating.current) return;
    mutating.current = true;
    setBusy(true);
    setError("");
    try {
      const next = await applySchedule(preview);
      setSchedule(next);
      setPreview(null);
      setNotice("剩余准备安排已更新。");
    } catch {
      setPreview(null);
      setError("安排未能确认更新。请重新读取计划，核对最新状态后再操作。");
    } finally { mutating.current = false; setBusy(false); }
  }

  const week = schedule ? scheduleWeek(schedule.today) : null;
  const visible = (schedule?.items ?? []).filter((item) => tab === "today"
    ? item.scheduled_date === schedule?.today
    : item.scheduled_date && week && item.scheduled_date >= week.start && item.scheduled_date <= week.end)
    .sort((a, b) => a.scheduled_date!.localeCompare(b.scheduled_date!) || a.priority - b.priority);
  const pending = (schedule?.items ?? []).filter((item) =>
    (!item.scheduled_date || item.scheduled_date < schedule!.today) && !["completed", "skipped"].includes(item.status)).length;
  const minutes = visible.filter((item) => item.status !== "skipped")
    .reduce((sum, item) => sum + item.estimated_minutes, 0);
  const completed = visible.filter((item) => item.status === "completed").length;
  const previewTitles = new Map((preview?.items ?? []).map((item) => [item.id, item.title]));
  const weekDays = (() => {
    if (!schedule || !week) return [];
    const base = new Date(`${week.start}T00:00:00Z`);
    return Array.from({ length: 7 }, (_, index) => {
      const date = new Date(base);
      date.setUTCDate(base.getUTCDate() + index);
      const key = date.toISOString().slice(0, 10);
      const items = (schedule.items ?? []).filter((item) => item.scheduled_date === key && item.status !== "skipped");
      return {
        key,
        label: ["一", "二", "三", "四", "五", "六", "日"][index]!,
        minutes: items.reduce((sum, item) => sum + item.estimated_minutes, 0),
        count: items.length,
        isToday: key === schedule.today,
      };
    });
  })();

  const pendingItems = (schedule?.items ?? []).filter((item) =>
    (!item.scheduled_date || item.scheduled_date < schedule!.today) && !["completed", "skipped"].includes(item.status));
  const weekCount = weekDays.reduce((sum, day) => sum + day.count, 0);
  const weekMinutes = weekDays.reduce((sum, day) => sum + day.minutes, 0);
  const maxDayMinutes = weekDays.reduce((max, day) => Math.max(max, day.minutes), 0);
  return <div className="[&_p]:leading-[1.7]">
    <div className="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <div className={segmentedGroupClass} role="tablist" aria-label="准备安排时间范围" onKeyDown={(event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? "today" : event.key === "End" ? "week" : tab === "today" ? "week" : "today";
      setTab(next); event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next === "today" ? 0 : 1]?.focus();
    }}>{[["today", "今天"], ["week", "本周"]].map(([value, label]) => <button key={value} id={`overview-schedule-${value}`} className={segmentedItemClass(tab === value, "cursor-pointer")} role="tab" tabIndex={tab === value ? 0 : -1} aria-selected={tab === value} aria-controls="overview-schedule-actions" onClick={() => setTab(value!)}>{label}</button>)}</div>
      {pending ? <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary underline underline-offset-3 hover:text-action" href="/preparation?view=pending">{pending} 项待安排</Link> : null}
    </div>
    {error ? <p role="alert">{error} <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" onClick={() => setRetry((value) => value + 1)}>重新读取安排</button></p> : null}
    {notice ? <p className="text-12 text-ink-muted" role="status">{notice}</p> : null}
    {!schedule && !error ? <LoadingRegion label="正在读取准备安排…" /> : null}
    {schedule ? <div id="overview-schedule-actions" role="tabpanel" aria-labelledby={`overview-schedule-${tab}`} className="grid min-w-0">
      <div className="min-w-0">
      {visible.length ? <><ul className="list-none my-4 p-0">{visible.slice(0, 4).map((item) => <li key={item.id} className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-2 gap-y-1 border-b border-line-quiet py-3 [&_.text-12]:col-start-2">
        <span className={`inline-flex items-center gap-1 py-1 px-2 rounded-tag text-12 font-semibold leading-snug whitespace-nowrap before:content-[''] before:w-1.5 before:h-1.5 before:rounded-full before:bg-current ${item.status === "completed" ? "bg-success-tint text-success" : "bg-neutral-tint text-neutral"}`}>{statusLabels[item.status]}</span>
        <Link href={`/preparation?view=${tab}`} className="text-14 leading-[1.65] [overflow-wrap:anywhere]">{item.title}</Link>
        <span className="text-12 text-ink-muted">{tab === "week" ? `${item.scheduled_date?.slice(5)} · ` : ""}{item.estimated_minutes} 分钟</span>
        {!["completed", "skipped"].includes(item.status) ? <div className="col-start-2 flex flex-wrap gap-3">
          <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" type="button" disabled={busy} aria-label={`记录完成：${item.title}`} onClick={() => { setFinishing(item); setCompletionNote(""); }}>完成</button>
          <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" type="button" disabled={busy} aria-label={`跳过：${item.title}`} onClick={() => void recordFeedback(item, "skip")}>跳过</button>
        </div> : null}
      </li>)}</ul><p className="text-12 tabular-nums text-ink-muted">{tab === "today" ? "今天" : "本周"}安排 {minutes} 分钟 · 已完成 {completed} / {visible.length} 项{visible.length > 4 ? " · 更多行动见准备计划" : ""}</p></> : pendingItems.length ? <div className="my-4 border-y border-line-quiet">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-3">
          <p className="m-0 text-13 text-ink-secondary">{tab === "today" ? "今天" : "本周"}还没有排定时间，下面 {pendingItems.length} 项已经写好。</p>
          <Link className="text-12 font-(--weight-control) text-action no-underline hover:underline" href={`/preparation?view=${tab}`}>排进日程</Link>
        </div>
        <ul className="m-0 list-none p-0">
          {pendingItems.slice(0, 4).map((item) => <li key={item.id} className="flex items-baseline justify-between gap-4 border-t border-line-quiet py-2.5">
            <span className="min-w-0 truncate text-14 text-ink">{item.title}</span>
            <span className="flex-none text-12 tabular-nums text-ink-muted">{item.estimated_minutes} 分钟</span>
          </li>)}
        </ul>
        {pendingItems.length > 4 ? <p className="m-0 border-t border-line-quiet py-2.5 text-12 text-ink-muted">另有 {pendingItems.length - 4} 项在准备计划里。</p> : null}
      </div> : <div className="my-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-y border-line-quiet py-3.5">
        <p className="m-0 text-13 text-ink-secondary">{tab === "today" ? "今天" : "本周"}还没有安排。可从成果加入建议，再根据时间安排练习。</p>
        <div className="flex flex-wrap gap-x-5 gap-y-1"><Link className="text-12 font-(--weight-control) text-ink-secondary underline underline-offset-3 hover:text-action" href={`/preparation?view=${tab}`}>查看与调整安排</Link></div>
      </div>}
      {visible.length ? <div className="flex flex-wrap gap-x-5 gap-y-1 py-1"><Link className="text-12 font-(--weight-control) text-ink-secondary underline underline-offset-3 hover:text-action" href={`/preparation?view=${tab}`}>查看与调整安排</Link></div> : null}
      </div>
      {weekCount ? <div className="mt-4 min-w-0 border-t border-line pt-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h3 className="m-0 text-12 font-(--weight-control) text-ink-muted">本周节奏</h3>
          <span className="text-12 tabular-nums text-ink-muted">
            {weekCount ? `${weekCount} 项 · ${weekMinutes} 分钟` : "本周还没有排入行动"}
            {schedule.availability ? ` · 可投入 ${schedule.availability.weekly_minutes} 分钟` : ""}
          </span>
        </div>
        <ol className="m-0 mt-2.5 grid list-none grid-cols-7 gap-x-3 p-0 max-lg:gap-x-2">
          {weekDays.map((day) => <li key={day.key} className="min-w-0">
            <span className={`block text-12 tabular-nums ${day.isToday ? "font-(--weight-section) text-ink" : "text-ink-muted"}`}>{day.key.slice(5).replace("-", "/")} 周{day.label}</span>
            <span className="mt-1.5 block h-1 overflow-hidden rounded-full bg-surface-muted" aria-hidden="true">
              <span className="block h-full rounded-full bg-action" style={{ width: `${maxDayMinutes ? Math.round((day.minutes / maxDayMinutes) * 100) : 0}%` }} />
            </span>
            <span className={`mt-1 block text-12 tabular-nums ${day.minutes ? "text-ink-secondary" : "text-ink-muted"}`}>{day.count ? `${day.minutes} 分钟` : "—"}</span>
          </li>)}
        </ol>
      </div> : null}
    </div> : null}
    <ConfirmDialog open={!!finishing} title="记录这次练习完成" confirmLabel="确认完成" busy={busy} onClose={() => setFinishing(null)} onConfirm={() => finishing && void recordFeedback(finishing, "complete")}>
      <p>{finishing?.title}</p>
      <label className="flex flex-col gap-1 min-w-0"><span id="overview-completion-note">练习收获或复盘（选填）</span><textarea aria-labelledby="overview-completion-note" className="w-full min-w-0 min-h-28 py-2 px-2 rounded-control border border-line-strong bg-paper text-ink text-13 leading-normal resize-y outline-0 focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" maxLength={1000} value={completionNote} onChange={(event) => setCompletionNote(event.target.value)} /></label>
      {error ? <p role="alert">{error}</p> : null}
    </ConfirmDialog>
    <ConfirmDialog open={!!preview} title="剩余准备安排建议" confirmLabel="确认更新安排" cancelLabel="先保留当前安排" busy={busy} onClose={() => setPreview(null)} onConfirm={() => void applyPreview()}>
      <p>练习进展已保存。检查新的日期建议后再决定是否更新；你的已接受和手动调整项目会保留。</p>
      {preview?.changes.length ? <ul>{preview.changes.map((change) => <li key={change.item_id}>{previewTitles.get(change.item_id)}：{dayLabel(change.previous_date)} → {dayLabel(change.proposed_date)}</li>)}</ul> : null}
      {preview?.unscheduled.map((item) => <p key={item.item_id}>{previewTitles.get(item.item_id)}：准备期内暂未排入</p>)}
      {preview?.conflicts.map((item, index) => <p key={`${item.day}-${index}`}>{dayLabel(item.day)}：现有安排超出偏好或可投入时间</p>)}
      {error ? <p role="alert">{error}</p> : null}
    </ConfirmDialog>
  </div>;
}
