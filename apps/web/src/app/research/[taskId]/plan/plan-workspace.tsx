"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import ProfilePlanForm from "../../../profile-plan-form";
import { saveSessionTaskId } from "../../../../lib/task-session";

export default function PlanWorkspace({ taskId }: { taskId: string }) {
  const router = useRouter();
  return <main className="plan-page">
    <header className="topbar">
      <span className="brand">CR / 计划审阅</span>
      <Link href="/">新建研究</Link>
    </header>
    <div className="plan-context">
      <p className="eyebrow">路径 A / 待确认计划</p>
      <p className="muted">本页只审阅当前任务已保存的版本。确认当前版本后才会排队执行；拒绝不会派发研究。</p>
    </div>
    <ProfilePlanForm
      reviewOnly
      initialTaskId={taskId}
      onTrack={(id) => { saveSessionTaskId(id); router.push(`/research/${id}`); }}
    />
  </main>;
}
