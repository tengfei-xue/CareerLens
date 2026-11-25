import { Suspense } from "react";
import PlanWorkspace from "./plan-workspace";
import { LoadingRegion } from "../../../../components/ui/states";

export default async function PlanPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <Suspense fallback={<LoadingRegion label="正在读取任务方案…" />}><PlanWorkspace key={taskId} taskId={taskId} /></Suspense>;
}
