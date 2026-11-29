"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchTaskActivity } from "../../lib/research-api";
import { ACTIVITY_LABELS, matchesActivityFilter, type ActivityFilter, type TaskActivityPage } from "../../lib/task-activity";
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
    <div className="task-activity-tools">
      <p className="tiny muted">任务状态变化时更新。刷新回到最近 30 条；更早记录按需加载。</p>
      <div className="task-activity-actions">
        <label className="task-activity-filter">活动类型
          <select className="control" value={filter} onChange={(event) => setFilter(event.target.value as ActivityFilter)}>
            <option value="all">全部活动</option>
            <option value="plan">任务方案</option>
            <option value="execution">执行状态</option>
            <option value="input">需要你补充</option>
            <option value="outcome">执行结果</option>
          </select>
        </label>
        <button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => void read()}>
          {busy ? "正在读取…" : "刷新活动"}
        </button>
      </div>
    </div>
    {error ? <p className="notice" role="alert">活动记录暂时无法读取。{page ? "下面保留上次读取的记录。" : "请刷新重试；任务状态读取保持独立。"}</p> : null}
    {visible.length ? <ol className="observation-list task-activity-list" aria-label="任务活动记录">
      {shown.map((item) => <li key={item.seq}>
        <time className="observation-time mono" dateTime={item.created_at}>
          {new Date(item.created_at).toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })}
        </time>
        <div className="observation-body">
          <strong>{ACTIVITY_LABELS[item.event_type]}</strong>
          {item.run_id && item.run_id !== page?.current_run_id ? <span className="tiny muted">此前执行</span> : null}
        </div>
      </li>)}
    </ol> : !busy && !error ? <p className="panel-empty">{page?.items.length ? "当前筛选没有匹配的活动记录。" : "还没有可展示的活动记录。"}</p> : null}
    {hiddenCount > 0 ? <button className="btn btn-ghost btn-sm" type="button" aria-expanded={expanded}
      onClick={() => setExpanded(true)}>查看全部记录（还有 {hiddenCount} 条）</button> : null}
    {!page && busy ? <p className="panel-empty" role="status">正在读取活动记录…</p> : null}
    {page?.next_before ? <button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => void read(page.next_before!)}>查看更早活动</button> : null}
  </Panel>;
}
