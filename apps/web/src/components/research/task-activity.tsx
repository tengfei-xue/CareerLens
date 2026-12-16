"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchTaskActivity } from "../../lib/research-api";
import { ACTIVITY_LABELS, matchesActivityFilter, type ActivityFilter, type TaskActivityPage } from "../../lib/task-activity";
import { Button } from "../ui/shadcn";
import { Panel } from "../ui/page-header";

export default function TaskActivity({ taskId, version }: { taskId: string; version: number | null }) {
  const [page, setPage] = useState<TaskActivityPage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const epoch = useRef(0);
  const read = useCallback(async (before?: number) => {
    const current = ++epoch.current;
    setBusy(true);
    setError(false);
    try {
      const next = await fetchTaskActivity(taskId, before);
      if (current !== epoch.current) return;
      setPage((previous) => before !== undefined && previous?.next_before === before
        ? { ...next, items: [...previous.items, ...next.items] } : next);
    } catch {
      if (current === epoch.current) setError(true);
    } finally {
      if (current === epoch.current) setBusy(false);
    }
  }, [taskId]);

  useEffect(() => {
    void read();
    return () => { epoch.current += 1; };
  }, [read, version]);

  const items = page?.items ?? [];
  const visible = items.filter((item) => matchesActivityFilter(item, filter));
  const filterClass = "h-(--control-h) rounded-control bg-surface-muted pl-2 pr-7 text-12 text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25";
  return <Panel title="任务活动"
    headAction={items.length ? <span className="text-12 tabular-nums text-ink-muted">共 {items.length} 条</span> : null}>
    {error ? <p className="block my-4 rounded-control bg-danger-tint px-4 py-3 text-13 leading-normal text-(--color-notice-danger-ink)" role="alert">活动记录暂时无法读取。{page ? "下面保留上次读取的记录。" : "请刷新重试；任务状态读取保持独立。"}</p> : null}
    {!page && busy ? <p className="m-0 py-5 text-13 text-ink-secondary" role="status">正在读取活动记录…</p> : null}
    {page ? <details className="mt-1">
      <summary className="w-fit cursor-pointer text-13 font-(--weight-control) text-action-text hover:text-action-hover hover:underline">查看执行记录</summary>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor={`activity-filter-${taskId}`}>活动类型</label>
        <select id={`activity-filter-${taskId}`} className={filterClass} value={filter} onChange={(event) => setFilter(event.target.value as ActivityFilter)}>
          <option value="all">全部活动</option>
          <option value="plan">方案</option>
          <option value="execution">执行状态</option>
          <option value="input">需要你补充</option>
          <option value="outcome">执行结果</option>
        </select>
        <Button className="shrink-0" variant="secondary" size="sm" type="button" disabled={busy} onClick={() => void read()}>
          {busy ? "正在读取…" : "刷新"}
        </Button>
      </div>
      {visible.length ? <ol className="m-0 mt-3 flex list-none flex-col p-0" aria-label="任务活动记录">
        {visible.map((item) => <li className="flex items-start gap-3 border-b border-line-quiet py-2 last:border-b-0" key={item.seq}>
          <time className="w-[128px] shrink-0 pt-0.5 text-12 tabular-nums text-ink-muted whitespace-nowrap" dateTime={item.created_at}>
            {new Date(item.created_at).toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false })}
          </time>
          <div className="min-w-0 flex flex-wrap items-center gap-2">
            <strong className="text-13 font-(--weight-section)">{ACTIVITY_LABELS[item.event_type]}</strong>
            {item.run_id && item.run_id !== page.current_run_id ? <span className="text-12 text-ink-muted">此前执行</span> : null}
          </div>
        </li>)}
      </ol> : !busy && !error ? <p className="m-0 py-5 text-13 text-ink-secondary">{items.length ? "当前筛选没有匹配的活动记录。" : "还没有可展示的活动记录。"}</p> : null}
      {page.next_before ? <Button className="shrink-0 mt-3" variant="secondary" size="sm" type="button" disabled={busy} onClick={() => void read(page.next_before!)}>查看更早活动</Button> : null}
    </details> : null}
  </Panel>;
}
