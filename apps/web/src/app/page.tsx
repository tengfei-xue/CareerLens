"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import RecoveryForm from "./recovery-form";
import { fetchProfilePlan, fetchResearchStatus } from "../lib/research-api";
import { summarizeStatus } from "../lib/task-summary";
import { readSessionProfilePlanId, readSessionTaskId } from "../lib/task-session";

type Recent =
  | { kind: "none" }
  | { kind: "loading" }
  | { kind: "error"; id: string; href: string }
  | { kind: "item"; goal: string; status: string; headline: string; detail: string; href: string; action: string; updatedNote?: string };

function planItem(id: string, goal: string, status: string): Recent {
  if (status === "pending_confirmation") {
    return { kind: "item", goal, status, headline: "计划等待你确认", detail: "确认研究计划后才会开始执行。", href: `/research/${id}/plan`, action: "继续审阅计划" };
  }
  if (status === "rejected") {
    return { kind: "item", goal, status, headline: "计划已拒绝", detail: "这个计划没有执行。需要时可以重新开始一项研究。", href: `/research/${id}/plan`, action: "查看计划" };
  }
  return { kind: "item", goal, status, headline: "计划已确认", detail: "研究已进入执行。", href: `/research/${id}`, action: "查看进展" };
}

export default function DeskPage() {
  const [recent, setRecent] = useState<Recent>({ kind: "loading" });

  useEffect(() => {
    const planId = readSessionProfilePlanId();
    const taskId = planId ? null : readSessionTaskId();
    if (planId) {
      void fetchProfilePlan(planId)
        .then((plan) => setRecent(planItem(plan.task_id, plan.snapshot.request.goal, plan.snapshot.plan.status)))
        .catch(() => setRecent({ kind: "error", id: planId, href: `/research/${planId}/plan` }));
    } else if (taskId) {
      void fetchResearchStatus(taskId)
        .then((status) => {
          const summary = summarizeStatus(status.status);
          const href = summary.hasReport ? `/research/${taskId}/report` : `/research/${taskId}`;
          setRecent({ kind: "item", goal: status.goal, status: status.status, headline: summary.headline, detail: summary.detail, href,
            action: summary.hasReport ? "阅读报告" : "查看进展" });
        })
        .catch(() => setRecent({ kind: "error", id: taskId, href: `/research/${taskId}` }));
    } else {
      setRecent({ kind: "none" });
    }
  }, []);

  return <main className="page desk">
    {recent.kind === "item" && <section className="desk-recent" aria-labelledby="desk-title">
      <p className="desk-kicker">最近的研究</p>
      <h1 id="desk-title" className="desk-goal">{recent.goal}</h1>
      <p className={`state state-${recent.status}`}>{recent.headline}</p>
      <p className="desk-detail">{recent.detail}</p>
      <div className="actions">
        <Link className="button-link" href={recent.href}>{recent.action}</Link>
        <Link className="button-link secondary" href="/research/new">开始新的研究</Link>
      </div>
      <p className="muted desk-scope">这里显示当前浏览器会话最近打开的一项研究。系统暂不提供研究历史列表。</p>
    </section>}

    {recent.kind === "error" && <section className="desk-recent" aria-labelledby="desk-title">
      <p className="desk-kicker">最近的研究</p>
      <h1 id="desk-title">最近的研究暂时无法读取</h1>
      <p className="desk-detail">研究服务可能暂不可用。可以稍后刷新，或直接打开它的页面。</p>
      <div className="actions">
        <Link className="button-link secondary" href={recent.href}>打开研究页面</Link>
        <Link className="button-link secondary" href="/research/new">开始新的研究</Link>
      </div>
    </section>}

    {recent.kind === "none" && <section className="desk-intro" aria-labelledby="desk-title">
      <h1 id="desk-title">从一个目标岗位开始研究</h1>
      <p className="lede">填写你的背景和目标岗位原文。CR 先给出研究计划，经你确认后再从公开资料中检索证据，生成每条结论都带引用的报告。</p>
      <div className="actions"><Link className="button-link" href="/research/new">开始研究</Link></div>
      <ol className="desk-steps">
        <li><strong>描述目标</strong><span>你的背景事实和目标岗位原文。</span></li>
        <li><strong>确认计划</strong><span>先审阅要回答的问题和要读的来源，确认后才执行。</span></li>
        <li><strong>阅读报告</strong><span>每条结论附原文引用和出处，证据不足的地方会明确标出。</span></li>
      </ol>
    </section>}

    {recent.kind === "loading" && <section className="desk-recent" aria-busy="true"><p className="muted" role="status">正在读取最近的研究…</p></section>}

    <section className="desk-secondary" aria-label="其他入口">
      <RecoveryForm />
      <div>
        <p className="label">背景资料</p>
        <p className="hint">保存你确认过的背景事实，以后新建研究时可以选择复用。</p>
        <Link href="/memory">管理背景资料</Link>
      </div>
    </section>
  </main>;
}
