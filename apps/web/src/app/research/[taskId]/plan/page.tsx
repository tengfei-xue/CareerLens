import { redirect } from "next/navigation";

export default async function PlanPage({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  redirect(`/research/${encodeURIComponent(taskId)}`);
}
