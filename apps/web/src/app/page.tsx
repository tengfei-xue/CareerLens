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
import { Button } from "../components/ui/shadcn";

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
    <div className="grid min-w-0 gap-4 *:min-w-0 max-md:gap-3">
      <header className="flex min-w-0 flex-wrap items-start justify-between gap-6 max-md:items-start">
        <div>
          <h1 className="m-0 text-24 leading-[1.3] font-(--weight-title) [overflow-wrap:anywhere] max-md:text-20">工作台</h1>
          <p className="mt-2 mb-0 max-w-[62ch] text-14 leading-normal text-ink-secondary">查看正在推进的面试准备，并安排下一步行动。</p>
        </div>
        <div className="flex shrink-0 gap-2 pt-1">
          <Button asChild><Link href="/research/new">新建准备</Link></Button>
        </div>
      </header>

      {error ? <ErrorNotice title="暂时无法读取准备任务" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请检查连接后重试。</ErrorNotice> : !overview ?
        <Panel title="准备任务"><LoadingRegion label="正在读取准备任务…" /></Panel> : !current ?
        <section className="min-w-0 pb-1" aria-labelledby="overview-empty-heading">
          <h2 className="m-0 text-14 font-(--weight-section) text-ink" id="overview-empty-heading">当前准备任务</h2>
          <div className="max-md:py-6 max-md:px-4 py-10 px-5 rounded-control border border-dashed border-line bg-transparent text-center">
            <h3 className="m-0 mb-2 text-16">还没有准备任务</h3>
            <p className="max-w-[52ch] mx-auto m-0 text-13 leading-normal text-ink-secondary">选择一个目标岗位，开始整理这次面试的准备内容。</p>
            <div className="max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:mt-3 mt-4 flex justify-center">
              <Button variant="secondary" asChild><Link href="/roles">查看目标岗位<Icon name="chevron" size={14} /></Link></Button>
            </div>
          </div>
        </section> : null}

      {current ? (
        <section className="min-w-0 pb-1" aria-labelledby="overview-current-heading">
          <div className="flex items-baseline justify-between gap-4 border-b border-line-quiet pb-2">
            <h2 className="m-0 text-14 font-(--weight-section) text-ink" id="overview-current-heading">当前准备任务</h2>
            <Link className="inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap text-action no-underline" href="/research/history">全部准备任务 <Icon name="chevron" size={13} /></Link>
          </div>
          <div className="flex items-center justify-between gap-6 py-2 pb-3 max-md:flex-col max-md:items-start max-md:gap-4">
            <div className="min-w-0">
              <h3 className="m-0 text-20 leading-[1.45] [overflow-wrap:anywhere]">{current.goal}</h3>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <StatusLabel value={current.pending_action === "confirmation" ? "pending_confirmation" : current.status} />
                <span className="text-12 text-ink-muted">最近更新 {when(current.updated_at)}</span>
              </div>
            </div>
            {action ? <Button asChild className="max-md:w-full"><Link href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link></Button> : null}
          </div>
        </section>
      ) : null}

      <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Panel title="接下来准备安排" headAction={<Link className="inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap text-action no-underline" href="/preparation">查看准备计划 <Icon name="chevron" size={13} /></Link>}>
          <ScheduleOverview />
        </Panel>
        <div className="grid min-w-0 gap-4">
          <Panel title="待你确认" headAction={<Link className="inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap text-action no-underline" href="/research/history">查看准备任务 <Icon name="chevron" size={13} /></Link>}>
            {overview?.waiting.length ? (
              <ul className="m-0 list-none p-0">
                {overview.waiting.map((row) => (
                  <li key={row.task_id} className="flex items-center gap-3 border-b border-line py-3 first:pt-0 last:border-b-0 last:pb-0">
                    <span className="min-w-0 flex-1">
                      <strong className="block text-14 font-(--weight-section) [overflow-wrap:anywhere]">{row.goal}</strong>
                      <small className="mt-1 block text-12 leading-[1.55] text-ink-muted">{row.pending_action === "confirmation" ? "任务方案等待你确认" : "准备任务需要你补充信息"}</small>
                    </span>
                    <Button size="sm" asChild><Link href={primaryAction(row).href}>去处理</Link></Button>
                  </li>
                ))}
              </ul>
            ) : overview ? <p className="m-0 py-2 text-12 leading-[1.6] text-ink-muted">当前没有待确认事项</p> : null}
          </Panel>
          <Panel title="已生成成果" headAction={<Link className="inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap text-action no-underline" href="/results">查看我的成果 <Icon name="chevron" size={13} /></Link>}>
            {overview?.results.length ? (
              <ul className="m-0 list-none p-0">
                {overview.results.map((row) => (
                  <li key={row.task_id} className="flex items-center gap-3 border-b border-line py-3 first:pt-0 last:border-b-0 last:pb-0">
                    <span className="min-w-0 flex-1"><strong className="block text-14 font-(--weight-section) [overflow-wrap:anywhere]">{row.goal}</strong><small className="mt-1 block text-12 leading-[1.55] text-ink-muted">最近更新 {when(row.updated_at)}</small></span>
                    <Button variant="secondary" size="sm" asChild><Link href={`/research/${row.task_id}/report`}>查看成果</Link></Button>
                  </li>
                ))}
              </ul>
            ) : overview ? <p className="m-0 py-2 text-12 leading-[1.6] text-ink-muted">还没有已生成的准备成果</p> : null}
          </Panel>
        </div>
      </div>

      <div className="grid min-w-0 items-start gap-4 md:grid-cols-2">
        <TaskRemindersOverview />
        <LearningUpdatesOverview />
      </div>
    </div>
  );
}
