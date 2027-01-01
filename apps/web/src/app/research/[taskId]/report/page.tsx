import { Suspense } from "react";
import ReportWorkspace from "./report-workspace";
import { LoadingRegion } from "../../../../components/ui/states";

export default async function ReportPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <Suspense fallback={<LoadingRegion label="正在读取报告…" />}><ReportWorkspace key={taskId} taskId={taskId} /></Suspense>;
}
