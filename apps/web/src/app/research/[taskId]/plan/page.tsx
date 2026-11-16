import PlanWorkspace from "./plan-workspace";

export default async function PlanPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <PlanWorkspace key={taskId} taskId={taskId} />;
}
