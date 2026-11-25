import { Suspense } from "react";
import RunWorkspace from "./run-workspace";
import { LoadingRegion } from "../../../components/ui/states";

export default async function RunPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <Suspense fallback={<LoadingRegion label="正在读取任务…" />}><RunWorkspace key={taskId} taskId={taskId} /></Suspense>;
}
