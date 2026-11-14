import RecoveryWorkspace from "./recovery-workspace";

export default async function RecoveryPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <RecoveryWorkspace taskId={taskId} />;
}
