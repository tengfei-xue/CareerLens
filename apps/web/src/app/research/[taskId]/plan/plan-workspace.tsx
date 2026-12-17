"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import PlanEditor from "../../../../components/research/plan-editor";
import PreparationPlanReview from "../../../../components/research/preparation-plan-review";
import Link, { useTaskHistoryNavigation } from "../../../../components/research/task-history-link";
import { usePendingPlanNav } from "../../../../components/shell/pending-plan-nav";
import Icon from "../../../../components/ui/icon";
import PageHeader from "../../../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import { Button } from "../../../../components/ui/shadcn";
import { fetchResearchPlan, isModelPlan, type ModelPlan, type ProfilePlan } from "../../../../lib/research-api";
import ModelPlanView from "../../../../lib/model-plan-view";
import { saveSessionTaskId } from "../../../../lib/task-session";
import { recordTask } from "../../../../lib/task-ledger";
import { shouldLoadTaskReport } from "../../../../lib/task-polling";

const FLOW = "flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0";
const BACK_LINK = "mb-2 inline-flex min-h-(--touch-min) items-center gap-1 text-12 text-ink-muted no-underline hover:text-action-hover";

export default function PlanWorkspace({ taskId }: { taskId: string }) {
  const router = useRouter();
  const { taskHref } = useTaskHistoryNavigation();
  const [plan, setPlan] = useState<ProfilePlan | null>(null);
  const [modelPlan, setModelPlan] = useState<ModelPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  usePendingPlanNav(taskId, !loading && !modelPlan?.snapshot.preparation &&
    modelPlan?.snapshot.plan.status === "pending_confirmation");
  const readEpoch = useRef(0);
  const load = useCallback(async () => {
    const epoch = ++readEpoch.current;
    setLoading(true); setError(null); setPlan(null); setModelPlan(null);
    try {
      const value = await fetchResearchPlan(taskId);
      if (value.task_id !== taskId) throw new Error("Invalid task");
      if (readEpoch.current !== epoch) return;
      if (isModelPlan(value)) setModelPlan(value);
      else setPlan(value);
    } catch { if (readEpoch.current === epoch) setError("这个任务的方案没有打开。可能是链接已过期，或方案还在生成。"); }
    finally { if (readEpoch.current === epoch) setLoading(false); }
  }, [taskId]);
  useEffect(() => { void load(); return () => { readEpoch.current++; }; }, [load]);
  const track = useCallback((id: string) => {
    saveSessionTaskId(id); recordTask({ taskId: id, kind: "task", goal: null });
    router.push(taskHref(`/research/${encodeURIComponent(id)}`));
  }, [router, taskHref]);
  if (loading) return <div className={FLOW}><PageHeader title="确认方案" /><LoadingRegion label="正在读取方案…" /></div>;
  if (error) return <div className={FLOW}><PageHeader title="确认方案" /><ErrorNotice title="方案打不开" actions={<>
    <Button variant="secondary" onClick={() => void load()}>重新读取</Button><Link href="/research/history">返回面试准备</Link></>}>{error}</ErrorNotice></div>;
  if (plan?.snapshot.preparation) return <div className={FLOW}><PreparationPlanReview key={plan.task_id} initialPlan={plan} onTrack={track} onAnswersSaved={load} /></div>;
  if (modelPlan?.snapshot.preparation) return <div className={FLOW}><PreparationPlanReview key={`${modelPlan.task_id}:${modelPlan.digest}`} initialPlan={modelPlan} onTrack={track} onAnswersSaved={load} /></div>;
  if (modelPlan) return <div className={FLOW}>
    <Link className={BACK_LINK} href={taskHref(`/research/${taskId}`)}><Icon name="arrowLeft" size={14} />返回进度</Link>
    <PageHeader title="确认方案" actions={shouldLoadTaskReport(modelPlan.task_status) ? <Button variant="secondary" asChild><Link href={taskHref(`/research/${taskId}/report`)}>查看报告</Link></Button> : undefined} />
    <ModelPlanView plan={modelPlan} />
  </div>;
  return (
    <div className={FLOW}>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1">
        <Link className={BACK_LINK} href={taskHref(`/research/${taskId}`)}><Icon name="arrowLeft" size={14} />返回进度</Link>
        {plan && shouldLoadTaskReport(plan.task_status) ? <Button variant="secondary" size="sm" asChild><Link href={taskHref(`/research/${taskId}/report`)}>查看报告</Link></Button> : null}
      </div>
      <PlanEditor
        reviewOnly
        initialTaskId={taskId}
        onTrack={track}
      />
    </div>
  );
}
