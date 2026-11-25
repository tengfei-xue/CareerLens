import { Suspense } from "react";
import SourcesWorkspace from "./sources-workspace";
import { LoadingRegion } from "../../../../components/ui/states";

export default async function SourcesPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <Suspense fallback={<LoadingRegion label="正在读取相关资料…" />}><SourcesWorkspace taskId={taskId} /></Suspense>;
}
