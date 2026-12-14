"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, closeResearchTask, controlResearchTask, resumeResearchTask, type ResearchStatus } from "../../lib/research-api";
import { Button } from "../ui/shadcn";

export default function TaskControls({ status, onRefresh, resumeAvailable = false, unavailable = false }: { status: ResearchStatus; onRefresh: () => void; resumeAvailable?: boolean; unavailable?: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const submitting = useRef(false);
  const mounted = useRef(true);
  const [choice, setChoice] = useState<{ action: "pause" | "cancel" | "resume" | "close"; version: number } | null>(null);
  const [attempt, setAttempt] = useState<{ version: number; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { if (choice) dialog.current?.showModal(); }, [choice]);
  const pending = (status.pause_requested && status.status !== "paused") || status.cancel_requested;
  const blocked = unavailable || busy || attempt?.version === status.version || pending;
  const canPause = ["queued", "running"].includes(status.status);
  const canCancel = ["queued", "running", "paused"].includes(status.status);
  const canResume = resumeAvailable && status.status === "paused";
  const canClose = status.status === "reconciling";

  function close() { dialog.current?.close(); setChoice(null); }
  async function confirm() {
    if (!choice || submitting.current || blocked) return;
    if (choice.version !== status.version) { close(); onRefresh(); return; }
    submitting.current = true;
    setBusy(true);
    const selected = choice;
    let message: string;
    try {
      if (selected.action === "resume") await resumeResearchTask(status.id, selected.version);
      else if (selected.action === "close") await closeResearchTask(status.id, selected.version);
      else await controlResearchTask(status.id, selected.action, selected.version);
      message = selected.action === "resume" ? "继续执行请求已提交，正在核对执行状态。"
        : selected.action === "close" ? "本次准备已结束，记录已保留。"
          : selected.action === "pause" ? "暂停请求已提交，正在核对执行状态。" : "取消请求已提交，正在核对执行状态。";
    } catch (error) {
      message = error instanceof ApiError && error.status === 409
        ? "任务状态已变化或当前无法执行此操作，请先读取最新状态。"
        : error instanceof ApiError && [403, 404, 422].includes(error.status)
          ? "本次操作未获服务端接受，请核对任务和访问权限。"
          : "操作结果暂未确认。请读取最新状态，避免重复提交。";
    }
    if (!mounted.current) return;
    close();
    setAttempt({ version: selected.version, message });
    setBusy(false);
    submitting.current = false;
    onRefresh();
  }

  if (!canPause && !canCancel && !canResume && !canClose && !attempt) return null;
  return <section className="my-4" aria-label="任务操作">
    <div className="flex flex-wrap items-center gap-3">
      {canResume ? <Button variant="default" size="sm" type="button" disabled={blocked} onClick={() => setChoice({ action: "resume", version: status.version })}>继续执行</Button> : null}
      {canPause ? <Button variant="secondary" size="sm" type="button" disabled={blocked} onClick={() => setChoice({ action: "pause", version: status.version })}>暂停任务</Button> : null}
      {canCancel ? <Button variant="secondary" size="sm" type="button" disabled={blocked} onClick={() => setChoice({ action: "cancel", version: status.version })}>取消任务</Button> : null}
      {canClose ? <Button variant="secondary" size="sm" type="button" disabled={blocked} onClick={() => setChoice({ action: "close", version: status.version })}>结束这次准备</Button> : null}
      {attempt && !busy ? <Button variant="secondary" size="sm" type="button" onClick={onRefresh}>读取最新状态</Button> : null}
    </div>
    <p className="mt-2 text-12 text-ink-muted" role="status">{busy ? "正在提交操作…" : canClose
      ? "这次分析结果没有返回，无法再生成报告。结束本次准备会保留记录与费用凭据，不会再次调用模型。"
      : status.cancel_requested && status.status !== "cancelled"
      ? "已收到取消请求，等待执行进程在安全位置停止。"
      : status.pause_requested && status.status !== "paused"
        ? "已收到暂停请求，等待执行进程在安全位置暂停。"
        : attempt?.version === status.version ? attempt.message
          : "暂停或取消会保留已有记录；已发出的外部请求可能仍在处理。"}</p>
    <dialog ref={dialog} className="w-[min(520px,calc(100%-32px))] max-h-[calc(100dvh-32px)] m-auto p-6 rounded-card border border-line bg-paper text-ink shadow-float overflow-y-auto backdrop:bg-[rgba(12,32,27,0.38)]" aria-labelledby="task-control-title" onCancel={() => setChoice(null)} onClose={() => setChoice(null)}>
      <h2 id="task-control-title" className="m-0 mb-3 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">{choice?.action === "resume" ? "继续这项任务？" : choice?.action === "close" ? "结束这次准备？" : choice?.action === "pause" ? "暂停这项任务？" : "取消这项任务？"}</h2>
      <p className="m-0 text-14 leading-[1.7] text-ink-secondary">{choice?.action === "resume" ? "系统会从已保存的进度继续本次执行，保留原任务与记录。提交后请以更新后的任务状态为准。" : choice?.action === "close" ? "这次分析结果没有返回，无法再生成报告。结束后任务标记为未完成，记录与费用凭据保留，不会再次调用模型。" : <>{choice?.action === "pause" ? "系统会在安全位置暂停，并保留已完成的记录。" : "系统会请求停止本次执行，保留已有记录。取消后不会自动重新执行。"} 已发出的外部请求可能继续处理，请以更新后的任务状态为准。</>}</p>
      {choice && choice.version !== status.version ? <p role="alert">任务状态已更新，请关闭后重新选择操作。</p> : null}
      <div className="mt-6 flex flex-wrap justify-end gap-3">
        <Button variant="secondary" type="button" autoFocus onClick={close}>暂不操作</Button>
        <Button type="button" disabled={busy || blocked || choice?.version !== status.version} onClick={() => void confirm()}>{choice?.action === "resume" ? "确认继续执行" : choice?.action === "close" ? "确认结束" : choice?.action === "pause" ? "确认暂停" : "确认取消任务"}</Button>
      </div>
    </dialog>
  </section>;
}
