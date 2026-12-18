"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../ui/shadcn";
import Icon from "../ui/icon";
import { ErrorNotice, Skeleton } from "../ui/states";
import { cn } from "../ui/lib/utils";
import {
  changeScheduleItem,
  type Schedule,
  type ScheduleItem,
} from "../../lib/preparation-schedule-api";
import { practiceDetail, practiceLine } from "../../lib/practice-label";
import { homeBacklog, withItemStatus, type HomeToday } from "../../lib/home-workspace";

type Mutation = "complete" | "skip" | "reopen";
type Toast = { key: number; message: string; undo: { itemId: string; label: string } | null };

/* 报告建议的标题形如「面试练习 · 熟悉 Kafka」，前半段说明它出自报告的哪一部分。 */
function itemTags(item: ScheduleItem): string[] {
  const tags = [`${item.estimated_minutes} 分钟`];
  if (item.origin === "report") {
    const section = item.title.split(" · ")[0]!.trim();
    tags.push(section ? `报告建议 · ${section}` : "报告建议");
  } else {
    tags.push("自己添加");
  }
  return tags;
}

function UndoToast({ toast, onUndo, onDismiss }: { toast: Toast; onUndo: (itemId: string) => void; onDismiss: () => void }) {
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused) return;
    const timer = window.setTimeout(onDismiss, 10000);
    return () => window.clearTimeout(timer);
  }, [paused, onDismiss, toast.key]);
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-6 z-40 flex justify-center px-5">
      {/* 浮在内容之上，才用浮层阴影；指针和键盘停在上面时不自动消失。 */}
      <div
        className="pointer-events-auto flex max-w-full items-center gap-4 rounded-control border border-line bg-paper px-4 py-2.5 shadow-(--shadow-float)"
        onMouseEnter={() => setPaused(true)}
        onMouseLeave={() => setPaused(false)}
        onFocus={() => setPaused(true)}
        onBlur={() => setPaused(false)}
      >
        <p className="m-0 min-w-0 text-13 text-ink">{toast.message}</p>
        {toast.undo ? (
          <button
            type="button"
            className="inline-flex min-h-7 flex-none cursor-pointer items-center rounded-control px-2 text-13 font-(--weight-control) text-action-text hover:bg-action-tint hover:text-action-hover"
            onClick={() => toast.undo && onUndo(toast.undo.itemId)}
          >
            {toast.undo.label}
          </button>
        ) : null}
        <button
          type="button"
          aria-label="关闭提示"
          className="inline-flex size-7 flex-none cursor-pointer items-center justify-center rounded-control text-ink-muted hover:bg-surface-muted hover:text-ink"
          onClick={onDismiss}
        >
          <Icon name="close" size={14} />
        </button>
      </div>
    </div>
  );
}

/* 「今天的练习」：每项只有完成和跳过两个明确动作，都调用真实接口。
   界面先按预期结果更新，接口失败时整体回滚并说明失败，不假装成功。 */
export default function HomeTodayPractice({
  schedule,
  today,
  loading,
  failed,
  onRetry,
  onSchedule,
}: {
  schedule: Schedule | null;
  today: HomeToday | null;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  onSchedule: (next: Schedule) => void;
}) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<Mutation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const mutating = useRef(false);
  // 撤销必须基于此刻的最新计划：第一次请求可能已经让 revision 前进，
  // 拿着点击时的旧快照去撤销会被后端判为冲突，并把界面退回旧状态。
  const scheduleRef = useRef<Schedule | null>(schedule);
  useEffect(() => { scheduleRef.current = schedule; });
  const dismiss = useCallback(() => setToast(null), []);

  async function run(itemId: string, action: Mutation) {
    const current = scheduleRef.current;
    if (!current || mutating.current) return;
    mutating.current = true;
    const snapshot = current;
    setBusyId(itemId);
    setBusyAction(action);
    setError(null);
    setToast(null);
    onSchedule(withItemStatus(snapshot, itemId, action === "complete" ? "completed" : action === "skip" ? "skipped" : "accepted"));
    try {
      onSchedule(await changeScheduleItem(snapshot.revision, itemId, action));
      if (action === "reopen") {
        setToast({ key: Date.now(), message: "已撤销，练习重新打开。", undo: null });
      } else {
        const message = action === "complete" ? "已记为完成。" : "已跳过。";
        setToast({ key: Date.now(), message, undo: { itemId, label: action === "complete" ? "重新打开" : "撤销" } });
      }
    } catch (cause) {
      // 界面已经按预期结果改过，这里必须退回调用前的状态。
      onSchedule(snapshot);
      setError(cause instanceof Error && cause.message ? cause.message : "这次操作没有保存成功，请重新读取后再试。");
    } finally {
      mutating.current = false;
      setBusyId(null);
      setBusyAction(null);
    }
  }

  const items = today?.items ?? [];
  const pending = today?.pending ?? 0;
  const backlog = schedule ? homeBacklog(schedule) : 0;
  return (
    <section aria-labelledby="home-today-title" className="min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-2.5">
        <h2 id="home-today-title" className="flex items-baseline gap-2.5 text-20 font-(--weight-section) tracking-[-0.015em] text-ink">
          今天的练习
          {pending > 0 ? (
            <span className="rounded-tag bg-surface-muted px-2 py-0.5 text-12 font-(--weight-control) tabular-nums text-ink-secondary">
              {pending} 项待办
            </span>
          ) : items.length ? (
            <span className="rounded-tag bg-surface-muted px-2 py-0.5 text-12 font-(--weight-control) tabular-nums text-ink-secondary">
              已处理 {items.length} 项
            </span>
          ) : null}
        </h2>
        <Link
          className="inline-flex min-h-7 items-center gap-1 text-14 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
          href="/preparation"
        >
          全部练习<span aria-hidden="true">→</span>
        </Link>
      </div>

      {items.length ? (
        <ul className="m-0 list-none overflow-hidden rounded-card bg-paper p-0">
          {items.map((item) => {
            const resolved = item.status === "completed" || item.status === "skipped";
            const busy = busyId === item.id;
            const detail = practiceDetail(item);
            return (
              <li
                key={item.id}
                className={cn(
                  "grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-6 gap-y-2 px-6 py-4 [&+&]:border-t [&+&]:border-line-quiet",
                  resolved && "bg-surface-row",
                )}
              >
                <div className="min-w-0">
                  <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                    {itemTags(item).map((tag) => (
                      <span
                        key={tag}
                        className="rounded-tag bg-surface-muted px-1.5 py-0.5 text-12 tabular-nums text-ink-secondary"
                      >
                        {tag}
                      </span>
                    ))}
                    {item.status === "completed" ? (
                      <span className="inline-flex items-center gap-1 text-12 font-semibold text-success">
                        <Icon name="check" size={13} />
                        已完成
                      </span>
                    ) : null}
                    {item.status === "skipped" ? (
                      <span className="text-12 font-semibold text-ink-muted">已跳过</span>
                    ) : null}
                  </div>
                  <p
                    className={cn(
                      "m-0 mt-2 text-15 leading-[1.5] font-(--weight-control) [overflow-wrap:anywhere]",
                      resolved ? "text-ink-muted line-through" : "text-ink",
                    )}
                  >
                    {practiceLine(item)}
                  </p>
                  {detail || item.source_task_id ? (
                    <details className="disclosure mt-1 text-13 leading-[1.7] text-ink-secondary">
                      <summary>练习要点</summary>
                      {detail ? <p className="my-2 whitespace-pre-line [overflow-wrap:anywhere]">{detail}</p> : null}
                      {item.source_task_id ? (
                        <Link
                          className="text-12 font-(--weight-control) text-action-text no-underline hover:underline"
                          href={`/research/${item.source_task_id}/report`}
                        >
                          查看原报告
                        </Link>
                      ) : null}
                    </details>
                  ) : null}
                </div>
                <div className="flex flex-none items-center gap-2">
                  {resolved ? (
                    <Button
                      variant="quiet"
                      size="sm"
                      disabled={busyId !== null}
                      onClick={() => void run(item.id, "reopen")}
                      aria-label={`重新打开：${practiceLine(item)}`}
                    >
                      {busy ? "处理中…" : "重新打开"}
                    </Button>
                  ) : (
                    <>
                      <Button
                        variant="secondary"
                        size="sm"
                        className="border-transparent bg-action-tint hover:border-action hover:bg-action hover:text-white"
                        disabled={busyId !== null}
                        onClick={() => void run(item.id, "complete")}
                        aria-label={`完成：${practiceLine(item)}`}
                      >
                        {busy && busyAction === "complete" ? (
                          <span className="size-3 animate-spin rounded-full border-2 border-current border-r-transparent" aria-hidden="true" />
                        ) : (
                          <Icon name="check" size={14} />
                        )}
                        {busy && busyAction === "complete" ? "处理中…" : "完成"}
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        className="text-ink hover:border-action hover:text-action-hover"
                        disabled={busyId !== null}
                        onClick={() => void run(item.id, "skip")}
                        aria-label={`跳过：${practiceLine(item)}`}
                      >
                        {busy && busyAction === "skip" ? "处理中…" : "跳过"}
                      </Button>
                    </>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}

      {!items.length && !loading && !failed && schedule ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-card bg-paper px-6 py-5">
          <p className="m-0 text-14 text-ink-secondary">
            {backlog
              ? `今天还没有排定练习，另有 ${backlog} 项等着安排时间。`
              : "今天还没有排定练习。可以从报告里挑一项建议排进来。"}
          </p>
          <Button variant="secondary" asChild>
            <Link href="/preparation">去安排练习</Link>
          </Button>
        </div>
      ) : null}

      {!items.length && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取今天的练习" className="grid gap-2.5 rounded-card bg-paper px-6 py-5">
          <Skeleton className="h-3.5 w-[30%]" />
          <Skeleton className="h-4 w-[64%]" />
          <Skeleton className="h-3.5 w-[42%]" />
        </div>
      ) : null}

      {!items.length && !loading && failed ? (
        <div className="rounded-card bg-paper px-6 py-2">
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
            今天的练习没有读取成功。
          </ErrorNotice>
        </div>
      ) : null}

      {/* 一条已读到的计划里，操作失败只影响被点的那一项：列出失败原因并提供重读。 */}
      {error ? (
        <div className="mt-2">
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取安排</Button>}>
            {error}
          </ErrorNotice>
        </div>
      ) : null}

      {toast ? <UndoToast toast={toast} onUndo={(itemId) => void run(itemId, "reopen")} onDismiss={dismiss} /> : null}
    </section>
  );
}
