"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Panel } from "../components/ui/page-header";
import Icon from "../components/ui/icon";
import StatusLabel from "../components/ui/status";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { rowGoal, rowStatusValue, useTrackedTasks, type TrackedRow } from "../components/research/use-tracked-tasks";
import { readLedger, type LedgerEntry } from "../lib/task-ledger";
import { readSessionProfilePlanId, readSessionTaskId } from "../lib/task-session";
import ScheduleOverview from "../components/schedule-overview";
import TaskRemindersOverview from "../components/task-reminders-overview";
import LearningUpdatesOverview from "../components/learning-updates-overview";

function primaryAction(row: TrackedRow): { href: string; label: string } {
  const status = rowStatusValue(row);
  if (row.plan?.snapshot.plan.status === "pending_confirmation") return { href: `/research/${row.entry.taskId}/plan`, label: "确认任务方案" };
  if (status === "succeeded" || status === "partial") return { href: `/research/${row.entry.taskId}/report`, label: "查看准备成果" };
  if (status === "waiting_user") return { href: `/research/${row.entry.taskId}`, label: "补充准备信息" };
  if (status === "failed" || status === "cancelled" || status === "paused" || status === "reconciling") {
    return { href: `/research/${row.entry.taskId}/recovery`, label: "查看中断原因" };
  }
  return { href: `/research/${row.entry.taskId}`, label: "查看任务进展" };
}

function sessionEntries(): LedgerEntry[] {
  const stamp = new Date().toISOString();
  const entries: LedgerEntry[] = [];
  const planId = readSessionProfilePlanId();
  const taskId = readSessionTaskId();
  if (planId) entries.push({ taskId: planId, kind: "plan", goal: null, firstSeenAt: stamp, lastOpenedAt: stamp });
  if (taskId) entries.push({ taskId, kind: "task", goal: null, firstSeenAt: stamp, lastOpenedAt: stamp });
  return entries;
}

function when(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const journey = [
  { label: "个人背景", href: "/profile", icon: "person" },
  { label: "目标岗位", href: "/roles", icon: "briefcase" },
  { label: "岗位匹配", href: "/roles?view=saved", icon: "briefcase" },
  { label: "学习资料", href: "/sources", icon: "file" },
  { label: "准备计划", href: "/preparation", icon: "clock" },
];

export default function OverviewPage() {
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const { rows, loading, reload } = useTrackedTasks(8);

  useEffect(() => {
    const ledger = readLedger();
    const known = new Set(ledger.map((item) => item.taskId));
    const merged = [...sessionEntries().filter((item) => !known.has(item.taskId)), ...ledger];
    setEntries(merged);
    void reload(merged);
  }, [reload]);

  const current = rows.find((row) => {
    const status = rowStatusValue(row);
    return status !== "succeeded" && status !== "partial" && status !== "cancelled" && status !== "rejected";
  }) ?? rows[0] ?? null;
  const waiting = useMemo(
    () => rows.filter((row) => rowStatusValue(row) === "waiting_user" || row.plan?.snapshot.plan.status === "pending_confirmation"),
    [rows],
  );
  const completed = useMemo(
    () => rows.filter((row) => rowStatusValue(row) === "succeeded" || rowStatusValue(row) === "partial"),
    [rows],
  );
  const action = current ? primaryAction(current) : null;

  return (
    <div className="overview-workspace">
      <header className="page-head overview-page-head">
        <div>
          <h1 className="page-title">工作台</h1>
          <p className="page-subtitle">查看正在推进的面试准备，并安排下一步行动。</p>
        </div>
        <div className="page-actions">
          <Link className="btn btn-primary" href="/research/new">新建准备</Link>
        </div>
      </header>

      <nav className="overview-journey" aria-label="面试准备流程">
        {journey.map((step, index) => (
          <div className="overview-journey-step" key={step.label}>
            <Link href={step.href}>
              <span className="overview-journey-icon"><Icon name={step.icon} size={19} /></span>
              <span>{step.label}</span>
            </Link>
            {index < journey.length - 1 ? <Icon className="overview-journey-arrow" name="chevron" size={16} /> : null}
          </div>
        ))}
      </nav>

      {entries === null || (loading && !rows.length) ? (
        <Panel title="准备任务"><LoadingRegion label="正在读取准备任务…" /></Panel>
      ) : null}

      {entries !== null && !rows.length && !loading ? (
        <section className="overview-empty" aria-label="开始面试准备">
          <p>还没有准备任务</p>
        </section>
      ) : null}

      {current ? (
        <section className="panel overview-current-task" aria-labelledby="overview-current-heading">
          <div className="panel-head">
            <h2 className="panel-title" id="overview-current-heading">当前准备任务</h2>
            <Link className="section-link" href="/research/history">全部准备任务 <Icon name="chevron" size={13} /></Link>
          </div>
          <div className="overview-current-body">
            <div className="overview-current-copy">
              <h3>{rowGoal(current)}</h3>
              <div className="hero-meta">
                {rowStatusValue(current)
                  ? <StatusLabel value={rowStatusValue(current)!} />
                  : <StatusLabel label={current.message ?? "状态未知"} tone="gray" />}
                <span className="tiny muted">最近打开 {when(current.entry.lastOpenedAt)}</span>
              </div>
              {current.phase === "error" ? <ErrorNotice title="暂时无法读取任务状态">{current.message}</ErrorNotice> : null}
              {current.phase === "missing" ? <ErrorNotice title="找不到对应的服务端任务">{current.message}</ErrorNotice> : null}
            </div>
            {action ? <Link className="btn btn-secondary" href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link> : null}
          </div>
        </section>
      ) : null}

      <TaskRemindersOverview />
      <LearningUpdatesOverview />

      <div className="overview-workspace-grid">
        <Panel title="接下来准备安排" headAction={<Link className="section-link" href="/preparation">查看准备计划 <Icon name="chevron" size={13} /></Link>}>
          <ScheduleOverview />
        </Panel>

        <Panel title="待你确认" headAction={<Link className="section-link" href="/research/history">查看准备任务 <Icon name="chevron" size={13} /></Link>}>
          {waiting.length ? (
            <ul className="decision-list">
              {waiting.map((row) => (
                <li key={row.entry.taskId} className="decision-item">
                  <span className="decision-mark" aria-hidden="true"><Icon name="file" size={16} /></span>
                  <span className="decision-copy">
                    <strong>{rowGoal(row)}</strong>
                    <small>{row.plan?.snapshot.plan.status === "pending_confirmation" ? "任务方案等待你确认" : "准备任务需要你补充信息"}</small>
                  </span>
                  <Link className="btn btn-primary btn-sm" href={row.plan ? `/research/${row.entry.taskId}/plan` : `/research/${row.entry.taskId}`}>去处理</Link>
                </li>
              ))}
            </ul>
          ) : <p className="panel-empty">当前没有待确认事项</p>}
        </Panel>

        <Panel title="已生成成果" headAction={<Link className="section-link" href="/results">查看我的成果 <Icon name="chevron" size={13} /></Link>}>
          {completed.length ? (
            <ul className="decision-list">
              {completed.slice(0, 3).map((row) => (
                <li key={row.entry.taskId} className="decision-item">
                  <span className="decision-mark" aria-hidden="true"><Icon name="file" size={16} /></span>
                  <span className="decision-copy"><strong>{rowGoal(row)}</strong><small>最近打开 {when(row.entry.lastOpenedAt)}</small></span>
                  <Link className="btn btn-secondary btn-sm" href={`/research/${row.entry.taskId}/report`}>查看成果</Link>
                </li>
              ))}
            </ul>
          ) : <p className="panel-empty">还没有已生成的准备成果</p>}
        </Panel>
      </div>
    </div>
  );
}
