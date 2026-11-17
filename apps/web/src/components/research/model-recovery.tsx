"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchModelRecovery, recoverModelPublication } from "../../lib/research-api";
import { parseRecoveryAttempt, recoveryStorageKey, type ModelRecovery, type ModelRecoveryAttempt } from "../../lib/model-recovery";
import { ConfirmDialog } from "../ui/overlays";

const explanations: Record<ModelRecovery["reason"], string> = {
  ready: "分析结果已保存。系统可以重新核对引用资料和访问权限，再尝试发布成果。",
  unsupported: "这项任务不适用成果发布恢复。请根据当前任务状态选择下一步。",
  control_requested: "任务已有暂停或取消请求，当前不能恢复成果发布。",
  result_unknown: "模型请求的结果尚未确认。请保留原任务，由维护者核对请求和用量后处理，避免重复执行。",
  already_published: "成果已发布，请返回任务进展查看最新状态和成果。",
  not_stopped: "当前没有等待恢复的成果发布操作，请查看任务进展。",
  result_unavailable: "尚未核对到可复用的分析结果，当前不能恢复成果发布。",
};

export default function ModelPublicationRecovery({ taskId, version, runId, unavailable, onRefresh }: {
  taskId: string; version: number; runId: string | null; unavailable: boolean; onRefresh: () => void;
}) {
  const [state, setState] = useState<ModelRecovery | null>(null);
  const [pending, setPending] = useState<ModelRecoveryAttempt | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [storageError, setStorageError] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [choice, setChoice] = useState<ModelRecoveryAttempt | null>(null);
  const mounted = useRef(false);
  const epoch = useRef(0);
  const submitting = useRef(false);
  const result = useRef<HTMLParagraphElement>(null);
  const load = useCallback(async () => {
    const current = ++epoch.current;
    setLoading(true);
    setError(null);
    try {
      const value = await fetchModelRecovery(taskId);
      if (mounted.current && current === epoch.current) setState(value);
    } catch {
      if (mounted.current && current === epoch.current) setError("暂时无法核对恢复条件。请重新读取，已有请求编号会保留。");
    } finally { if (mounted.current && current === epoch.current) setLoading(false); }
  }, [taskId]);
  useEffect(() => {
    mounted.current = true;
    try {
      const raw = sessionStorage.getItem(recoveryStorageKey(taskId));
      if (raw !== null) setPending(parseRecoveryAttempt(JSON.parse(raw), taskId));
    } catch { setStorageError(true); }
    return () => { mounted.current = false; epoch.current += 1; };
  }, [taskId]);
  useEffect(() => { void load(); }, [load, version]);
  useEffect(() => { if (message) result.current?.focus(); }, [message]);

  const blocked = busy || unavailable || storageError;
  async function submit(attempt: ModelRecoveryAttempt) {
    if (submitting.current || blocked) return;
    submitting.current = true;
    try {
      sessionStorage.setItem(recoveryStorageKey(taskId), JSON.stringify(attempt));
    } catch { setStorageError(true); submitting.current = false; setChoice(null); return; }
    setPending(attempt);
    setChoice(null);
    setBusy(true);
    try {
      await recoverModelPublication(attempt);
      if (!mounted.current) return;
      sessionStorage.removeItem(recoveryStorageKey(taskId));
      setPending(null);
      setMessage("恢复请求已确认。系统会复用已保存的分析结果，重新核对资料并尝试发布；最终结果请查看任务进展。");
    } catch (failure) {
      if (!mounted.current) return;
      setMessage(failure instanceof ApiError && [403, 404, 409, 422].includes(failure.status)
        ? "服务端未接受本次操作。请读取最新状态；原请求编号已保留，核对时不会新建恢复请求。"
        : "恢复结果暂未确认。请使用原请求核对结果，避免另建任务或重复生成分析。");
    } finally {
      submitting.current = false;
      if (mounted.current) { setBusy(false); void load(); onRefresh(); }
    }
  }

  if (state?.reason === "unsupported" && !pending && !error && !storageError) return null;
  return <section className="task-controls" aria-label="成果发布恢复">
    <h3>成果发布</h3>
    <p className="tiny muted">{loading && !state ? "正在核对已保存的分析结果…" : state ? explanations[state.reason] : "恢复条件尚未读取。"}</p>
    {error ? <p role="alert">{error}</p> : null}
    {storageError ? <p role="alert">无法安全保存或读取本标签页的恢复编号，暂不可提交。请保留任务链接，并检查浏览器会话存储。</p> : null}
    {pending ? <p className="tiny muted">有一项恢复请求待核对。刷新不会自动提交，请沿用原请求确认结果。</p> : null}
    <div className="row">
      {pending ? <button className="btn btn-primary btn-sm" type="button" disabled={blocked} onClick={() => void submit(pending)}>{busy ? "核对中…" : "使用原请求核对结果"}</button>
        : state?.eligible ? <button className="btn btn-primary btn-sm" type="button" disabled={blocked || loading || !!error || state.run_id !== runId} onClick={() => {
          if (state.run_id && state.resume_no !== null) setChoice({ taskId, runId: state.run_id, resumeNo: state.resume_no, requestId: crypto.randomUUID() });
        }}>重新核对并发布成果</button> : null}
      <button className="btn btn-secondary btn-sm" type="button" disabled={busy || loading} onClick={() => void load()}>核对恢复条件</button>
    </div>
    {message ? <p ref={result} tabIndex={-1} role="status">{message}</p> : null}
    <ConfirmDialog open={!!choice} title="重新核对并发布成果？" confirmLabel="确认恢复发布" onClose={() => setChoice(null)}
      confirmDisabled={blocked || loading || !!error || !state?.eligible || state.run_id !== choice?.runId || state.resume_no !== choice?.resumeNo}
      onConfirm={() => { if (choice) void submit(choice); }}>
      <p>保留原任务与分析结果，重新检查引用资料和访问权限，通过后发布成果。本次恢复不会重新调用模型生成内容。</p>
      <p className="tiny muted">如果资料仍不可用，任务会保留结果并再次等待处理。恢复请求被接受不代表成果已经发布。</p>
    </ConfirmDialog>
  </section>;
}
