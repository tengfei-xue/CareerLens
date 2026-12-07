import { Suspense } from "react";
import TaskCatalog from "../../components/research/task-catalog";
import { LoadingRegion } from "../../components/ui/states";

export default function ResultsPage() {
  return <Suspense fallback={<LoadingRegion label="正在读取报告…" />}><TaskCatalog resultsOnly /></Suspense>;
}
