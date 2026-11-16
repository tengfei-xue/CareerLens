"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchSchedule, scheduleWeek, type Schedule } from "../lib/preparation-schedule-api";
import { LoadingRegion } from "./ui/states";

export default function ScheduleOverview() {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("today");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let disposed = false, inFlight = false;
    async function refresh() {
      if (disposed || inFlight || document.visibilityState === "hidden") return;
      inFlight = true;
      try { const next = await fetchSchedule(); if (!disposed) { setSchedule(next); setError(""); } }
      catch { if (!disposed) setError("准备安排暂时无法更新，请重新读取。"); }
      finally { inFlight = false; }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => { disposed = true; window.clearInterval(timer); window.removeEventListener("focus", refresh); document.removeEventListener("visibilitychange", refresh); };
  }, [retry]);

  const week = schedule ? scheduleWeek(schedule.today) : null;
  const visible = (schedule?.items ?? []).filter((item) => tab === "today" ? item.scheduled_date === schedule?.today : item.scheduled_date && week && item.scheduled_date >= week.start && item.scheduled_date <= week.end)
    .sort((a, b) => a.scheduled_date!.localeCompare(b.scheduled_date!) || a.priority - b.priority);
  const pending = (schedule?.items ?? []).filter((item) => (!item.scheduled_date || item.scheduled_date < schedule!.today) && !["completed", "skipped"].includes(item.status)).length;
  const minutes = visible.filter((item) => item.status !== "skipped").reduce((sum, item) => sum + item.estimated_minutes, 0);
  const completed = visible.filter((item) => item.status === "completed").length;

  return <div className="overview-schedule">
    <div className="tabs" role="tablist" aria-label="准备安排时间范围" onKeyDown={(event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? "today" : event.key === "End" ? "week" : tab === "today" ? "week" : "today";
      setTab(next); event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next === "today" ? 0 : 1]?.focus();
    }}>{[["today", "今天"], ["week", "本周"]].map(([value, label]) => <button key={value} id={`overview-schedule-${value}`} className={`tab${tab === value ? " is-active" : ""}`} role="tab" tabIndex={tab === value ? 0 : -1} aria-selected={tab === value} aria-controls="overview-schedule-actions" onClick={() => setTab(value!)}>{label}</button>)}</div>
    {error ? <p role="alert">{error} <button className="link-action" onClick={() => setRetry((value) => value + 1)}>重新读取安排</button></p> : null}
    {!schedule && !error ? <LoadingRegion label="正在读取准备安排…" /> : null}
    {schedule ? <div id="overview-schedule-actions" role="tabpanel" aria-labelledby={`overview-schedule-${tab}`}>
      <p className="tiny muted">{schedule.availability ? `每周 ${schedule.availability.weekly_minutes} 分钟 · 每天最多 ${schedule.availability.daily_minutes} 分钟` : "还未设置可投入时间"}<br />{schedule.today} · {schedule.timezone}{error ? " · 以下为上次读取的安排" : ""}</p>
      {visible.length ? <><ul className="overview-schedule-list">{visible.slice(0, 4).map((item) => <li key={item.id}><span className={`state ${item.status === "completed" ? "green" : "gray"}`}>{({ suggested: "建议", accepted: "已安排", completed: "已完成", skipped: "已跳过" })[item.status]}</span><Link href={`/preparation?view=${tab}`}>{item.title}</Link><span className="tiny muted">{tab === "week" ? `${item.scheduled_date?.slice(5)} · ` : ""}{item.estimated_minutes} 分钟</span></li>)}</ul><p className="tiny muted">{tab === "today" ? "今天" : "本周"}安排 {minutes} 分钟 · 已完成 {completed} / {visible.length} 项{visible.length > 4 ? " · 更多行动见准备计划" : ""}</p></> : <p className="overview-schedule-empty">{tab === "today" ? "今天" : "本周"}还没有安排。可从成果加入建议，再根据时间安排练习。</p>}
      <div className="overview-schedule-links"><Link className="link-action" href={`/preparation?view=${tab}`}>查看与调整安排</Link>{pending ? <Link className="link-action" href="/preparation?view=pending">{pending} 项待安排</Link> : null}</div>
    </div> : null}
  </div>;
}
