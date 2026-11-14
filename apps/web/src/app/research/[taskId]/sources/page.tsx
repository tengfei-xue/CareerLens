import SourcesWorkspace from "./sources-workspace";

export default async function SourcesPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return <SourcesWorkspace taskId={taskId} />;
}
