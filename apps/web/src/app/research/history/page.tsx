"use client";

import { useEffect, useState } from "react";
import { Suspense } from "react";
import TaskCatalog, { SavedDrafts } from "../../../components/research/task-catalog";
import { fetchPreferences, type DisplayTimezone } from "../../../lib/preferences-api";
import { LoadingRegion } from "../../../components/ui/states";
import LocalTaskRecords from "../../../components/research/local-task-records";
import RecoveryForm from "../../recovery-form";
import { Surface } from "../../../components/ui/page-header";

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
      <Surface labelledBy="drafts-heading">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-line-quiet px-5 py-3 max-md:px-4">
          <h2 id="drafts-heading" className="m-0 text-14 font-(--weight-section) text-ink">已保存的草案</h2>
          <span className="text-12 text-ink-muted">未开始的准备，可继续填写</span>
        </div>
        <div className="px-5 py-1 max-md:px-4">
          <DraftsPanel />
        </div>
        <details className="border-t border-line-quiet px-5 py-3 [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-ink-secondary [&>form]:mt-4">
          <summary>按任务 ID 找回</summary>
          <RecoveryForm />
        </details>
        <LocalTaskRecords />
      </Surface>
    </div>
  );
}
