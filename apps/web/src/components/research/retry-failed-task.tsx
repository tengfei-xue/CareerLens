"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, retryFailedTask, type ResearchStatus } from "../../lib/research-api";
import { retryView } from "../../lib/task-retry-view";
import { Button } from "../ui/shadcn";

const RETRY_REGION = "flex flex-wrap items-center justify-between gap-3 p-4 rounded-control bg-surface-row [&_h3]:m-0 [&_h3]:mb-2 [&_h3]:text-16 [&_h3]:font-(--weight-section) [&_h3]:leading-[1.35] [&_h3]:tracking-[-0.012em] [&_h3]:text-ink [&_p]:m-0 [&_p]:text-ink-secondary [&>p[role=status]]:basis-full";
const CONTROL_DIALOG = "w-[min(520px,calc(100%-32px))] max-h-[calc(100dvh-32px)] m-auto p-6 border border-line rounded-card bg-paper text-ink shadow-float overflow-y-auto backdrop:bg-[rgba(12,32,27,0.38)] [&_h2]:m-0 [&_h2]:mb-3 [&_h2]:text-20 [&_h2]:leading-[1.3] [&_h2]:tracking-[-0.015em] [&_p]:m-0 [&_p]:text-14 [&_p]:leading-[1.7] [&_p]:text-ink-secondary";

type RetryAttempt = { requestId: string; version: number; runId: string };

function storageKey(taskId: string): string {
  return `cr-task-retry-v1:${taskId}`;
}

function readAttempt(taskId: string): RetryAttempt | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey(taskId)) ?? "null");
    if (value && typeof value.requestId === "string" && Number.isSafeInteger(value.version) &&
        typeof value.runId === "string") return value;
  } catch {
    // A discarded browser recovery record never blocks a fresh request.
  }
  return null;
}

export default function RetryFailedTask({
  status,
  onRefresh,
  unavailable = false,
}: {
  status: ResearchStatus;
  onRefresh: () => void;
  unavailable?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const mounted = useRef(true);
  const submitting = useRef(false);
  const [attempt, setAttempt] = useState<RetryAttempt | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  function begin() {
    if (!status.current_run_id || !status.retry_available || unavailable) return;
    const retained = readAttempt(status.id);
    const next = retained?.version === status.version && retained.runId === status.current_run_id
      ? retained
      : { requestId: crypto.randomUUID(), version: status.version, runId: status.current_run_id };
    setMessage(null);
    setAttempt(next);
    dialog.current?.showModal();
  }

  function close() {
    dialog.current?.close();
    setAttempt(null);
  }

  async function confirm() {
    if (!attempt || submitting.current || unavailable) return;
    if (attempt.version !== status.version || attempt.runId !== status.current_run_id) {
      close();
      onRefresh();
      return;
    }
    submitting.current = true;
    setBusy(true);
    try {
      sessionStorage.setItem(storageKey(status.id), JSON.stringify(attempt));
    } catch {
      setMessage("浏览器无法保存本次请求编号，因此没有提交重试。请启用会话存储后再试。");
      setBusy(false);
      submitting.current = false;
      close();
      return;
    }
    try {
      const receipt = await retryFailedTask(
        status.id,
        attempt.version,
        attempt.runId,
        attempt.requestId,
      );
      sessionStorage.removeItem(storageKey(status.id));
      setMessage(`已创建第 ${receipt.generation} 次运行，正在回读最新状态。`);
      close();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        if (error.code === "TASK_VERSION_CONFLICT" || error.code === "TASK_RUN_CONFLICT" ||
            error.code === "RETRY_REQUEST_CONFLICT") {
          sessionStorage.removeItem(storageKey(status.id));
          setMessage("任务已经变化。请以刷新后的状态为准。");
        } else if (error.code === "TASK_RETRY_LIMIT") {
          sessionStorage.removeItem(storageKey(status.id));
          setMessage("这项任务已达到人工重试上限。可调整准备条件后新建任务。");
        } else if (error.code === "INTERACTION_ANSWERS_REQUIRED") {
          sessionStorage.removeItem(storageKey(status.id));
          setMessage("这项任务仍有未提交的补充经历，当前不能重新执行。");
        } else {
          sessionStorage.removeItem(storageKey(status.id));
          setMessage("当前执行结果不允许安全重试。原有记录不会被改动。");
        }
        close();
      } else {
        setMessage("重试结果尚未确认。已保留本次请求标识，可再次核对，系统不会创建重复运行。");
      }
    } finally {
      if (mounted.current) {
        setBusy(false);
        submitting.current = false;
        onRefresh();
      }
    }
  }

  const view = retryView(status.retry_available === true, message);
  if (view === "hidden") return null;

  if (view === "notice") {
    return (
      <section className={RETRY_REGION} aria-label="重新执行结果">
        <p className="text-12" role="status">{message}</p>
      </section>
    );
  }

  return (
    <section className={RETRY_REGION} aria-labelledby="retry-failed-task-title">
      <div>
        <h3 id="retry-failed-task-title" className="m-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">从本次失败继续</h3>
        <p>保留已确认的方案和已提交经历，以相同条件创建下一次运行。先前记录不会被覆盖。</p>
      </div>
      <Button size="sm" type="button" disabled={busy || unavailable}
        onClick={begin}>
        {busy ? "正在提交…" : "重新执行"}
      </Button>
      {message ? <p className="text-12" role="status">{message}</p> : null}

      <dialog ref={dialog} className={CONTROL_DIALOG}
        aria-labelledby="retry-dialog-title" onCancel={() => setAttempt(null)}
        onClose={() => setAttempt(null)}>
        <h2 id="retry-dialog-title" className="m-0 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">重新执行这次准备？</h2>
        <p>系统将使用原方案、原预算和已提交内容创建第 {(status.generation ?? 1) + 1} 次运行。
          失败记录与已有资料会继续保留。</p>
        {attempt && (attempt.version !== status.version || attempt.runId !== status.current_run_id)
          ? <p role="alert">任务状态已经更新，请关闭后重新读取。</p> : null}
        <div className="mt-6 flex flex-wrap justify-end gap-3">
          <Button variant="secondary" type="button" autoFocus onClick={close}>暂不重试</Button>
          <Button type="button" disabled={busy || unavailable}
            onClick={() => void confirm()}>{busy ? "正在创建运行…" : "确认重新执行"}</Button>
        </div>
      </dialog>
    </section>
  );
}
