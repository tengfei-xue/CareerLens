"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import StatusLabel from "../../components/ui/status";
import { Callout, EmptyState, LoadingRegion } from "../../components/ui/states";
import {
  addPreparationItem, deletePreparationItem, readPreparation, togglePreparationItem, type PreparationItem,
} from "../../lib/preparation";
import { readRoles } from "../../lib/roles";
import { fetchResearchStatus, type ResearchStatus } from "../../lib/research-api";
import { readLedger } from "../../lib/task-ledger";

type NextStep = {
  taskId: string;
  goal: string;
  status: ResearchStatus;
  action: string;
  href: string;
  note: string;
};

function nextStepFor(status: ResearchStatus, goal: string): NextStep | null {
  const value = status.status;
  const base = { taskId: status.id, goal, status };
  if (value === "waiting_user") {
    return { ...base, action: "审阅并确认计划", href: `/research/${base.taskId}/plan`, note: "计划等你确认后才会开始执行。" };
  }
  if (value === "succeeded" || value === "partial") {
    return { ...base, action: "阅读报告与引用", href: `/research/${base.taskId}/report`, note: value === "partial" ? "报告只覆盖可用来源。" : "报告与引用已生成。" };
  }
  if (value === "failed" || value === "cancelled") {
    return { ...base, action: "核对失败原因", href: `/research/${base.taskId}/recovery`, note: "先核对状态，再决定是否新建研究。" };
  }
  if (["queued", "running", "retry_wait", "reconciling"].includes(value)) {
    return { ...base, action: "查看执行进展", href: `/research/${base.taskId}`, note: "执行由服务端推进，页面不会改变它。" };
  }
  return null;
}

function when(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export default function PreparationPage() {
  const [steps, setSteps] = useState<NextStep[] | null>(null);
  const [items, setItems] = useState<PreparationItem[] | null>(null);
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [roleTitle, setRoleTitle] = useState<string | null>(null);
  const [roleCount, setRoleCount] = useState(0);

  const loadSteps = useCallback(async () => {
    const entries = readLedger().slice(0, 10);
    if (!entries.length) {
      setSteps([]);
      return;
    }
    const results = await Promise.allSettled(entries.map((entry) => fetchResearchStatus(entry.taskId)));
    const next: NextStep[] = [];
    let failures = 0;
    results.forEach((result, index) => {
      const entry = entries[index]!;
      if (result.status !== "fulfilled") {
        failures += 1;
        return;
      }
      const step = nextStepFor(result.value, entry.goal ?? result.value.goal);
      if (step) next.push(step);
    });
    setError(failures === results.length ? "服务端暂时无法读取任务状态。" : null);
    setSteps(next);
  }, []);

  useEffect(() => {
    setItems(readPreparation());
    const roles = readRoles();
    setRoleCount(roles.length);
    setRoleTitle(roles[0]?.title ?? null);
    void loadSteps();
  }, [loadSteps]);

  function add() {
    if (!input.trim()) return;
    setItems(addPreparationItem(input));
    setInput("");
  }

  const open = (items ?? []).filter((item) => !item.done);
  const done = (items ?? []).filter((item) => item.done);

  return (
    <>
      <PageHeader
        title="求职准备计划"
        subtitle="制定有针对性的准备计划，按当前研究状态推进下一步"
        actions={<Link className="btn btn-primary" href="/research/new">新建研究</Link>}
      />

      <section className="panel hero-role">
        <div className="hero-role-body">
          <span className="status-tile is-round" aria-hidden="true"><Icon name="briefcase" size={30} /></span>
          <div>
            <h2 className="panel-title">目标岗位</h2>
            <span className="tag">{roleCount ? `${roleCount} 个已保存` : "还没有保存岗位"}</span>
            <p className="hero-role-note">
              {roleTitle ? `当前最近保存：${roleTitle}` : "先保存一份岗位原文，再用它发起研究。"}
            </p>
          </div>
        </div>
        <div className="page-actions">
          <Link className="btn btn-secondary" href="/roles">{roleCount ? "查看岗位" : "添加岗位"}</Link>
        </div>
      </section>

      <Panel
        title="准备清单"
        caption="只存在本浏览器，不上传"
        headAction={
          <div className="inline-add">
            <input
              className="control"
              type="text"
              maxLength={240}
              value={input}
              aria-label="添加一项准备工作"
              placeholder="例如：把岗位原文补成完整版本"
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); add(); } }}
            />
            <button className="btn btn-primary btn-sm" type="button" onClick={add}>添加</button>
          </div>
        }
      >
        {items === null ? <LoadingRegion label="正在读取本机清单…" /> : null}
        {items && !items.length ? (
          <EmptyState title="清单是空的">把要补的材料写成几条具体动作，做完勾掉。</EmptyState>
        ) : null}
        {items && items.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">具体任务</th>
                  <th scope="col">加入时间</th>
                  <th scope="col">状态</th>
                  <th scope="col" className="cell-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {[...open, ...done].map((item) => (
                  <tr key={item.id}>
                    <td>
                      <label className="checkbox-row">
                        <input type="checkbox" checked={item.done} onChange={() => setItems(togglePreparationItem(item.id))} />
                        <span className="checklist-text">{item.text}</span>
                      </label>
                    </td>
                    <td className="tiny muted nowrap">{when(item.updatedAt)}</td>
                    <td><span className={`state ${item.done ? "green" : "gray"}`}>{item.done ? "已完成" : "待开始"}</span></td>
                    <td className="cell-actions">
                      <button className="link-action is-danger" type="button" onClick={() => setItems(deletePreparationItem(item.id))}>删除</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Panel>

      <Panel title="来自研究状态的下一步" caption="按服务端状态推导">
        {steps === null ? <LoadingRegion label="正在读取任务状态…" /> : null}
        {error ? <p className="panel-empty">{error}</p> : null}
        {steps && !steps.length && !error ? (
          <p className="panel-empty">本浏览器记录里没有待处理的研究。</p>
        ) : null}
        {steps && steps.length ? (
          <ul className="quick-list">
            {steps.map((step) => (
              <li key={step.taskId}>
                <Link href={step.href}>
                  <strong>{step.action}</strong>
                  <span>{step.goal.slice(0, 40)}</span>
                  <span className="step-meta">
                    <StatusLabel value={step.status.status} />
                    <span className="tiny muted">{step.note}</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : null}
      </Panel>

      <Callout tone="info">
        没有提醒、日历或通知接口；下一步只在打开本页时按当前服务端状态重新计算。
      </Callout>
    </>
  );
}
