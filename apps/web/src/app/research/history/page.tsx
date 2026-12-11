"use client";

import { useEffect, useState } from "react";
import { Suspense } from "react";
import TaskCatalog, { SavedDrafts } from "../../../components/research/task-catalog";
import { fetchPreferences, type DisplayTimezone } from "../../../lib/preferences-api";
import { LoadingRegion } from "../../../components/ui/states";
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
      <Suspense fallback={<LoadingRegion label="正在读取面试准备…" />}><TaskCatalog /></Suspense>
      <Surface labelledBy="drafts-heading" className="min-w-0">
        <SurfaceHead id="drafts-heading" title="还没开始的准备" note="填了一半先保存的准备会放在这里，点“继续准备”接着填，确认后才会开始执行。" />
        <div className="pt-1">
        <DraftsPanel />
        </div>
      </Surface>
    </div>
  );
}
