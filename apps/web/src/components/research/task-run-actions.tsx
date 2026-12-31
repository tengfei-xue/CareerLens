"use client";

import { useRef, useState } from "react";
import { RotateCw } from "lucide-react";
import { ConfirmDialog } from "../ui/overlays";
import { BTN_GHOST, BTN_PRIMARY } from "../ui/saas-surface";
import { cn } from "../ui/lib/utils";
import {
  ApiError, closeResearchTask, controlResearchTask, resumeResearchTask, retryFailedTask,
  type ResearchStatus,
} from "../../lib/research-api";

const FOCUS_RING = "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

export default function TaskRunActions({ status, resumeAvailable, onRefresh }: {
  status: ResearchStatus;
  resumeAvailable: boolean;
  onRefresh: () => void;
}) {
  const [choice, setChoice] = useState<"pause" | "cancel" | "resume" | "close" | "retry" | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const submitting = useRef(false);
  const retryIdentity = useRef<{ version: number; runId: string; requestId: string } | null>(null);
  const actions = status.available_actions;
  const offers = (action: string, legacy: boolean) => actions ? actions.includes(action) : legacy;
  const canPause = offers("pause", ["queued", "running"].includes(status.status));
  const canCancel = offers("cancel", ["queued", "running", "paused"].includes(status.status));
  const canResume = offers("resume", status.status === "paused") && resumeAvailable;
  const canClose = offers("close", status.status === "reconciling");
  const canRetry = offers("retry", status.status === "failed" && status.retry_available === true) && Boolean(status.current_run_id);
  const pending = (status.pause_requested && status.status !== "paused") || status.cancel_requested;

  function open(next: NonNullable<typeof choice>) {
    setMessage(null);
    if (next === "retry" && status.current_run_id) {
      const previous = retryIdentity.current;
      if (previous?.version !== status.version || previous.runId !== status.current_run_id) {
        retryIdentity.current = { version: status.version, runId: status.current_run_id, requestId: crypto.randomUUID() };
      }
    }
    setChoice(next);
  }

  async function confirm() {
    if (!choice || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setMessage(null);
    try {
      if (choice === "retry") {
        const attempt = retryIdentity.current;
        if (!attempt || attempt.version !== status.version || attempt.runId !== status.current_run_id) {
          throw new ApiError(409);
        }
        await retryFailedTask(status.id, attempt.version, attempt.runId, attempt.requestId);
        retryIdentity.current = null;
      } else if (choice === "resume") await resumeResearchTask(status.id, status.version);
      else if (choice === "close") await closeResearchTask(status.id, status.version);
      else await controlResearchTask(status.id, choice, status.version);
      setChoice(null);
      setMessage(choice === "retry" ? "已提交继续执行，正在读取最新状态。"
        : choice === "resume" ? "已提交继续执行，正在读取最新状态。"
        : choice === "pause" ? "已提交暂停请求，正在读取最新状态。"
        : choice === "close" ? "本次准备已结束，记录已保留。" : "已提交取消请求，正在读取最新状态。");
    } catch (cause) {
      if (choice === "retry" && !(cause instanceof ApiError && cause.status >= 500)) retryIdentity.current = null;
      setChoice(null);
      setMessage(cause instanceof ApiError && cause.status === 409
        ? "任务状态已经变化，请先读取最新状态再操作。"
        : cause instanceof ApiError && [403, 404, 422].includes(cause.status)
          ? "本次操作未被接受，请读取最新状态后重试。"
          : "操作结果暂未确认，请先读取最新状态，避免重复提交。");
    } finally {
      submitting.current = false;
      setBusy(false);
      onRefresh();
    }
  }

  const copy = choice === "cancel" ? { title: "取消当前准备任务？", body: "取消后本次任务不会生成报告，已保存的方案与记录会保留，不会自动重新执行。", label: "确认取消" }
    : choice === "pause" ? { title: "暂停这项准备？", body: "系统会在安全位置暂停，已保存的内容会保留。已经发出的请求可能仍在处理。", label: "确认暂停" }
    : choice === "resume" ? { title: "继续这项准备？", body: "将从已保存的进度继续执行，原任务与记录都会保留。", label: "确认继续" }
    : choice === "close" ? { title: "结束这次准备？", body: "这次结果尚未返回，无法生成报告。结束后会保留原记录，不会再次发送请求。", label: "确认结束" }
    : { title: "从中断处继续？", body: "保留已确认的方案和已提交内容，创建关联的下一次运行，原有记录不会被覆盖。", label: "确认继续" };

  const hasActions = canCancel || canPause || canResume || canRetry || canClose;
  return <>
    {hasActions ? <div className="flex flex-wrap items-center justify-end gap-2.5">
      {canCancel ? <button type="button" disabled={busy || pending} onClick={() => open("cancel")} className={cn("h-9 cursor-pointer rounded-lg border-0 bg-transparent px-3 text-[13px] font-medium text-slate-500 hover:bg-red-50 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-45", FOCUS_RING)}>取消任务</button> : null}
      {canPause ? <button type="button" disabled={busy || pending} onClick={() => open("pause")} className={cn(BTN_GHOST, "h-9 px-4 text-[13px] font-medium", FOCUS_RING)}>{pending ? "正在处理…" : "暂停"}</button> : null}
      {canResume ? <button type="button" disabled={busy} onClick={() => open("resume")} className={cn(BTN_PRIMARY, "h-9 px-5 text-[13px] font-medium", FOCUS_RING)}>继续执行</button> : null}
      {canRetry ? <button type="button" disabled={busy} onClick={() => open("retry")} className={cn(BTN_PRIMARY, "h-10 px-5 text-[13px] font-medium", FOCUS_RING)}><RotateCw className="size-3.5" />从中断处继续</button> : null}
      {canClose ? <button type="button" disabled={busy} onClick={() => open("close")} className={cn(BTN_GHOST, "h-9 px-4 text-[13px] font-medium", FOCUS_RING)}>结束这次准备</button> : null}
    </div> : null}
    {status.status === "paused" && !resumeAvailable ? <p className="m-0 mt-2 text-right text-[12px] text-slate-500">暂未核对到可继续的方案，请重新读取。</p> : null}
    {message ? <p className="m-0 mt-3 text-[12px] text-slate-600" role="status">{message}</p> : null}
    <ConfirmDialog open={choice !== null} title={copy.title} confirmLabel={copy.label} cancelLabel="再想想" danger={choice === "cancel" || choice === "close"} busy={busy} onConfirm={() => void confirm()} onClose={() => { if (!busy) setChoice(null); }}>
      <p>{copy.body}</p>
    </ConfirmDialog>
  </>;
}
