"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { forgetTask, readLedger, type LedgerEntry } from "../../lib/task-ledger";

export default function LocalTaskRecords() {
  const [entries, setEntries] = useState<LedgerEntry[]>([]);
  useEffect(() => { setEntries(readLedger()); }, []);
  return (
    <details className="border-t border-line-quiet px-5 py-3.5 [&>summary]:cursor-pointer [&>summary]:text-13 [&>summary]:font-(--weight-section) [&>summary]:text-ink">
      <summary>本机打开记录（{entries.length}）</summary>
      <p className="mt-2 mb-0 text-12 text-ink-muted">仅保存在此浏览器中。移除记录不会删除服务端任务或成果。</p>
      {entries.length ? <ul className="m-0 list-none p-0">{entries.map((entry) => <li key={entry.taskId} className="flex items-baseline justify-between gap-4 py-3 border-b border-line">
        <Link className="[overflow-wrap:anywhere]" href={`/research/${entry.taskId}${entry.kind === "plan" ? "/plan" : ""}`}>{entry.goal ?? entry.taskId}</Link>
        <button type="button" className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover underline underline-offset-3 flex-none" onClick={() => setEntries(forgetTask(entry.taskId))}
          aria-label={`从本机记录中移除 ${entry.goal ?? entry.taskId}`}>移除本机记录</button>
      </li>)}</ul> : <p className="text-12 text-ink-muted">此浏览器暂无打开记录。</p>}
    </details>
  );
}
