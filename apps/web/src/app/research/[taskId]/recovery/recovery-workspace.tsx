"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "../../../../components/research/task-history-link";
import PageHeader, { Panel } from "../../../../components/ui/page-header";
import Icon from "../../../../components/ui/icon";
import StatusLabel from "../../../../components/ui/status";
import { ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import TaskControls from "../../../../components/research/task-controls";
import ModelPublicationRecovery from "../../../../components/research/model-recovery";
import TaskActivity from "../../../../components/research/task-activity";
import RetryFailedTask from "../../../../components/research/retry-failed-task";
import RemoveFailedTask from "../../../../components/research/remove-failed-task";
import TaskNotice, { failureLabel } from "../../../../lib/task-notice";
import { summarizeStatus } from "../../../../lib/task-summary";
import { ApiError, fetchResearchPlan, fetchResearchStatus, type ModelPlan, type ProfilePlan, type ResearchStatus } from "../../../../lib/research-api";
import { normalizeTaskId } from "../../../../lib/task-session";
import { Button } from "../../../../components/ui/shadcn";

const FLOW = "flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0";
const META_GRID = "grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-1 items-baseline";
const META_DT = "text-12 text-ink-muted whitespace-nowrap";
const META_DD = "m-0 font-mono text-12 text-ink-secondary [overflow-wrap:anywhere]";
/* 跨页查看属于内容导航，用文本链接表达；每屏只留一个实心主操作。 */
const QUIET_LINK = "inline-flex min-h-7 items-center text-12 font-(--weight-control) text-action-text no-underline hover:underline";

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务暂不可用，请核对链接和访问权限。";
    if (error.status === 403) return "当前请求未通过访问校验。";
    if (error.status >= 500) return "任务服务暂时不可用，请稍后重新读取。";
  }
  return "网络连接暂时不可用，请重新读取状态。";
}

export default function RecoveryWorkspace({ taskId }: { taskId: string }) {
  const validId = normalizeTaskId(taskId);
  if (!validId) return <div className={FLOW}><PageHeader title="任务恢复" />
    <ErrorNotice title="这个链接打不开">链接里的任务编号不完整。请回到<Link href="/research/history">面试准备</Link>重新打开。</ErrorNotice></div>;
  return <RecoveryDetail key={validId} taskId={validId} />;
}

function RecoveryDetail({ taskId }: { taskId: string }) {
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [plan, setPlan] = useState<ProfilePlan | ModelPlan | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const epoch = useRef(0);
  const load = useCallback(async () => {
    const current = ++epoch.current;
    setBusy(true);
    const [taskResult, planResult] = await Promise.allSettled([fetchResearchStatus(taskId), fetchResearchPlan(taskId)]);
    if (current !== epoch.current) return;
    if (taskResult.status === "fulfilled") {
      setStatus(taskResult.value);
      setStatusError(null);
    } else setStatusError(failureMessage(taskResult.reason));
    setPlan(planResult.status === "fulfilled" && planResult.value.task_id === taskId ? planResult.value : null);
    setBusy(false);
  }, [taskId]);
  useEffect(() => { void load(); return () => { epoch.current += 1; }; }, [load]);

  const summary = status ? summarizeStatus(status.status) : null;
  const unknown = status?.status === "reconciling" || status?.status === "retry_wait";
  const samePlan = plan?.task_id === taskId && plan.run_id === status?.current_run_id;
  const resumeAvailable = samePlan && plan.snapshot.plan.status === "confirmed";
  const fresh = !busy && !statusError;
  const reportReady = status?.status === "succeeded" || status?.status === "partial";
  const roleId = samePlan ? plan.snapshot.preparation?.role_id : undefined;
  const newHref = roleId ? `/research/new?roleId=${encodeURIComponent(roleId)}&new=1` : "/research/new";
  const recoveryNote = statusError ? "已保留上次读取的记录；重新读取成功前暂不可操作。"
    : status?.status === "queued" || status?.status === "running" ? "任务已进入执行流程，进度会自动更新。"
    : null;

  return <div className={FLOW}>
    <PageHeader title={statusError ? "暂时无法核对任务状态" : summary?.headline ?? "正在读取任务状态…"}
      actions={<>{reportReady ? <Button asChild><Link href={`/research/${taskId}/report`}>查看报告</Link></Button> : null}
        <Button variant="secondary" type="button" disabled={busy} onClick={() => void load()}><Icon name="refresh" size={14} />{busy ? "读取中…" : "重新读取状态"}</Button>
        {reportReady ? null : <Link className={QUIET_LINK} href={`/research/${taskId}`}>返回进度</Link>}</>} />
    {recoveryNote ? <p className="m-0 -mt-2 max-w-[70ch] text-13 leading-relaxed text-ink-secondary">{recoveryNote}</p> : null}
    {statusError ? <ErrorNotice title="状态读取没有完成">{statusError}</ErrorNotice> : null}
    {busy && !status ? <LoadingRegion label="正在读取任务与方案…" /> : null}
    {status ? <>
      {/* 这块面板按内容高度收缩：外层 FLOW 是 flex-1，之前这里再叠一层 flex-1
          会把白面撑到页面底部，内容只有六行时底部留出 130px 空白。 */}
      <Panel title="本次准备" caption={statusError ? "上次成功读取的内容" : "保留原任务、已保存的进度和执行记录"}>
        <div className="flex min-w-0 flex-col gap-4">
          <div className="flex flex-wrap items-center gap-3"><StatusLabel value={status.status} /><strong className="min-w-0 text-14 font-(--weight-section) [overflow-wrap:anywhere]">{status.goal}</strong></div>
          <TaskNotice status={status} retryHint="inline" />
          <RetryFailedTask status={status} unavailable={!fresh} onRefresh={() => void load()} />
          {unknown && status.status === "retry_wait" ? <div className="rounded-control bg-warning-tint px-4 py-3 text-13 leading-normal text-(--color-notice-warning-ink) [&_p+p]:mt-2 [&_strong]:mb-1 [&_strong]:font-semibold"><strong className="block">先核对本次执行</strong><p>系统会核对能否继续发布报告；外部请求结果尚未确认时，需要先核对请求记录。</p></div> : null}
          {reportReady ? null : <ModelPublicationRecovery taskId={taskId} version={status.version} runId={status.current_run_id} unavailable={!fresh} onRefresh={() => void load()} />}
          {status.status === "paused" && !resumeAvailable ? <p className="m-0 text-12 text-ink-muted">暂未核对到可直接续跑的方案。请重新读取；若仍不可用，请保留任务编号联系维护者。</p> : null}
          <TaskControls status={status} resumeAvailable={resumeAvailable} unavailable={!fresh} onRefresh={() => void load()} />
          {/* 这组操作属于"本次准备"本身；放在面板外会变成一行没有归属的控件。 */}
          {status.status === "waiting_user" || (samePlan && status.status !== "waiting_user") || (fresh && ["failed", "cancelled", "partial", "succeeded", "reconciling"].includes(status.status)) ? (
            <div className="border-t border-line-quiet pt-4">
              {/* 说明紧挨着它解释的那个按钮：原来这段话排在按钮上方、中间还隔着一个
                  「从列表移除」，读起来像是在解释移除。 */}
              {status.status === "failed" || status.status === "cancelled" ? <p className="m-0 mb-3 max-w-[62ch] text-12 leading-[1.6] text-ink-muted">本次没有生成报告。重新准备会新建一条记录，不会改写这次的内容。</p> : null}
              <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
                {status.status === "waiting_user" ? <Link className={QUIET_LINK} href={`/research/${taskId}/plan`}>查看待处理方案</Link> : null}
                {samePlan && status.status !== "waiting_user" ? <Link className={QUIET_LINK} href={`/research/${taskId}/plan`}>查看方案</Link> : null}
                {fresh && ["failed", "cancelled", "partial", "succeeded", "reconciling"].includes(status.status) ? (["failed", "reconciling"].includes(status.status)
                  ? <Button variant="secondary" asChild><Link href={newHref}>按相同岗位重新准备</Link></Button>
                  : <Button variant="secondary" asChild><Link href={newHref}>设置另一项准备</Link></Button>) : null}
              </div>
            </div>
          ) : null}
          {/* 移除是低频且不能撤销的清理动作：单独放最后一行并说明后果，
              不和上面的「重新准备」混在同一组里。 */}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line-quiet pt-4">
            <span className="text-12 text-ink-muted">不再需要这条记录？移除后不会删除执行记录与费用台账。</span>
            <RemoveFailedTask status={status} unavailable={!fresh} onRefresh={() => void load()} />
          </div>
        </div>
      </Panel>
      <TaskActivity taskId={taskId} version={status.version} />
      {/* 折叠开关是可点控件，点击区不能只有一行文字的高度（实测 20px）。 */}
      <details className="mt-0 [&>summary]:inline-flex [&>summary]:min-h-7 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:items-center [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-action-text hover:[&>summary]:text-action-hover [&>dl]:mt-3"><summary>处理详情：任务编号与失败原因</summary><dl className={META_GRID}>
        <div><dt className={META_DT}>任务编号</dt><dd className={META_DD}>{taskId}</dd></div>
        <div><dt className={META_DT}>失败原因</dt><dd className={META_DD}>{failureLabel(status.error_code)}</dd></div>
      </dl></details>
    </> : null}
  </div>;
}
