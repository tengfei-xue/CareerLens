"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { forgetTask, readLedger, type LedgerEntry } from "../../lib/task-ledger";

export default function LocalTaskRecords() {
  const [entries, setEntries] = useState<LedgerEntry[]>([]);
  useEffect(() => { setEntries(readLedger()); }, []);
  return (
    <details className="local-task-records">
      <summary>本机打开记录（{entries.length}）</summary>
      <p className="muted tiny">仅保存在此浏览器中。移除记录不会删除服务端任务或成果。</p>
      {entries.length ? <ul>{entries.map((entry) => <li key={entry.taskId}>
        <Link href={`/research/${entry.taskId}${entry.kind === "plan" ? "/plan" : ""}`}>{entry.goal ?? entry.taskId}</Link>
        <button type="button" className="link-action" onClick={() => setEntries(forgetTask(entry.taskId))}
          aria-label={`从本机记录中移除 ${entry.goal ?? entry.taskId}`}>移除本机记录</button>
      </li>)}</ul> : <p className="tiny muted">此浏览器暂无打开记录。</p>}
    </details>
  );
}
