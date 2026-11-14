"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import StatusLabel from "../../components/ui/status";
import { CapabilityGap } from "../../components/ui/status";
import { TextField } from "../../components/ui/form";
import { EmptyState, LoadingRegion } from "../../components/ui/states";
import {
  addPreparationItem, deletePreparationItem, readPreparation, togglePreparationItem, type PreparationItem,
} from "../../lib/preparation";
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

export default function PreparationPage() {
  const [steps, setSteps] = useState<NextStep[] | null>(null);
  const [items, setItems] = useState<PreparationItem[] | null>(null);
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);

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
        eyebrow="准备工作"
        title="下一步做什么"
        subtitle="上半部分来自服务端真实任务状态：需要你确认、可以读报告、或需要核对失败。下半部分是你自己写的准备清单，只存本浏览器。"
        actions={<Link className="btn btn-primary" href="/research/new"><Icon name="plus" size={14} />新建研究</Link>}
      />

      <div className="two-col">
        <div>
          <Panel title="来自研究状态的下一步" caption="按服务端状态推导，不包含提醒或日历">
            {steps === null ? <LoadingRegion label="正在读取任务状态…" /> : null}
            {error ? <p className="panel-empty">{error}</p> : null}
            {steps && !steps.length && !error ? (
              <p className="panel-empty">本浏览器记录里没有待处理的研究。完成一次研究后，这里会出现下一步。</p>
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
            <CapabilityGap>
              没有提醒、日历或通知接口；这些下一步只在打开本页时按当前状态重新计算。
            </CapabilityGap>
          </Panel>

          <Panel title="我的准备清单" caption="只存在本浏览器，不上传">
            <div className="inline-form">
              <TextField
                id="preparation-input"
                label="添加一项准备工作"
                maxLength={240}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); add(); } }}
                placeholder="例如：把岗位原文补成完整版本"
              />
              <button className="btn btn-secondary" type="button" onClick={add}>添加</button>
            </div>

            {items === null ? <LoadingRegion label="正在读取本机清单…" /> : null}
            {items && !items.length ? (
              <EmptyState title="清单是空的">把要补的材料写成几条具体动作，做完勾掉。</EmptyState>
            ) : null}
            {items && items.length ? (
              <ul className="checklist">
                {[...open, ...done].map((item) => (
                  <li key={item.id} data-done={item.done}>
                    <label className="checkbox-row">
                      <input type="checkbox" checked={item.done} onChange={() => setItems(togglePreparationItem(item.id))} />
                      <span className="checklist-text">{item.text}</span>
                    </label>
                    <button className="link-action is-danger" type="button" onClick={() => setItems(deletePreparationItem(item.id))}>删除</button>
                  </li>
                ))}
              </ul>
            ) : null}
          </Panel>
        </div>

        <aside className="reader-rail">
          <Panel title="怎么用这份清单" caption="写具体动作">
            <ul className="rule-list">
              <li><span className="tag tag-strong">具体</span>写你能立刻做的一步，例如「补上项目里的检索链路」。</li>
              <li><span className="tag tag-strong">可验证</span>做完能指出对应的事实或材料。</li>
              <li><span className="tag tag-strong">不承诺</span>清单不会自动改变研究结论。</li>
            </ul>
          </Panel>
          <Panel title="相关页面" caption="本工作区">
            <ul className="quick-list">
              <li><Link href="/profile"><strong>个人背景</strong><span>补充能说清楚的经历。</span></Link></li>
              <li><Link href="/roles"><strong>目标岗位</strong><span>保存岗位原文以便复用。</span></Link></li>
              <li><Link href="/research/history"><strong>研究历史</strong><span>回到某个任务的进展。</span></Link></li>
            </ul>
          </Panel>
        </aside>
      </div>
    </>
  );
}
