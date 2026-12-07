import { Suspense } from "react";
import ReportWorkspace from "./report-workspace";
import { LoadingRegion } from "../../../../components/ui/states";

export default async function ReportPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <Suspense fallback={<LoadingRegion label="正在读取面试报告…" />}><ReportWorkspace taskId={taskId} /></Suspense>;
}
