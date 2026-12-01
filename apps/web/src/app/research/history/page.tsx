"use client";

import { useEffect, useState } from "react";
import { Suspense } from "react";
import TaskCatalog, { SavedDrafts } from "../../../components/research/task-catalog";
import { fetchPreferences, type DisplayTimezone } from "../../../lib/preferences-api";
import { LoadingRegion } from "../../../components/ui/states";
import LocalTaskRecords from "../../../components/research/local-task-records";
import RecoveryForm from "../../recovery-form";

function DraftsPanel() {
  const [timezone, setTimezone] = useState<DisplayTimezone>("Asia/Shanghai");
  useEffect(() => {
    let active = true;
    void fetchPreferences().then((value) => { if (active) setTimezone(value.timezone); }).catch(() => {});
    return () => { active = false; };
  }, []);
  return <SavedDrafts timezone={timezone} />;
}

export default function HistoryPage() {
  return (
    <div className="grid min-w-0 gap-5 *:min-w-0">
      <Suspense fallback={<LoadingRegion label="正在读取准备任务…" />}><TaskCatalog /></Suspense>
      <div className="grid gap-4 max-md:gap-3">
        <DraftsPanel />
        <details className="task-recovery border-t border-line pt-5 max-md:pt-4 [&>summary]:cursor-pointer [&>summary]:text-13 [&>summary]:font-(--weight-section) [&>summary]:text-ink">
          <summary>按任务 ID 找回</summary>
          <RecoveryForm />
        </details>
        <LocalTaskRecords />
      </div>
    </div>
  );
}
