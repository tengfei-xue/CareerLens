"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { fetchSchedule, importReportSchedule } from "../lib/preparation-schedule-api";
import { Button } from "./ui/shadcn";

export default function ReportPlanAction({ taskId }: { taskId: string }) {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [importedCount, setImportedCount] = useState<number | null>(null);
  const [error, setError] = useState("");

  async function addActions() {
    if (lock.current || importedCount !== null) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const current = await fetchSchedule();
      const saved = await importReportSchedule(current.revision, taskId);
      setImportedCount(saved.imported_count ?? 0);
    } catch (reason) {
      setError(`${reason instanceof Error ? reason.message : "暂时无法加入。"} 请先打开准备计划核对；再次加入不会重复添加已有行动。`);
    } finally {
      lock.current = false; setBusy(false);
    }
  }

  const added = importedCount !== null && importedCount > 0;
  return <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
    <Button variant="secondary" type="button" disabled={busy || importedCount !== null} onClick={() => void addActions()}>{busy ? "正在加入…" : added ? "已加入准备计划" : importedCount === 0 ? "未新增行动" : "加入准备计划"}</Button>
    {importedCount !== null || error ? <Link className="text-13 text-ink-secondary no-underline hover:text-action" href={added ? "/preparation?view=pending" : "/preparation?view=all"}>{added ? "去安排练习时间" : error ? "核对准备计划" : "查看准备计划"}</Link> : null}
    {importedCount !== null ? <p role="status" className="flex-basis-full text-13 leading-[1.6] m-0 max-w-[60ch] text-success">{added ? `已加入 ${importedCount} 项准备行动，待安排时间。` : "本次未新增行动；已有或已移除的建议保留了你的调整。"}</p> : null}
    {error ? <p role="alert" className="flex-basis-full text-13 leading-[1.6] m-0 max-w-[60ch] text-danger">{error}</p> : null}
  </div>;
}
