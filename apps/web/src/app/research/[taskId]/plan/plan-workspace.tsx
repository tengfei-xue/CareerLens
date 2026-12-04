"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import PlanEditor from "../../../../components/research/plan-editor";
import PreparationPlanReview from "../../../../components/research/preparation-plan-review";
import Link, { useTaskHistoryNavigation } from "../../../../components/research/task-history-link";
import TaskTabs from "../../../../components/research/task-tabs";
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
const BACK_LINK = "mb-2 inline-flex min-h-(--touch-min) items-center gap-1 text-12 text-ink-muted no-underline hover:text-action";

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
    } catch { if (readEpoch.current === epoch) setError("无法读取任务方案。请重试，或返回准备任务查看当前状态。"); }
    finally { if (readEpoch.current === epoch) setLoading(false); }
  }, [taskId]);
  useEffect(() => { void load(); return () => { readEpoch.current++; }; }, [load]);
  const track = useCallback((id: string) => {
    saveSessionTaskId(id); recordTask({ taskId: id, kind: "task", goal: null });
    router.push(taskHref(`/research/${encodeURIComponent(id)}`));
  }, [router, taskHref]);
  if (loading) return <div className={FLOW}><PageHeader title="任务方案" /><LoadingRegion label="正在读取任务方案…" /></div>;
  if (error) return <div className={FLOW}><PageHeader title="任务方案" /><ErrorNotice title="读取未完成" actions={<>
    <Button variant="secondary" onClick={() => void load()}>重试</Button><Link href="/research/history">返回准备任务</Link></>}>{error}</ErrorNotice></div>;
  if (plan?.snapshot.preparation) return <div className={FLOW}><PreparationPlanReview key={plan.task_id} initialPlan={plan} onTrack={track} onAnswersSaved={load} /></div>;
  if (modelPlan?.snapshot.preparation) return <div className={FLOW}><PreparationPlanReview key={`${modelPlan.task_id}:${modelPlan.digest}`} initialPlan={modelPlan} onTrack={track} onAnswersSaved={load} /></div>;
  if (modelPlan) return <div className={FLOW}><PageHeader title="任务方案" subtitle="已保存的模型任务方案与处理说明" /><TaskTabs taskId={taskId} reportAvailable={shouldLoadTaskReport(modelPlan.task_status)} /><ModelPlanView plan={modelPlan} /></div>;
  return (
    <div className={FLOW}>
      <Link className={BACK_LINK} href="/research/history"><Icon name="arrowLeft" size={14} />准备任务</Link>
      <TaskTabs taskId={taskId} reportAvailable={Boolean(plan && shouldLoadTaskReport(plan.task_status))} />
      <PlanEditor
        reviewOnly
        initialTaskId={taskId}
        onTrack={track}
      />
    </div>
  );
}
