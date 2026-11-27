"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Panel } from "../components/ui/page-header";
import Icon from "../components/ui/icon";
import StatusLabel from "../components/ui/status";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import ScheduleOverview from "../components/schedule-overview";
import TaskRemindersOverview from "../components/task-reminders-overview";
import LearningUpdatesOverview from "../components/learning-updates-overview";

function primaryAction(row: OverviewTask): { href: string; label: string } {
  const href = `/research/${row.task_id}`;
  if (row.pending_action === "review_questions") return { href: `${href}/plan`, label: "补充准备信息" };
  if (row.pending_action === "questions") return { href, label: "补充准备信息" };
  if (row.pending_action === "confirmation") return { href: `${href}/plan`, label: "确认任务方案" };
  if (row.report_available && (row.status === "succeeded" || row.status === "partial")) {
    return { href: `${href}/report`, label: "查看准备成果" };
  }
  if (["failed", "cancelled", "paused", "reconciling", "retry_wait"].includes(row.status)) {
    return { href: `${href}/recovery`, label: "查看中断原因" };
  }
  return { href, label: "查看任务进展" };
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
  const [overview, setOverview] = useState<Awaited<ReturnType<typeof fetchTaskOverview>> | null>(null);
  const [error, setError] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchTaskOverview(controller.signal)
      .then((value) => { if (!controller.signal.aborted) setOverview(value); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [refresh]);

  const current = overview?.current;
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

      {error ? <ErrorNotice title="暂时无法读取准备任务" actions={
        <button className="btn btn-secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</button>
      }>请检查连接后重试。</ErrorNotice> : !overview ?
        <Panel title="准备任务"><LoadingRegion label="正在读取准备任务…" /></Panel> : !current ?
        <section className="panel overview-current-task" aria-labelledby="overview-empty-heading">
          <div className="panel-head">
            <h2 className="panel-title" id="overview-empty-heading">当前准备任务</h2>
          </div>
          <div className="overview-current-body">
            <div className="overview-current-copy">
              <h3>还没有准备任务</h3>
              <p className="tiny muted">选择一个目标岗位，开始整理这次面试的准备内容。</p>
            </div>
            <Link className="btn btn-secondary" href="/roles">查看目标岗位<Icon name="chevron" size={14} /></Link>
          </div>
        </section> : null}

      {current ? (
        <section className="panel overview-current-task" aria-labelledby="overview-current-heading">
          <div className="panel-head">
            <h2 className="panel-title" id="overview-current-heading">当前准备任务</h2>
            <Link className="section-link" href="/research/history">全部准备任务 <Icon name="chevron" size={13} /></Link>
          </div>
          <div className="overview-current-body">
            <div className="overview-current-copy">
              <h3>{current.goal}</h3>
              <div className="hero-meta">
                <StatusLabel value={current.pending_action === "confirmation" ? "pending_confirmation" : current.status} />
                <span className="tiny muted">最近更新 {when(current.updated_at)}</span>
              </div>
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

        <div className="overview-followup-column">
          <Panel title="待你确认" headAction={<Link className="section-link" href="/research/history">查看准备任务 <Icon name="chevron" size={13} /></Link>}>
            {overview?.waiting.length ? (
              <ul className="decision-list">
                {overview.waiting.map((row) => (
                  <li key={row.task_id} className="decision-item">
                    <span className="decision-mark" aria-hidden="true"><Icon name="file" size={16} /></span>
                    <span className="decision-copy">
                      <strong>{row.goal}</strong>
                      <small>{row.pending_action === "confirmation" ? "任务方案等待你确认" : "准备任务需要你补充信息"}</small>
                    </span>
                    <Link className="btn btn-primary btn-sm" href={primaryAction(row).href}>去处理</Link>
                  </li>
                ))}
              </ul>
            ) : overview ? <p className="panel-empty">当前没有待确认事项</p> : null}
          </Panel>

          <Panel title="已生成成果" headAction={<Link className="section-link" href="/results">查看我的成果 <Icon name="chevron" size={13} /></Link>}>
            {overview?.results.length ? (
              <ul className="decision-list">
                {overview.results.map((row) => (
                  <li key={row.task_id} className="decision-item">
                    <span className="decision-mark" aria-hidden="true"><Icon name="file" size={16} /></span>
                    <span className="decision-copy"><strong>{row.goal}</strong><small>最近更新 {when(row.updated_at)}</small></span>
                    <Link className="btn btn-secondary btn-sm" href={`/research/${row.task_id}/report`}>查看成果</Link>
                  </li>
                ))}
              </ul>
            ) : overview ? <p className="panel-empty">还没有已生成的准备成果</p> : null}
          </Panel>
        </div>
      </div>
    </div>
  );
}
