"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import PlanEditor from "../../../../components/research/plan-editor";
import TaskTabs from "../../../../components/research/task-tabs";
import Icon from "../../../../components/ui/icon";
import { saveSessionTaskId } from "../../../../lib/task-session";
import { recordTask } from "../../../../lib/task-ledger";

export default function PlanWorkspace({ taskId }: { taskId: string }) {
  const router = useRouter();
  return (
    <>
      <Link className="back-link" href="/research/history"><Icon name="arrowLeft" size={14} />研究历史</Link>
      <TaskTabs taskId={taskId} />
      <PlanEditor
        reviewOnly
        initialTaskId={taskId}
        onTrack={(id) => {
          saveSessionTaskId(id);
          recordTask({ taskId: id, kind: "task", goal: null });
          router.push(`/research/${id}`);
        }}
      />
    </>
  );
}
