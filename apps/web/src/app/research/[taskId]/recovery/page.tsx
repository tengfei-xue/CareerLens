import { Suspense } from "react";
import RecoveryWorkspace from "./recovery-workspace";
import { LoadingRegion } from "../../../../components/ui/states";

export default async function RecoveryPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <Suspense fallback={<LoadingRegion label="正在读取任务与恢复状态…" />}><RecoveryWorkspace taskId={taskId} /></Suspense>;
}
