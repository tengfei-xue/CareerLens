import TaskCatalog from "../../../components/research/task-catalog";
import LocalTaskRecords from "../../../components/research/local-task-records";
import RecoveryForm from "../../recovery-form";

export default function HistoryPage() {
  return (
    <>
      <TaskCatalog />
      <details className="local-task-records task-recovery">
        <summary>按任务 ID 找回</summary>
        <RecoveryForm />
      </details>
      <LocalTaskRecords />
    </>
  );
}
