"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import ProfilePlanForm from "../../../profile-plan-form";
import { saveSessionTaskId } from "../../../../lib/task-session";

export default function PlanWorkspace({ taskId }: { taskId: string }) {
  const router = useRouter();
  return <main className="page plan-page">
    <Link className="back-link" href="/">← 工作台</Link>
    <ProfilePlanForm
      reviewOnly
      initialTaskId={taskId}
      onTrack={(id) => { saveSessionTaskId(id); router.push(`/research/${id}`); }}
    />
  </main>;
}
