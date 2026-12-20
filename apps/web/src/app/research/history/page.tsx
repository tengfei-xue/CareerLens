import { Suspense } from "react";
import HistoryTable from "../../../components/research/history-table";
import { LoadingRegion } from "../../../components/ui/states";

export default function HistoryPage() {
  return (
    <Suspense fallback={<LoadingRegion label="正在读取准备记录…" />}><HistoryTable /></Suspense>
  );
}
