"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { goalSubject } from "../../lib/goal-label";
import { forgetTask, readLedger, type LedgerEntry } from "../../lib/task-ledger";
import { Surface, SurfaceHead } from "../ui/page-header";

function openedAt(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(date);
}

function recordTitle(entry: LedgerEntry): string {
  return entry.goal ? goalSubject(entry.goal) : `任务 ${entry.taskId.slice(0, 8)}`;
}

export default function LocalTaskRecords() {
  const [entries, setEntries] = useState<LedgerEntry[]>([]);
  useEffect(() => { setEntries(readLedger()); }, []);
  return <Surface labelledBy="local-records-heading">
    <SurfaceHead id="local-records-heading" title="本机打开记录"
      note={`${entries.length} 条 · 仅保存在此浏览器，移除不会删除服务端任务`} />
    {entries.length ? <ul className="m-0 list-none p-0">{entries.map((entry) => <li key={entry.taskId} className="flex min-w-0 items-baseline justify-between gap-4 border-b border-line-quiet py-2.5 last:border-b-0">
      <Link className="min-w-0 text-13 leading-[1.45] text-ink no-underline hover:text-action [overflow-wrap:anywhere]" href={`/research/${entry.taskId}${entry.kind === "plan" ? "/plan" : ""}`}>
        <span className="block">{recordTitle(entry)}</span>
        <span className="mt-0.5 block text-11 tabular-nums text-ink-muted">任务 {entry.taskId.slice(0, 8)}{openedAt(entry.lastOpenedAt) ? ` · ${openedAt(entry.lastOpenedAt)}` : ""}</span>
      </Link>
      <button type="button" className="min-h-0 flex-none cursor-pointer border-0 bg-none px-0 py-1 text-12 font-(--weight-control) text-ink-muted underline underline-offset-3 hover:text-danger" onClick={() => setEntries(forgetTask(entry.taskId))}
        aria-label={`从本机记录中移除 ${recordTitle(entry)}`}>移除</button>
    </li>)}</ul> : <p className="m-0 py-3 text-13 text-ink-muted">此浏览器暂无打开记录。</p>}
  </Surface>;
}
