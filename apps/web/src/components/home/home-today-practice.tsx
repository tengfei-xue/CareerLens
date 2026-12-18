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

/* 副信息压成一行纯文本：只说耗时和这条练习的来历，不堆灰底胶囊。 */
function itemMeta(item: ScheduleItem): string {
  return `${item.estimated_minutes} 分钟 · ${item.origin === "report" ? "报告建议" : "自己添加"}`;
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
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="home-today-title" className="flex items-baseline gap-2.5 text-20 font-(--weight-section) tracking-[-0.015em] text-ink">
          今天的练习
          {pending > 0 ? (
            <span className="text-13 font-normal tabular-nums text-ink-muted">
              {pending} 项待办
            </span>
          ) : items.length ? (
            <span className="text-13 font-normal tabular-nums text-ink-muted">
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
        <ul className="m-0 mt-2 list-none p-0">
          {items.map((item) => {
            const resolved = item.status === "completed" || item.status === "skipped";
            const busy = busyId === item.id;
            const detail = practiceDetail(item);
            return (
              <li
                key={item.id}
                className={cn(
                  "grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-6 gap-y-2 border-b border-line-subtle py-4",
                  "last:border-b-0",
                )}
              >
                <div className="min-w-0">
                  {/* 行动句只占一行：长句在首页截断，完整内容在「要点」里。 */}
                  <p
                    className={cn(
                      "m-0 truncate text-15 leading-[1.5] font-(--weight-control)",
                      resolved ? "text-ink-muted line-through" : "text-ink",
                    )}
                    title={practiceLine(item)}
                  >
                    {practiceLine(item)}
                  </p>
                  <div className="mt-1 flex min-w-0 items-center gap-x-3 text-13 tabular-nums text-ink-muted">
                    <span>{itemMeta(item)}</span>
                    {item.status === "completed" ? (
                      <span className="inline-flex items-center gap-1 font-(--weight-control) text-success">
                        <Icon name="check" size={13} />
                        已完成
                      </span>
                    ) : null}
                    {item.status === "skipped" ? (
                      <span className="font-(--weight-control)">已跳过</span>
                    ) : null}
                    {detail || item.source_task_id ? (
                      /* 「要点」收在副信息这一行里，默认不占额外行高；展开后正文在剩余宽度里换行。 */
                      <details className="disclosure min-w-0 flex-1">
                        <summary>要点</summary>
                        {detail ? <p className="my-2 max-w-[62ch] whitespace-pre-line leading-[1.7] [overflow-wrap:anywhere]">{detail}</p> : null}
                        {item.source_task_id ? (
                          <Link
                            className="text-13 font-(--weight-control) text-action-text no-underline hover:underline"
                            href={`/research/${item.source_task_id}/report`}
                          >
                            查看原报告
                          </Link>
                        ) : null}
                      </details>
                    ) : null}
                  </div>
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
                        variant="quiet"
                        size="sm"
                        /* 「跳过」是弱化操作：给灰字，不与「完成」争强调色。 */
                        className="text-ink-muted hover:bg-surface-muted hover:text-ink"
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
        <div className="mt-2 flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 py-5">
          <p className="m-0 text-14 text-ink-secondary">
            {backlog
              ? `今天还没有排定练习，另有 ${backlog} 项等着安排时间。`
              : "今天还没有排定练习。可以从报告里挑一项建议排进来。"}
          </p>
          <Link
            className="inline-flex min-h-(--control-h-inline) items-center text-14 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
            href="/preparation"
          >
            去安排练习<span aria-hidden="true">→</span>
          </Link>
        </div>
      ) : null}

      {!items.length && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取今天的练习" className="mt-2 grid gap-2.5 py-5">
          <Skeleton className="h-3.5 w-[30%]" />
          <Skeleton className="h-4 w-[64%]" />
          <Skeleton className="h-3.5 w-[42%]" />
        </div>
      ) : null}

      {!items.length && !loading && failed ? (
        <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
          今天的练习没有读取成功。
        </ErrorNotice>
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
