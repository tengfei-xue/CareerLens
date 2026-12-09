"use client";

import { useEffect, useState } from "react";
import { Suspense } from "react";
import TaskCatalog, { SavedDrafts } from "../../../components/research/task-catalog";
import { fetchPreferences, type DisplayTimezone } from "../../../lib/preferences-api";
import { LoadingRegion } from "../../../components/ui/states";
import LocalTaskRecords from "../../../components/research/local-task-records";
import RecoveryForm from "../../recovery-form";
import { Surface, SurfaceHead } from "../../../components/ui/page-header";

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
      <Suspense fallback={<LoadingRegion label="正在读取准备记录…" />}><TaskCatalog /></Suspense>
      <Surface labelledBy="drafts-heading" className="min-w-0">
        <SurfaceHead id="drafts-heading" title="还没开始的准备" />
        <div className="pt-1">
        <DraftsPanel />
        </div>
        <details className="mt-2 border-t border-line-quiet pt-3 [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-ink-secondary">
          <summary>找回旧任务与本机记录</summary>
          <div className="mt-3 grid gap-4">
            <div>
              <p className="m-0 mb-2 text-12 text-ink-muted">知道任务 ID 时可直接打开。</p>
              <RecoveryForm />
            </div>
            <div className="border-t border-line-quiet pt-3">
              <p className="m-0 mb-2 text-12 text-ink-muted">本机打开记录只保存在这台电脑。</p>
              <LocalTaskRecords />
            </div>
          </div>
        </details>
      </Surface>
    </div>
  );
}
