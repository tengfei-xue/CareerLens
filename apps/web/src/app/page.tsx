"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import PageHeader, { Panel, SectionHead } from "../components/ui/page-header";
import Icon from "../components/ui/icon";
import StatusLabel from "../components/ui/status";
import { CapabilityGap } from "../components/ui/status";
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

export default function OverviewPage() {
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const { rows, loading, reload } = useTrackedTasks(4);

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
  const others = rows.slice(1);
  const action = current ? primaryAction(current) : null;

  return (
    <>
      <PageHeader
        eyebrow="工作台总览"
        title="继续你的求职研究"
        subtitle="查看当前研究的真实状态、需要你决定的事项，以及下一步可以做什么。这里只显示服务端返回的数据和本浏览器记录过的任务。"
        actions={
          <>
            <Link className="btn btn-secondary" href="/research/history">研究历史</Link>
            <Link className="btn btn-primary" href="/research/new"><Icon name="plus" size={14} />新建研究</Link>
          </>
        }
      />

      {entries === null || (loading && !rows.length) ? (
        <Panel title="当前研究" caption="正在读取本浏览器记录的任务"><LoadingRegion label="正在读取最近的研究…" /></Panel>
      ) : null}

      {entries !== null && !rows.length && !loading ? (
        <Panel title="当前研究" caption="还没有任何任务记录">
          <p className="overview-intro">
            填写你的背景事实和目标岗位原文。CR 先给出研究计划，你确认后再从公开资料中检索证据，生成每条结论都带引用的报告。
          </p>
          <ol className="onboarding-steps">
            <li><strong>描述目标</strong><span>背景事实、岗位原文和 1–3 个公开来源。</span></li>
            <li><strong>确认计划</strong><span>先审阅要回答的问题和要读的来源，确认后才执行。</span></li>
            <li><strong>阅读报告</strong><span>每条结论附原文引用与出处，证据不足的地方会明确标出。</span></li>
          </ol>
        </Panel>
      ) : null}

      {current ? (
        <section className="panel hero-task" aria-labelledby="current-research-heading">
          <div className="hero-task-head">
            <h2 className="section-title" id="current-research-heading">当前研究</h2>
            <span className="tag tag-outline">本浏览器记录</span>
          </div>
          <p className="hero-goal">{rowGoal(current)}</p>
          <div className="hero-meta">
            {rowStatusValue(current) ? <StatusLabel value={rowStatusValue(current)!} /> : <StatusLabel label={current.message ?? "状态未知"} tone="gray" />}
            <span className="mono">{current.entry.taskId.slice(0, 8)}</span>
            <span className="tiny muted">最近打开 {new Date(current.entry.lastOpenedAt).toLocaleString("zh-CN")}</span>
          </div>
          {action ? (
            <div className="hero-next">
              <span className="hero-next-label">下一步</span>
              <Link className="btn btn-secondary" href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link>
            </div>
          ) : null}
          {current.phase === "error" ? (
            <ErrorNotice title="服务端暂时无法读取这项研究">{current.message}。本页不会创建或重放任务。</ErrorNotice>
          ) : null}
          {current.phase === "missing" ? (
            <ErrorNotice title="服务端没有这项任务">{current.message}。可能是任务不属于当前本地身份，或本地记录已经过期。</ErrorNotice>
          ) : null}
        </section>
      ) : null}

      <div className="overview-grid">
        <div>
          <SectionHead title="待用户决策" note="需要你先做决定的计划或补充事项。" action={
            waiting.length ? <Link className="section-link" href="/research/history">查看全部</Link> : null
          } />
          <Panel surface title={undefined}>
            {waiting.length ? (
              <ul className="decision-list">
                {waiting.map((row) => (
                  <li key={row.entry.taskId} className="decision-item">
                    <span className="decision-mark" aria-hidden="true">
                      <Icon name="warning" size={12} />
                    </span>
                    <span className="decision-copy">
                      <strong>{rowGoal(row)}</strong>
                      <small>{row.plan?.snapshot.plan.status === "pending_confirmation"
                        ? `研究计划第 ${row.plan.snapshot.plan.revision} 版等待你确认；确认前不会执行。`
                        : "服务端状态为等待用户，当前页面没有接入应答接口。"}</small>
                    </span>
                    <Link className="btn btn-primary btn-sm" href={row.plan ? `/research/${row.entry.taskId}/plan` : `/research/${row.entry.taskId}`}>
                      去查看
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="panel-empty">当前没有等待你决策的事项。新建研究时会先生成待确认计划。</p>
            )}
          </Panel>

          <SectionHead title="最近任务" note="按本浏览器最近打开时间排序；状态实时来自服务端。" />
          <div className="panel">
            {others.length ? (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr><th scope="col">研究目标</th><th scope="col">状态</th><th scope="col">最近打开</th><th scope="col" /></tr>
                  </thead>
                  <tbody>
                    {others.map((row) => (
                      <tr key={row.entry.taskId}>
                        <td><span className="row-title">{rowGoal(row)}</span><span className="row-sub mono">{row.entry.taskId}</span></td>
                        <td>{rowStatusValue(row) ? <StatusLabel value={rowStatusValue(row)!} /> : <span className="tiny muted">{row.message ?? "读取中"}</span>}</td>
                        <td className="tiny muted nowrap">{new Date(row.entry.lastOpenedAt).toLocaleString("zh-CN")}</td>
                        <td className="cell-actions"><Link className="link-action" href={rowLink(row)}>打开</Link></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="panel-empty">本浏览器还没有其他任务记录。打开过的任务会自动记录在这里。</p>
            )}
          </div>

          <CapabilityGap>
            服务端当前没有任务列表接口，因此这里不是完整历史：只包含本浏览器打开过的任务。完整历史、费用与暂停/取消控制需要后端契约，尚未实现。
          </CapabilityGap>
        </div>

        <aside className="overview-rail" aria-label="快速入口">
          <Panel title="下一步可以做什么" caption="按当前产品能力排列">
            <ul className="quick-list">
              <li><Link href="/research/new"><strong>新建一项研究</strong><span>填写背景与岗位原文，生成待确认计划。</span></Link></li>
              <li><Link href="/profile"><strong>查看个人背景</strong><span>查看已提交过的背景事实与证据状态。</span></Link></li>
              <li><Link href="/roles"><strong>管理目标岗位</strong><span>在本机保存岗位原文快照，供下次研究复用。</span></Link></li>
              <li><Link href="/preparation"><strong>下一步做什么</strong><span>按任务状态列出待确认、待阅读与准备清单。</span></Link></li>
              <li><Link href="/memory"><strong>长期记忆</strong><span>已确认可复用的背景事实。</span></Link></li>
            </ul>
          </Panel>
          <Panel title="当前研究的判定规则" caption="来自现有服务端契约">
            <ul className="rule-list">
              <li><span className="tag tag-strong">计划</span>先生成待确认计划，确认后才排队执行。</li>
              <li><span className="tag tag-strong">报告</span>只有已完成或部分完成的任务才有报告。</li>
              <li><span className="tag tag-strong">证据</span>结论必须附来源原文与定位，缺失不等于否定。</li>
              <li><span className="tag tag-strong">离开</span>关闭页面不会取消任务。</li>
            </ul>
          </Panel>
        </aside>
      </div>
    </>
  );
}
