"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, retryFailedTask, type ResearchStatus } from "../../lib/research-api";
import { retryView } from "../../lib/task-retry-view";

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
      <section className="retry-failed-task" aria-label="重新执行结果">
        <p className="tiny" role="status">{message}</p>
      </section>
    );
  }

  return (
    <section className="retry-failed-task" aria-labelledby="retry-failed-task-title">
      <div>
        <h3 id="retry-failed-task-title">从本次失败继续</h3>
        <p>保留已确认的方案和已提交经历，以相同条件创建下一次运行。先前记录不会被覆盖。</p>
      </div>
      <button className="btn btn-primary btn-sm" type="button" disabled={busy || unavailable}
        onClick={begin}>
        {busy ? "正在提交…" : "重新执行"}
      </button>
      {message ? <p className="tiny" role="status">{message}</p> : null}

      <dialog ref={dialog} className="task-control-dialog"
        aria-labelledby="retry-dialog-title" onCancel={() => setAttempt(null)}
        onClose={() => setAttempt(null)}>
        <h2 id="retry-dialog-title">重新执行这次准备？</h2>
        <p>系统将使用原方案、原预算和已提交内容创建第 {(status.generation ?? 1) + 1} 次运行。
          失败记录与已有资料会继续保留。</p>
        {attempt && (attempt.version !== status.version || attempt.runId !== status.current_run_id)
          ? <p role="alert">任务状态已经更新，请关闭后重新读取。</p> : null}
        <div className="row">
          <button className="btn btn-secondary" type="button" autoFocus onClick={close}>暂不重试</button>
          <button className="btn btn-primary" type="button" disabled={busy || unavailable}
            onClick={() => void confirm()}>{busy ? "正在创建运行…" : "确认重新执行"}</button>
        </div>
      </dialog>
    </section>
  );
}
