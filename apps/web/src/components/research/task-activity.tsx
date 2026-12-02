"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchTaskActivity } from "../../lib/research-api";
import { ACTIVITY_LABELS, matchesActivityFilter, type ActivityFilter, type TaskActivityPage } from "../../lib/task-activity";
import { Button } from "../ui/shadcn";
import { Panel } from "../ui/page-header";

const PREVIEW_COUNT = 5;

export default function TaskActivity({ taskId, version }: { taskId: string; version: number | null }) {
  const [page, setPage] = useState<TaskActivityPage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const [expanded, setExpanded] = useState(false);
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

  const visible = page?.items.filter((item) => matchesActivityFilter(item, filter)) ?? [];
  const shown = expanded ? visible : visible.slice(0, PREVIEW_COUNT);
  const hiddenCount = visible.length - shown.length;
  return <Panel title="任务活动" caption="服务端保存的执行与方案记录；最近记录在前">
    <div className="flex items-center justify-between gap-3 mb-3 max-md:flex-col max-md:items-stretch">
      <p className="m-0 text-12 text-ink-muted">任务状态变化时更新。刷新回到最近 30 条；更早记录按需加载。</p>
      <div className="flex items-end gap-2 shrink-0 max-md:w-full">
        <label className="grid gap-1 flex-1 text-ink-secondary text-12">活动类型
          <select className="min-w-[132px] max-md:min-w-0 w-full py-2 pr-8 pl-2 rounded-control border border-line-strong bg-paper text-ink text-13 leading-normal outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" value={filter} onChange={(event) => setFilter(event.target.value as ActivityFilter)}>
            <option value="all">全部活动</option>
            <option value="plan">任务方案</option>
            <option value="execution">执行状态</option>
            <option value="input">需要你补充</option>
            <option value="outcome">执行结果</option>
          </select>
        </label>
        <Button className="shrink-0" variant="secondary" size="sm" type="button" disabled={busy} onClick={() => void read()}>
          {busy ? "正在读取…" : "刷新活动"}
        </Button>
      </div>
    </div>
    {error ? <p className="block my-4 rounded-control border-l-3 border-l-danger bg-danger-tint px-4 py-3 text-13 leading-normal text-(--color-notice-danger-ink)" role="alert">活动记录暂时无法读取。{page ? "下面保留上次读取的记录。" : "请刷新重试；任务状态读取保持独立。"}</p> : null}
    {visible.length ? <ol className="m-0 flex list-none flex-col p-0" aria-label="任务活动记录">
      {shown.map((item) => <li className="flex items-start gap-3 border-b border-line-quiet py-2 last:border-b-0" key={item.seq}>
        <time className="w-[96px] shrink-0 pt-1 font-mono text-12 text-ink-muted whitespace-normal" dateTime={item.created_at}>
          {new Date(item.created_at).toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })}
        </time>
        <div className="min-w-0 flex flex-wrap items-center gap-2">
          <strong className="text-13 font-(--weight-section)">{ACTIVITY_LABELS[item.event_type]}</strong>
          {item.run_id && item.run_id !== page?.current_run_id ? <span className="text-12 text-ink-muted">此前执行</span> : null}
        </div>
      </li>)}
    </ol> : !busy && !error ? <p className="m-0 py-5 text-13 text-ink-secondary">{page?.items.length ? "当前筛选没有匹配的活动记录。" : "还没有可展示的活动记录。"}</p> : null}
    {hiddenCount > 0 ? <Button className="w-fit" variant="ghost" size="sm" type="button" aria-expanded={expanded}
      onClick={() => setExpanded(true)}>查看全部记录（还有 {hiddenCount} 条）</Button> : null}
    {!page && busy ? <p className="m-0 py-5 text-13 text-ink-secondary" role="status">正在读取活动记录…</p> : null}
    {page?.next_before ? <Button className="shrink-0" variant="secondary" size="sm" type="button" disabled={busy} onClick={() => void read(page.next_before!)}>查看更早活动</Button> : null}
  </Panel>;
}
