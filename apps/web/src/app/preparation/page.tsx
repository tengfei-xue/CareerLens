import PreparationScheduleWorkspace from "../../components/preparation-schedule-workspace";
import { Suspense } from "react";
import { LoadingRegion } from "../../components/ui/states";

export default function PreparationPage() { return <Suspense fallback={<LoadingRegion label="正在读取每日练习…" />}><PreparationScheduleWorkspace /></Suspense>; }
