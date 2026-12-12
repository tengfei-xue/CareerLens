"use client";

import { useRef, useState } from "react";
import { ApiError, removeFailedTask, type ResearchStatus } from "../../lib/research-api";
import { forgetTask } from "../../lib/task-ledger";
import { Button } from "../ui/shadcn";

const CONTROL_DIALOG = "w-[min(520px,calc(100%-32px))] max-h-[calc(100dvh-32px)] m-auto p-6 border border-line rounded-card bg-paper text-ink shadow-float overflow-y-auto backdrop:bg-[rgba(12,32,27,0.38)] [&_h2]:m-0 [&_h2]:mb-3 [&_h2]:text-20 [&_h2]:leading-[1.3] [&_h2]:tracking-[-0.015em] [&_p]:m-0 [&_p]:text-14 [&_p]:leading-[1.7] [&_p]:text-ink-secondary";

export default function RemoveFailedTask({
  status,
  onRefresh,
  unavailable = false,
}: {
  status: ResearchStatus;
  onRefresh: () => void;
  unavailable?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const removable = status.status === "failed" || status.status === "cancelled";
  if (!removable && !message) return null;

  async function confirm() {
    if (submitting.current || unavailable) return;
    submitting.current = true;
    setBusy(true);
    try {
      await removeFailedTask(status.id, status.version);
      forgetTask(status.id);
      setMessage("已从列表移除。执行记录与费用台账仍保留在服务端。");
      dialog.current?.close();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setMessage("任务状态已变化，请以刷新后的状态为准。");
        dialog.current?.close();
      } else {
        setMessage("移除没有完成，请稍后重试；任务记录未被改动。");
      }
    } finally {
      setBusy(false);
      submitting.current = false;
      onRefresh();
    }
  }

  return (
    <section className="min-w-0" aria-label="从列表移除">
      {message ? <p className="m-0 text-12 text-ink-secondary" role="status">{message}</p> : (
        <Button variant="secondary" size="sm" type="button" disabled={unavailable || busy}
          onClick={() => { setMessage(null); dialog.current?.showModal(); }}>
          从列表移除
        </Button>
      )}
      <dialog ref={dialog} className={CONTROL_DIALOG} aria-labelledby="remove-task-dialog-title">
        <h2 id="remove-task-dialog-title" className="m-0 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">从列表移除这项任务？</h2>
        <p>
          移除后它不再出现在面试准备列表；执行记录、失败原因与费用台账仍保留在服务端，不会删除。
        </p>
        <div className="mt-6 flex flex-wrap justify-end gap-3">
          <Button variant="secondary" type="button" autoFocus onClick={() => dialog.current?.close()}>先不移除</Button>
          <Button type="button" disabled={busy || unavailable} onClick={() => void confirm()}>{busy ? "移除中…" : "确认移除"}</Button>
        </div>
      </dialog>
    </section>
  );
}
