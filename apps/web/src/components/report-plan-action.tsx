"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { fetchSchedule, importReportSchedule } from "../lib/preparation-schedule-api";
import { readableError } from "../lib/readable-error";
import { cn } from "./ui/lib/utils";
import { BTN_PRIMARY } from "./ui/saas-surface";
import { Button } from "./ui/shadcn";

/* compact：报告详情页页头用，与旁边的「导出 / 打印」同一行。
   页头只留按钮，进度计数由「建议行动」卡片自己展示；失败原因交给页面统一提示，
   按钮下面不再挂一行说明。 */
export default function ReportPlanAction({ taskId, compact = false, onImported, onFailed, importedTotal = null, legacyImportedTotal = 0, allImported = false }: {
  taskId: string;
  compact?: boolean;
  onImported?: () => void;
  onFailed?: (message: string) => void;
  importedTotal?: number | null;
  legacyImportedTotal?: number;
  allImported?: boolean;
}) {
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
      onImported?.();
    } catch (reason) {
      const message = `${readableError(reason, "暂时无法加入。")} 请先打开每日练习核对；再次加入不会重复添加已有练习。`;
      setError(message);
      onFailed?.(message);
    } finally {
      lock.current = false; setBusy(false);
    }
  }

  const added = importedCount !== null && importedCount > 0;
  const total = importedTotal ?? importedCount ?? legacyImportedTotal;
  const label = busy ? "正在加入…" : total > 0 ? "已加入每日安排" : importedCount === 0 ? "未新增练习" : "加入每日安排";
  if (compact) {
    return (
      <div className="flex min-w-0 items-center">
        <button
          type="button"
          disabled={busy || importedCount !== null || allImported}
          className={cn(
            allImported
              ? "h-[33px] cursor-default rounded-lg border border-slate-200 bg-slate-100 px-3.5 text-[12.5px] font-medium text-slate-500"
              : cn(BTN_PRIMARY, "h-[33px] px-3.5 text-[12.5px] font-medium focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]"),
          )}
          onClick={() => void addActions()}
        >
          {label}
        </button>
      </div>
    );
  }
  /* 操作和结果说明分成两行：说明单独占一行，按钮行保持紧凑。
     原来都挤在同一行 flex 里，说明一长就把页头标题挤成竖排。 */
  return <div className="flex min-w-0 max-w-[34rem] flex-col items-start gap-y-2">
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
    <Button type="button" disabled={busy || importedCount !== null} onClick={() => void addActions()}>{label}</Button>
    {importedCount !== null || error ? <Link className="text-13 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={added ? "/preparation?view=pending" : "/preparation?view=all"}>{added ? "去安排练习时间" : error ? "核对每日练习" : "查看每日练习"}</Link> : null}
    </div>
    {/* 没新增练习不是成功，用绿色会让用户以为事情办成了；中性色更贴切。 */}
    {importedCount !== null ? <p role="status" className={`m-0 text-13 leading-[1.6] ${added ? "text-success" : "text-ink-secondary"}`}>{added ? `已加入 ${importedCount} 项练习，待安排时间。` : "本次未新增练习；已有或已移除的建议保留了你的调整。"}</p> : null}
    {error ? <p role="alert" className="m-0 text-13 leading-[1.6] text-danger">{error}</p> : null}
  </div>;
}
