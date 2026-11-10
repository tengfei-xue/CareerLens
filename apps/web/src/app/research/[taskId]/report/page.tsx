import ReportWorkspace from "./report-workspace";

export default async function ReportPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <ReportWorkspace taskId={taskId} />;
}
