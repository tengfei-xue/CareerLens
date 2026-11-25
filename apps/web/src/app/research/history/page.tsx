import { Suspense } from "react";
import TaskCatalog from "../../../components/research/task-catalog";
import { LoadingRegion } from "../../../components/ui/states";
import LocalTaskRecords from "../../../components/research/local-task-records";
import RecoveryForm from "../../recovery-form";

export default function HistoryPage() {
  return (
    <>
      <Suspense fallback={<LoadingRegion label="正在读取准备任务…" />}><TaskCatalog /></Suspense>
      <details className="local-task-records task-recovery">
        <summary>按任务 ID 找回</summary>
        <RecoveryForm />
      </details>
      <LocalTaskRecords />
    </>
  );
}
