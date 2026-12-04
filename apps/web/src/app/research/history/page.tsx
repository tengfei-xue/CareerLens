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
    <div className="grid min-w-0 gap-11 *:min-w-0">
      <Suspense fallback={<LoadingRegion label="正在读取准备任务…" />}><TaskCatalog /></Suspense>
      <Surface labelledBy="drafts-heading" className="min-w-0 border-t border-line pt-8">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 pb-3">
          <h2 id="drafts-heading" className="m-0 text-20 font-(--weight-section) leading-[1.25] tracking-[-0.02em] text-ink">未开始的准备</h2>
          <span className="text-13 text-ink-muted">已保存的草案，可继续填写</span>
        </div>
        <DraftsPanel />
        <details className="mt-4 border-t border-line-quiet pt-3 [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-ink-secondary [&>form]:mt-4">
          <summary>按任务 ID 找回</summary>
          <RecoveryForm />
        </details>
        <details className="mt-2 border-t border-line-quiet pt-3 [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-ink-secondary">
          <summary>本机打开记录（只保存在这台电脑）</summary>
          <div className="mt-3"><LocalTaskRecords /></div>
        </details>
      </Surface>
    </div>
  );
}
