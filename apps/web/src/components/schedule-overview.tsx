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

  return <div className="[&_.tabs]:mb-3 [&_p]:leading-[1.7]">
    <div className="tabs" role="tablist" aria-label="准备安排时间范围" onKeyDown={(event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? "today" : event.key === "End" ? "week" : tab === "today" ? "week" : "today";
      setTab(next); event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next === "today" ? 0 : 1]?.focus();
    }}>{[["today", "今天"], ["week", "本周"]].map(([value, label]) => <button key={value} id={`overview-schedule-${value}`} className={`tab${tab === value ? " is-active" : ""}`} role="tab" tabIndex={tab === value ? 0 : -1} aria-selected={tab === value} aria-controls="overview-schedule-actions" onClick={() => setTab(value!)}>{label}</button>)}</div>
    {error ? <p role="alert">{error} <button className="link-action" onClick={() => setRetry((value) => value + 1)}>重新读取安排</button></p> : null}
    {notice ? <p className="tiny muted" role="status">{notice}</p> : null}
    {!schedule && !error ? <LoadingRegion label="正在读取准备安排…" /> : null}
    {schedule ? <div id="overview-schedule-actions" role="tabpanel" aria-labelledby={`overview-schedule-${tab}`}>
      <p className="tiny muted">{schedule.availability ? `每周 ${schedule.availability.weekly_minutes} 分钟 · 每天最多 ${schedule.availability.daily_minutes} 分钟` : "还未设置可投入时间"}<br />{schedule.today} · {schedule.timezone}{error ? " · 以下为上次读取的安排" : ""}</p>
      {visible.length ? <><ul className="list-none my-4 p-0">{visible.slice(0, 4).map((item) => <li key={item.id} className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-2 gap-y-1 border-b border-line-quiet py-3 [&_.tiny]:col-start-2">
        <span className={`state ${item.status === "completed" ? "green" : "gray"}`}>{statusLabels[item.status]}</span>
        <Link href={`/preparation?view=${tab}`} className="text-14 leading-[1.65] [overflow-wrap:anywhere]">{item.title}</Link>
        <span className="tiny muted">{tab === "week" ? `${item.scheduled_date?.slice(5)} · ` : ""}{item.estimated_minutes} 分钟</span>
        {!["completed", "skipped"].includes(item.status) ? <div className="col-start-2 flex flex-wrap gap-3">
          <button className="link-action" type="button" disabled={busy} aria-label={`记录完成：${item.title}`} onClick={() => { setFinishing(item); setCompletionNote(""); }}>完成</button>
          <button className="link-action" type="button" disabled={busy} aria-label={`跳过：${item.title}`} onClick={() => void recordFeedback(item, "skip")}>跳过</button>
        </div> : null}
      </li>)}</ul><p className="tiny muted">{tab === "today" ? "今天" : "本周"}安排 {minutes} 分钟 · 已完成 {completed} / {visible.length} 项{visible.length > 4 ? " · 更多行动见准备计划" : ""}</p></> : <p className="text-14 text-ink-secondary">{tab === "today" ? "今天" : "本周"}还没有安排。可从成果加入建议，再根据时间安排练习。</p>}
      <div className="flex flex-wrap gap-x-5 gap-y-1 py-1 text-14"><Link className="link-action" href={`/preparation?view=${tab}`}>查看与调整安排</Link>{pending ? <Link className="link-action" href="/preparation?view=pending">{pending} 项待安排</Link> : null}</div>
    </div> : null}
    <ConfirmDialog open={!!finishing} title="记录这次练习完成" confirmLabel="确认完成" busy={busy} onClose={() => setFinishing(null)} onConfirm={() => finishing && void recordFeedback(finishing, "complete")}>
      <p>{finishing?.title}</p>
      <label className="field"><span id="overview-completion-note">练习收获或复盘（选填）</span><textarea aria-labelledby="overview-completion-note" className="control" maxLength={1000} value={completionNote} onChange={(event) => setCompletionNote(event.target.value)} /></label>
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
