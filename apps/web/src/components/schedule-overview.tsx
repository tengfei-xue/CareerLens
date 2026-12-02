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

  return <div className="[&_p]:leading-[1.7]">
    <div className="flex gap-5 border-b border-line mb-4 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" role="tablist" aria-label="准备安排时间范围" onKeyDown={(event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? "today" : event.key === "End" ? "week" : tab === "today" ? "week" : "today";
      setTab(next); event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next === "today" ? 0 : 1]?.focus();
    }}>{[["today", "今天"], ["week", "本周"]].map(([value, label]) => <button key={value} id={`overview-schedule-${value}`} className={`inline-flex items-center gap-1 min-h-(--control-h) px-1 -mb-px border-0 border-b-2 border-b-transparent bg-transparent text-ink-muted text-12 whitespace-nowrap cursor-pointer hover:text-ink no-underline${tab === value ? " text-action border-action font-semibold" : ""}`} role="tab" tabIndex={tab === value ? 0 : -1} aria-selected={tab === value} aria-controls="overview-schedule-actions" onClick={() => setTab(value!)}>{label}</button>)}</div>
    {error ? <p role="alert">{error} <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" onClick={() => setRetry((value) => value + 1)}>重新读取安排</button></p> : null}
    {notice ? <p className="text-12 text-ink-muted" role="status">{notice}</p> : null}
    {!schedule && !error ? <LoadingRegion label="正在读取准备安排…" /> : null}
    {schedule ? <div id="overview-schedule-actions" role="tabpanel" aria-labelledby={`overview-schedule-${tab}`}>
      <p className="text-12 text-ink-muted">{schedule.availability ? `每周 ${schedule.availability.weekly_minutes} 分钟 · 每天最多 ${schedule.availability.daily_minutes} 分钟` : "还未设置可投入时间"}<br />{schedule.today} · {schedule.timezone}{error ? " · 以下为上次读取的安排" : ""}</p>
      {visible.length ? <><ul className="list-none my-4 p-0">{visible.slice(0, 4).map((item) => <li key={item.id} className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-2 gap-y-1 border-b border-line-quiet py-3 [&_.text-12]:col-start-2">
        <span className={`inline-flex items-center gap-1 py-1 px-2 rounded-tag text-12 font-semibold leading-snug whitespace-nowrap before:content-[''] before:w-1.5 before:h-1.5 before:rounded-full before:bg-current ${item.status === "completed" ? "bg-success-tint text-success" : "bg-neutral-tint text-neutral"}`}>{statusLabels[item.status]}</span>
        <Link href={`/preparation?view=${tab}`} className="text-14 leading-[1.65] [overflow-wrap:anywhere]">{item.title}</Link>
        <span className="text-12 text-ink-muted">{tab === "week" ? `${item.scheduled_date?.slice(5)} · ` : ""}{item.estimated_minutes} 分钟</span>
        {!["completed", "skipped"].includes(item.status) ? <div className="col-start-2 flex flex-wrap gap-3">
          <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" type="button" disabled={busy} aria-label={`记录完成：${item.title}`} onClick={() => { setFinishing(item); setCompletionNote(""); }}>完成</button>
          <button className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" type="button" disabled={busy} aria-label={`跳过：${item.title}`} onClick={() => void recordFeedback(item, "skip")}>跳过</button>
        </div> : null}
      </li>)}</ul><p className="text-12 text-ink-muted">{tab === "today" ? "今天" : "本周"}安排 {minutes} 分钟 · 已完成 {completed} / {visible.length} 项{visible.length > 4 ? " · 更多行动见准备计划" : ""}</p></> : <p className="text-14 text-ink-secondary">{tab === "today" ? "今天" : "本周"}还没有安排。可从成果加入建议，再根据时间安排练习。</p>}
      <div className="flex flex-wrap gap-x-5 gap-y-1 py-1 text-14"><Link className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" href={`/preparation?view=${tab}`}>查看与调整安排</Link>{pending ? <Link className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3" href="/preparation?view=pending">{pending} 项待安排</Link> : null}</div>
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
