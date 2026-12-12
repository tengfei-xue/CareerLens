"use client";

import { useEffect, useState } from "react";
import { Suspense } from "react";
import TaskCatalog, { SavedDrafts } from "../../../components/research/task-catalog";
import { fetchPreferences, type DisplayTimezone } from "../../../lib/preferences-api";
import { LoadingRegion } from "../../../components/ui/states";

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
      <DraftsPanel />
    </div>
  );
}
