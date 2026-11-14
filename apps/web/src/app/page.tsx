"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Panel } from "../components/ui/page-header";
import Icon from "../components/ui/icon";
import StatusLabel from "../components/ui/status";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { rowGoal, rowLink, rowStatusValue, useTrackedTasks, type TrackedRow } from "../components/research/use-tracked-tasks";
import { readLedger, type LedgerEntry } from "../lib/task-ledger";
import { readSessionProfilePlanId, readSessionTaskId } from "../lib/task-session";

function primaryAction(row: TrackedRow): { href: string; label: string } {
  const status = rowStatusValue(row);
  if (row.plan?.snapshot.plan.status === "pending_confirmation") return { href: `/research/${row.entry.taskId}/plan`, label: "审阅并确认计划" };
  if (status === "succeeded" || status === "partial") return { href: `/research/${row.entry.taskId}/report`, label: "阅读报告" };
  if (status === "waiting_user") return { href: `/research/${row.entry.taskId}`, label: "处理待确认事项" };
  if (status === "failed" || status === "cancelled" || status === "paused" || status === "reconciling") {
    return { href: `/research/${row.entry.taskId}/recovery`, label: "查看失败与恢复" };
  }
  return { href: `/research/${row.entry.taskId}`, label: "查看进展" };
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

export default function OverviewPage() {
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const { rows, loading, reload } = useTrackedTasks(6);

  useEffect(() => {
    const ledger = readLedger();
    const known = new Set(ledger.map((item) => item.taskId));
    const merged = [...sessionEntries().filter((item) => !known.has(item.taskId)), ...ledger];
    setEntries(merged);
    if (merged.length) void reload(merged);
    else void reload([]);
  }, [reload]);

  const current = rows[0] ?? null;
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
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">工作台总览</h1>
          <p className="page-subtitle">在这里，查看你的研究进展与待办事项</p>
        </div>
        <div className="page-actions">
          <Link className="btn btn-primary" href="/research/new">新建研究</Link>
        </div>
      </div>

      {entries === null || (loading && !rows.length) ? (
        <Panel title="当前研究"><LoadingRegion label="正在读取最近的研究…" /></Panel>
      ) : null}

      {entries !== null && !rows.length && !loading ? (
        <Panel title="当前研究">
          <div className="empty-hero">
            <span className="status-tile" aria-hidden="true">CR</span>
            <div>
              <h2 className="empty-hero-title">还没有开始的研究</h2>
              <p className="empty-hero-copy">先填写背景事实和目标岗位原文，确认研究计划后再从公开资料里检索证据。</p>
              <Link className="btn btn-primary" href="/research/new">新建研究</Link>
            </div>
          </div>
        </Panel>
      ) : null}

      {current ? (
        <section className="panel hero-task" aria-labelledby="current-research-heading">
          <div className="hero-task-head">
            <h2 className="section-title" id="current-research-heading">当前研究</h2>
          </div>
          <div className="hero-body">
            <div className="hero-main">
              <div className="hero-title-row">
                <span className="status-tile" aria-hidden="true">研</span>
                <div>
                  <h3 className="hero-goal">{rowGoal(current)}</h3>
                  <div className="hero-meta">
                    {rowStatusValue(current)
                      ? <StatusLabel value={rowStatusValue(current)!} />
                      : <StatusLabel label={current.message ?? "状态未知"} tone="gray" />}
                    <span className="tiny muted">最近打开 {when(current.entry.lastOpenedAt)}</span>
                  </div>
                </div>
              </div>
              {action ? (
                <div className="hero-next">
                  <span className="hero-next-label">下一步：</span>
                  <Link className="btn btn-secondary" href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link>
                </div>
              ) : null}
              {current.phase === "error" ? (
                <ErrorNotice title="服务端暂时无法读取这项研究">{current.message}</ErrorNotice>
              ) : null}
              {current.phase === "missing" ? (
                <ErrorNotice title="服务端没有这项任务">{current.message}</ErrorNotice>
              ) : null}
            </div>
            <div className="hero-art" aria-hidden="true">
              <span className="hero-art-blob" />
              <span className="hero-art-sheet" />
              <span className="hero-art-sheet-back" />
            </div>
          </div>
        </section>
      ) : null}

      <div className="overview-grid">
        <Panel
          title="待用户决策"
          headAction={<Link className="section-link" href="/research/history">查看全部 <Icon name="chevron" size={13} /></Link>}
        >
          {waiting.length ? (
            <ul className="decision-list">
              {waiting.map((row) => (
                <li key={row.entry.taskId} className="decision-item">
                  <span className="decision-mark" aria-hidden="true"><Icon name="file" size={16} /></span>
                  <span className="decision-copy">
                    <strong>{rowGoal(row)}</strong>
                    <small>
                      {row.plan?.snapshot.plan.status === "pending_confirmation"
                        ? "研究计划等待你确认，确认后才会执行"
                        : "服务端状态为等待用户介入"}
                    </small>
                  </span>
                  <Link className="btn btn-primary btn-sm" href={row.plan ? `/research/${row.entry.taskId}/plan` : `/research/${row.entry.taskId}`}>
                    去查看
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="panel-empty">当前没有等待你决策的事项</p>
          )}
        </Panel>

        <Panel
          title="最近完成"
          headAction={<Link className="section-link" href="/research/history">查看全部 <Icon name="chevron" size={13} /></Link>}
        >
          {completed.length ? (
            <ul className="decision-list">
              {completed.slice(0, 3).map((row) => (
                <li key={row.entry.taskId} className="decision-item">
                  <span className="decision-mark" aria-hidden="true"><Icon name="file" size={16} /></span>
                  <span className="decision-copy">
                    <strong>{rowGoal(row)}</strong>
                    <small>{when(row.entry.lastOpenedAt)}</small>
                  </span>
                  <Link className="btn btn-secondary btn-sm" href={rowLink(row)}>已完成</Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="panel-empty">还没有已完成的研究</p>
          )}
        </Panel>
      </div>
    </>
  );
}
