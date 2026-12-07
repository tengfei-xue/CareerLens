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
import Icon from "./ui/icon";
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
        if (!disposed) setError("准备安排未能更新，请重新读取。");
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
          setError("进展已记录，但未能生成后续安排建议。可前往准备计划重新预览。");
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
  return <div className="min-w-0 [&_p]:leading-[1.7]">
    <div className="flex min-w-0 items-center justify-between gap-4 pb-1 pt-1">
      <div className={segmentedGroupClass} role="tablist" aria-label="准备安排时间范围" onKeyDown={(event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? "today" : event.key === "End" ? "week" : tab === "today" ? "week" : "today";
      setTab(next); event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next === "today" ? 0 : 1]?.focus();
    }}>{[["today", "今天"], ["week", "本周"]].map(([value, label]) => <button key={value} id={`overview-schedule-${value}`} className={segmentedItemClass(tab === value, "cursor-pointer")} role="tab" tabIndex={tab === value ? 0 : -1} aria-selected={tab === value} aria-controls="overview-schedule-actions" onClick={() => setTab(value!)}>{label}</button>)}</div>
      {pending && !visible.length ? <Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/preparation?view=pending">{pending} 项待安排<Icon name="chevron" size={11} /></Link> : null}
    </div>
    {error ? <p role="alert" className="text-13">{error} <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-13 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" onClick={() => setRetry((value) => value + 1)}>重新读取安排</button></p> : null}
    {notice ? <p className="text-13 text-ink-muted" role="status">{notice}</p> : null}
    {!schedule && !error ? <LoadingRegion label="正在读取准备安排…" /> : null}
    {schedule ? <div id="overview-schedule-actions" role="tabpanel" aria-labelledby={`overview-schedule-${tab}`} className="grid min-w-0">
      <div className="min-w-0">
      {visible.length ? <><ul className="list-none mt-1 mb-0 p-0">{visible.slice(0, 4).map((item) => <li key={item.id} className="flex items-start gap-3.5 border-b border-line-quiet py-3.5 last:border-b-0">
        <span className={`mt-0.5 inline-flex flex-none items-center gap-1.5 py-1 px-2 rounded-tag text-12 font-(--weight-control) leading-snug whitespace-nowrap before:content-[''] before:w-1.5 before:h-1.5 before:rounded-full before:bg-current ${item.status === "completed" ? "bg-success-tint text-success" : "bg-neutral-tint text-neutral"}`}>{statusLabels[item.status]}</span>
        <div className="min-w-0 flex-1">
          <Link href={`/preparation?view=${tab}`} className="block text-14 leading-[1.5] font-(--weight-control) text-ink no-underline hover:text-action [overflow-wrap:anywhere]">{item.title}</Link>
          <p className="m-0 mt-0.5 flex flex-wrap items-center gap-x-2 text-12 leading-[1.6] text-ink-muted">
            {tab === "week" && item.scheduled_date ? <><span className="tabular-nums">{item.scheduled_date.slice(5)}</span><span aria-hidden="true">·</span></> : null}
            <span className="tabular-nums">{item.estimated_minutes} 分钟</span>
            {!["completed", "skipped"].includes(item.status) ? <>
              <span aria-hidden="true">·</span>
              <button className="border-0 bg-none px-0 py-0 min-h-0 text-action text-13 font-(--weight-control) cursor-pointer hover:text-action-hover hover:underline underline-offset-3" type="button" disabled={busy} aria-label={`记录完成：${item.title}`} onClick={() => { setFinishing(item); setCompletionNote(""); }}>完成</button>
              <span aria-hidden="true">·</span>
              <button className="border-0 bg-none px-0 py-0 min-h-0 text-ink-muted text-13 cursor-pointer hover:text-ink hover:underline underline-offset-3" type="button" disabled={busy} aria-label={`跳过：${item.title}`} onClick={() => void recordFeedback(item, "skip")}>跳过</button>
            </> : null}
          </p>
        </div>
      </li>)}</ul></> : pendingItems.length ? <div className="my-3 border-y border-line-quiet">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-3">
          <p className="m-0 text-13 text-ink-secondary">{tab === "today" ? "今天" : "本周"}还没有排定时间，下面 {pendingItems.length} 项已经写好。</p>
          <Link className="text-12 font-(--weight-control) text-action no-underline hover:underline" href="/preparation?view=pending">排进日程</Link>
        </div>
        <ul className="m-0 list-none p-0">
          {pendingItems.slice(0, 4).map((item) => <li key={item.id} className="flex items-baseline justify-between gap-4 border-t border-line-quiet py-2.5">
            <span className="min-w-0 truncate text-14 text-ink">{item.title}</span>
            <span className="flex-none text-12 tabular-nums text-ink-muted">{item.estimated_minutes} 分钟</span>
          </li>)}
        </ul>
        {pendingItems.length > 4 ? <p className="m-0 border-t border-line-quiet py-2.5 text-12 text-ink-muted">其余 {pendingItems.length - 4} 项同样待安排。</p> : null}
      </div> : <div className="my-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-y border-line-quiet py-3.5">
        <p className="m-0 text-13 text-ink-secondary">{tab === "today" ? "今天" : "本周"}还没有安排。可从成果加入建议，再根据时间安排练习。</p>
        <div className="flex flex-wrap gap-x-5 gap-y-1"><Link className="text-12 font-(--weight-control) text-ink-secondary underline underline-offset-3 hover:text-action" href={`/preparation?view=${tab}`}>查看与调整安排</Link></div>
      </div>}
      </div>
      {visible.length && pendingItems.length ? <div className="mt-1 min-w-0 border-t border-line pt-2.5">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h3 className="m-0 text-12 font-(--weight-control) text-ink-secondary">还没排进日程 · {pendingItems.length} 项</h3>
          <Link className="text-12 font-(--weight-control) text-action no-underline hover:underline" href="/preparation?view=pending">排进日程</Link>
        </div>
        <ul className="m-0 mt-1 list-none p-0">
          {pendingItems.slice(0, 3).map((item) => <li key={item.id} className="flex items-baseline justify-between gap-4 py-1.5">
            <span className="min-w-0 truncate text-13 text-ink-secondary">{item.title}</span>
            <span className="flex-none text-12 tabular-nums text-ink-muted">{item.estimated_minutes} 分钟</span>
          </li>)}
        </ul>
      </div> : null}
      {weekCount ? <div className="mt-1 min-w-0 border-t border-line pt-2.5">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
            <h3 className="m-0 text-12 font-(--weight-control) text-ink-secondary">本周节奏</h3>
            <span className="text-12 tabular-nums text-ink-muted">
              {`${weekCount} 项 · ${weekMinutes} 分钟`}
              {schedule.availability ? ` / 可投入 ${schedule.availability.weekly_minutes} 分钟` : ""}
              {visible.length ? ` · 今天已完成 ${completed} / ${visible.length}` : ""}
            </span>
          </div>
          <Link className="text-12 font-(--weight-control) text-action no-underline hover:underline" href={`/preparation?view=${tab}`}>查看与调整</Link>
        </div>
        <ol className="m-0 mt-2 flex min-w-0 list-none items-baseline gap-5 p-0">
          {weekDays.map((day) => <li key={day.key} className="flex min-w-0 items-baseline gap-1.5">
            <span className={`text-12 ${day.isToday ? "font-(--weight-section) text-action" : "text-ink-muted"}`}>{day.isToday ? "今天" : `周${day.label}`}</span>
            <span className={`text-13 tabular-nums ${day.count ? (day.isToday ? "font-(--weight-section) text-action" : "text-ink") : "text-ink-muted"}`}>{day.count ? day.minutes : "—"}</span>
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
      <p className="m-0">练习进展已保存。下面只是日期建议，确认后才会更新；已接受和手动调整的项目会保留。</p>
      {preview ? (
        <dl className="m-0 mt-3 grid grid-cols-3 gap-2 rounded-[10px] bg-surface-muted px-3 py-2.5 text-12">
          <div><dt className="text-ink-muted">调整</dt><dd className="m-0 mt-0.5 text-15 font-(--weight-section) tabular-nums text-ink">{preview.changes.length} 项</dd></div>
          <div><dt className="text-ink-muted">未排入</dt><dd className="m-0 mt-0.5 text-15 font-(--weight-section) tabular-nums text-ink">{preview.unscheduled.length} 项</dd></div>
          <div><dt className="text-ink-muted">超时</dt><dd className="m-0 mt-0.5 text-15 font-(--weight-section) tabular-nums text-ink">{preview.conflicts.length} 天</dd></div>
        </dl>
      ) : null}
      {preview?.changes.length ? (
        <ul className="m-0 mt-3 list-none divide-y divide-line-quiet p-0 text-13">
          {preview.changes.slice(0, 5).map((change) => (
            <li key={change.item_id} className="flex min-w-0 items-baseline justify-between gap-3 py-2">
              <span className="min-w-0 truncate text-ink">{previewTitles.get(change.item_id) ?? "准备项"}</span>
              <span className="flex-none tabular-nums text-ink-muted">{dayLabel(change.previous_date).slice(5)} → {dayLabel(change.proposed_date).slice(5)}</span>
            </li>
          ))}
          {preview.changes.length > 5 ? <li className="py-2 text-12 text-ink-muted">另有 {preview.changes.length - 5} 项同类调整</li> : null}
        </ul>
      ) : null}
      {preview?.unscheduled.length ? (
        <p className="m-0 mt-3 text-12 leading-[1.6] text-ink-muted">
          还有 {preview.unscheduled.length} 项在准备期内排不下，会保留在准备计划里，可单独安排或延后。
        </p>
      ) : null}
      {preview?.conflicts.length ? (
        <p className="m-0 mt-2 text-12 leading-[1.6] text-ink-muted">
          {preview.conflicts.length} 天的现有安排超出偏好或可投入时间，确认后不会覆盖你已接受的项目。
        </p>
      ) : null}
      {error ? <p role="alert" className="m-0 mt-2 text-12 text-danger">{error}</p> : null}
    </ConfirmDialog>
  </div>;
}
