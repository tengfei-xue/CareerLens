"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../../../components/ui/page-header";
import Icon from "../../../../components/ui/icon";
import StatusLabel, { CapabilityGap } from "../../../../components/ui/status";
import { ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import TaskNotice from "../../../../lib/task-notice";
import { ApiError, createProfilePlan, fetchProfilePlan, fetchResearchStatus, type ProfilePlan, type ResearchStatus } from "../../../../lib/research-api";
import { normalizeTaskId, saveSessionProfilePlanId } from "../../../../lib/task-session";
import { useRouter } from "next/navigation";

type RecoveryState =
  | { kind: "loading" }
  | { kind: "loaded"; status: ResearchStatus | null; plan: ProfilePlan | null; statusError: string | null }
  | { kind: "invalid"; message: string };

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "服务端没有这项任务";
    if (error.status === 403) return "请求未通过本地来源保护";
    if (error.status >= 500) return "研究服务暂时不可用；本次没有重试任何任务";
  }
  return "网络连接暂时不可用";
}

export default function RecoveryWorkspace({ taskId }: { taskId: string }) {
  const router = useRouter();
  const validId = normalizeTaskId(taskId);
  const [state, setState] = useState<RecoveryState>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async (id: string) => {
    setState({ kind: "loading" });
    const [statusResult, planResult] = await Promise.allSettled([fetchResearchStatus(id), fetchProfilePlan(id)]);
    const status = statusResult.status === "fulfilled" ? statusResult.value : null;
    const plan = planResult.status === "fulfilled" ? planResult.value : null;
    const statusError = statusResult.status === "rejected" ? failureMessage(statusResult.reason) : null;
    if (!status && !plan) {
      setState({ kind: "loaded", status, plan, statusError });
      return;
    }
    setState({ kind: "loaded", status, plan, statusError });
  }, []);

  useEffect(() => {
    if (!validId) {
      setState({ kind: "invalid", message: "链接里的任务 ID 不完整或格式不对。" });
      return;
    }
    void load(validId);
  }, [load, validId]);

  async function startNewRun() {
    if (state.kind !== "loaded" || !state.plan || busy) return;
    setBusy(true);
    setMessage(null);
    try {
      const request = state.plan.snapshot.request;
      const created = await createProfilePlan(crypto.randomUUID(), request);
      saveSessionProfilePlanId(created.task_id);
      router.push(`/research/${created.task_id}/plan`);
    } catch (error) {
      setMessage(failureMessage(error));
      setBusy(false);
    }
  }

  const status = state.kind === "loaded" ? state.status : null;
  const plan = state.kind === "loaded" ? state.plan : null;
  const reportAvailable = status?.status === "succeeded" || status?.status === "partial";
  const unknownOperation = status?.status === "reconciling" || status?.status === "retry_wait";

  return (
    <>
      <Link className="back-link" href="/research/history"><Icon name="arrowLeft" size={14} />研究历史</Link>
      <PageHeader
        eyebrow="失败与恢复"
        title="研究失败"
        subtitle="本次研究在执行过程中遇到问题，已进入安全恢复流程。先核对服务端状态，再决定是否新建关联运行。"
        actions={
          <>
            <button className="btn btn-secondary" type="button" onClick={() => validId && void load(validId)}>
              <Icon name="refresh" size={14} />重新读取状态
            </button>
            <Link className="btn btn-secondary" href={`/research/${validId ?? taskId}`}>研究进展</Link>
          </>
        }
      />

      {state.kind === "loaded" && state.status ? (
        <ol className="phase-strip" aria-label="恢复阶段">
          <li data-state="done"><span className="phase-dot" aria-hidden="true" /><strong>启动研究</strong><em>已提交</em></li>
          <li data-state="done"><span className="phase-dot" aria-hidden="true" /><strong>执行分析</strong><em>{state.status.status === "running" ? "执行中" : "已结束"}</em></li>
          <li data-state="failed"><span className="phase-dot" aria-hidden="true" /><strong>遇到问题</strong><em>{state.status.error_code ?? state.status.status}</em></li>
          <li data-state="active"><span className="phase-dot" aria-hidden="true" /><strong>安全恢复</strong><em>当前页</em></li>
          <li data-state="upcoming"><span className="phase-dot" aria-hidden="true" /><strong>完成</strong><em>待定</em></li>
        </ol>
      ) : null}

      {state.kind === "invalid" ? (
        <ErrorNotice title="任务链接无效">{state.message} 请回到工作台按任务 ID 打开。</ErrorNotice>
      ) : null}

      {state.kind === "loading" ? <LoadingRegion label="正在读取任务与计划状态…" /> : null}

      {state.kind === "loaded" ? (
        <div className="two-col">
          <div>
            <Panel title="当前服务端状态" caption="状态与错误分类直接来自任务读取接口">
              {status ? (
                <div className="recovery-status">
                  <div className="recovery-status-head">
                    <StatusLabel value={status.status} />
                    {status.run_status ? <span className="tag tag-outline">运行 {status.run_status}</span> : null}
                    <span className="mono">{status.id}</span>
                  </div>
                  <p className="recovery-goal">{status.goal}</p>
                  <TaskNotice status={status} />
                  {unknownOperation ? (
                    <div className="callout callout-warning">
                      <strong>不要直接重试</strong>
                      <p>当前状态表示外部操作结果不确定，系统不会自动重放。请先核对任务与已有写入，再决定是否新建一项研究。</p>
                    </div>
                  ) : null}
                  <dl className="meta-grid recovery-meta">
                    <div><dt>任务版本</dt><dd>{status.version}</dd></div>
                    <div><dt>代次</dt><dd>{status.generation ?? "未返回"}</dd></div>
                    <div><dt>运行 ID</dt><dd>{status.current_run_id ?? "未返回"}</dd></div>
                    <div><dt>错误分类</dt><dd>{status.error_code ?? "无"}</dd></div>
                    <div><dt>暂停请求</dt><dd>{status.pause_requested ? "已记录" : "无"}</dd></div>
                    <div><dt>取消请求</dt><dd>{status.cancel_requested ? "已记录" : "无"}</dd></div>
                    <div>
                      <dt>投递恢复</dt>
                      <dd>{status.delivery_recovery && status.delivery_recovery.status !== "none"
                        ? `${status.delivery_recovery.status} · ${status.delivery_recovery.attempts}/${status.delivery_recovery.limit}`
                        : "无"}</dd>
                    </div>
                  </dl>
                </div>
              ) : (
                <ErrorNotice title="状态读取失败">{state.statusError ?? "服务端没有返回任务状态"}。</ErrorNotice>
              )}
            </Panel>

            <Panel title="现有可用结果" caption="只有已完成或部分完成的任务才有报告">
              {reportAvailable ? (
                <div className="row">
                  <p className="tiny muted">这次任务已经生成报告，核对失败信息前也可以先阅读可用内容。</p>
                  <Link className="btn btn-secondary btn-sm" href={`/research/${validId}/report`}>阅读报告</Link>
                </div>
              ) : (
                <p className="panel-empty">这项任务没有报告。失败或取消不会被表述为成功，也不会生成占位报告。</p>
              )}
            </Panel>

            {plan ? (
              <Panel title="用相同资料新建研究" caption="以已保存的计划原资料创建新任务；原任务不会被改写">
                <p className="tiny muted">
                  新任务会重新生成待确认计划，仍需你确认后才执行。原任务的记录与报告保持不变。
                </p>
                {message ? <ErrorNotice>{message}</ErrorNotice> : null}
                <div className="row" style={{ marginTop: 12 }}>
                  <button className="btn btn-primary" type="button" disabled={busy} onClick={() => void startNewRun()}>
                    {busy ? <><span className="spinner" aria-hidden="true" />创建中…</> : "用相同资料创建新任务"}
                  </button>
                  <Link className="btn btn-secondary" href={`/research/${validId}/plan`}>查看原计划</Link>
                </div>
              </Panel>
            ) : (
              <CapabilityGap>
                这项任务没有可读取的计划快照，因此无法一键复用原资料新建研究。当前后端也没有任务重试接口；请在新建研究中重新填写目标与来源。
              </CapabilityGap>
            )}
          </div>

          <aside className="reader-rail">
            <Panel title="恢复规则" caption="来自现有后端契约">
              <ul className="rule-list">
                <li><span className="tag tag-strong">只读</span>本页不会写入、暂停或重放原任务。</li>
                <li><span className="tag tag-strong">核对</span>结果不确定时先核对，再决定是否新建。</li>
                <li><span className="tag tag-strong">新身份</span>新建研究使用新的任务 ID，与原任务无隐式关联。</li>
                <li><span className="tag tag-strong">保留</span>原报告与引用不会被新任务覆盖。</li>
              </ul>
            </Panel>
            <Panel title="手动按任务 ID 打开" caption="读取不存在的 ID 只会返回不可用">
              <Link className="link-action" href="/research/history">回到研究历史</Link>
            </Panel>
          </aside>
        </div>
      ) : null}
    </>
  );
}
