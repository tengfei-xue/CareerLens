import TaskCatalog from "../../../components/research/task-catalog";
import LocalTaskRecords from "../../../components/research/local-task-records";
import { Panel } from "../../../components/ui/page-header";
import RecoveryForm from "../../recovery-form";

export default function HistoryPage() {
  return (
    <>
      <TaskCatalog />
      <Panel title="按任务 ID 找回" caption="打开已知任务，查看当前进展。">
        <RecoveryForm />
      </Panel>
      <LocalTaskRecords />
    </>
  );
}
