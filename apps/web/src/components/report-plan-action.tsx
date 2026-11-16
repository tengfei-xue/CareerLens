"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { fetchSchedule, importReportSchedule } from "../lib/preparation-schedule-api";

export default function ReportPlanAction({ taskId }: { taskId: string }) {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState("");

  async function addActions() {
    if (lock.current || result !== null) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const current = await fetchSchedule();
      const saved = await importReportSchedule(current.revision, taskId);
      setResult(saved.imported_count ? `已加入 ${saved.imported_count} 项准备行动。` : "本次未新增行动；已有或已移除的建议保留了你的调整。");
    } catch (reason) {
      setError(`${reason instanceof Error ? reason.message : "暂时无法加入。"} 请先打开准备计划核对；再次加入不会重复添加已有行动。`);
    } finally {
      lock.current = false; setBusy(false);
    }
  }

  return <div className="report-plan-action">
    <button className="btn btn-primary" type="button" disabled={busy || result !== null} onClick={() => void addActions()}>{busy ? "正在加入…" : result !== null ? "已加入准备计划" : "加入准备计划"}</button>
    {result !== null || error ? <Link className="link-action" href="/preparation">安排练习时间</Link> : null}
    {result !== null ? <p role="status">{result}练习完成情况由你记录。</p> : null}
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}
