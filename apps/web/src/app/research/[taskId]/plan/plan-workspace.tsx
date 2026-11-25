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
import { ApiError, fetchModelPlan, fetchProfilePlan, type ModelPlan, type ProfilePlan } from "../../../../lib/research-api";
import ModelPlanView from "../../../../lib/model-plan-view";
import { saveSessionTaskId } from "../../../../lib/task-session";
import { recordTask } from "../../../../lib/task-ledger";
import { shouldLoadTaskReport } from "../../../../lib/task-polling";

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
      let value: ProfilePlan;
      try { value = await fetchProfilePlan(taskId); }
      catch (cause) {
        if (!(cause instanceof ApiError) || cause.status !== 404) throw cause;
        const v2 = await fetchModelPlan(taskId);
        if (v2.task_id !== taskId) throw new Error("Invalid task");
        if (readEpoch.current === epoch) setModelPlan(v2);
        return;
      }
      if (value.task_id !== taskId) throw new Error("Invalid task");
      if (readEpoch.current === epoch) setPlan(value);
    } catch { if (readEpoch.current === epoch) setError("无法读取任务方案。请重试，或返回准备任务查看当前状态。"); }
    finally { if (readEpoch.current === epoch) setLoading(false); }
  }, [taskId]);
  useEffect(() => { void load(); return () => { readEpoch.current++; }; }, [load]);
  const track = useCallback((id: string) => {
    saveSessionTaskId(id); recordTask({ taskId: id, kind: "task", goal: null });
    router.push(taskHref(`/research/${encodeURIComponent(id)}`));
  }, [router, taskHref]);
  if (loading) return <><PageHeader title="任务方案" /><LoadingRegion label="正在读取任务方案…" /></>;
  if (error) return <><PageHeader title="任务方案" /><ErrorNotice title="读取未完成" actions={<>
    <button className="btn btn-secondary" onClick={() => void load()}>重试</button><Link href="/research/history">返回准备任务</Link></>}>{error}</ErrorNotice></>;
  if (plan?.snapshot.preparation) return <PreparationPlanReview key={plan.task_id} initialPlan={plan} onTrack={track} onAnswersSaved={load} />;
  if (modelPlan?.snapshot.preparation) return <PreparationPlanReview key={`${modelPlan.task_id}:${modelPlan.digest}`} initialPlan={modelPlan} onTrack={track} onAnswersSaved={load} />;
  if (modelPlan) return <><PageHeader title="任务方案" subtitle="已保存的模型任务方案与处理说明" /><TaskTabs taskId={taskId} reportAvailable={shouldLoadTaskReport(modelPlan.task_status)} /><ModelPlanView plan={modelPlan} /></>;
  return (
    <>
      <Link className="back-link" href="/research/history"><Icon name="arrowLeft" size={14} />准备任务</Link>
      <TaskTabs taskId={taskId} reportAvailable={Boolean(plan && shouldLoadTaskReport(plan.task_status))} />
      <PlanEditor
        reviewOnly
        initialTaskId={taskId}
        onTrack={track}
      />
    </>
  );
}
