"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchModelRecovery, recoverModelPublication } from "../../lib/research-api";
import { parseRecoveryAttempt, recoveryStorageKey, type ModelRecovery, type ModelRecoveryAttempt } from "../../lib/model-recovery";
import { ConfirmDialog } from "../ui/overlays";
import { Button } from "../ui/shadcn";

const explanations: Record<ModelRecovery["reason"], string> = {
  ready: "分析结果已保存。系统可以重新核对引用资料和访问权限，再尝试发布报告。",
  unsupported: "这项任务不适用报告发布恢复。请根据当前任务状态选择下一步。",
  control_requested: "任务已有暂停或取消请求，当前不能恢复报告发布。",
  result_unknown: "模型请求的结果尚未确认。请保留原任务，由维护者核对请求和用量后处理，避免重复执行。",
  already_published: "报告已发布，请返回进度查看最新状态和报告。",
  not_stopped: "当前没有等待恢复的报告发布操作，请查看进度。",
  result_unavailable: "尚未核对到可复用的分析结果，当前不能恢复报告发布。",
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
  const [repairStorage, setRepairStorage] = useState(false);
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
      setMessage("恢复请求已确认。系统会复用已保存的分析结果，重新核对资料并尝试发布；最终结果请查看进度。");
    } catch (failure) {
      if (!mounted.current) return;
      if (failure instanceof ApiError && failure.code === "RESUME_GENERATION_CONFLICT") {
        // This exact key was authoritatively rejected for the displayed cycle.
        // Unknown network outcomes must retain their original key instead.
        try { sessionStorage.removeItem(recoveryStorageKey(taskId)); setPending(null); }
        catch { setStorageError(true); }
        setMessage("这项旧请求不适用于当前恢复轮次，已停止重试。请核对最新状态；如仍需恢复，请重新确认操作。");
      } else setMessage(failure instanceof ApiError && [403, 404, 409, 422].includes(failure.status)
        ? "服务端未接受本次操作。请读取最新状态；原请求编号已保留，核对时不会新建恢复请求。"
        : "恢复结果暂未确认。请使用原请求核对结果，避免另建任务或重复生成分析。");
    } finally {
      submitting.current = false;
      if (mounted.current) { setBusy(false); void load(); onRefresh(); }
    }
  }

  function repairLocalRecord() {
    if (busy || unavailable || loading || !state || state.run_id !== runId) return;
    try {
      const probe = `${recoveryStorageKey(taskId)}:probe`;
      sessionStorage.setItem(probe, "1");
      sessionStorage.removeItem(probe);
      sessionStorage.removeItem(recoveryStorageKey(taskId));
      setPending(null);
      setStorageError(false);
      setRepairStorage(false);
      setMessage("本地恢复记录已清理，正在重新核对服务端状态。本次操作没有提交恢复请求。");
      void load();
    } catch { setStorageError(true); setRepairStorage(false); }
  }

  // These reasons cannot become eligible on this run: unsupported and
  // result_unknown are terminal, and not_stopped means the run is not waiting
  // for publication recovery (for example, a failed run offering a retry).
  // Rendering them would contradict the action shown elsewhere on the page.
  if (state && ["unsupported", "result_unknown", "not_stopped"].includes(state.reason) &&
      !pending && !error && !storageError && !message) return null;
  return <section className="my-4" aria-label="报告发布恢复">
    <h3 className="m-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">报告发布</h3>
    <p className="mt-2">{loading && !state ? "正在核对已保存的分析结果…" : state ? explanations[state.reason] : "恢复条件尚未读取。"}</p>
    {error ? <p role="alert">{error}</p> : null}
    {storageError ? <p role="alert">无法安全保存或读取本标签页的恢复编号，暂不可提交。请保留任务链接，并检查浏览器会话存储。</p> : null}
    {pending ? <p className="mt-2 text-12 text-ink-muted">有一项恢复请求待核对。刷新不会自动提交，请沿用原请求确认结果。</p> : null}
    <div className="flex flex-wrap items-center gap-3">
      {pending ? <Button variant="default" size="sm" type="button" disabled={blocked} onClick={() => void submit(pending)}>{busy ? "核对中…" : "使用原请求核对结果"}</Button>
        : state?.eligible ? <Button variant="default" size="sm" type="button" disabled={blocked || loading || !!error || state.run_id !== runId} onClick={() => {
          if (state.run_id && state.resume_no !== null) setChoice({ taskId, runId: state.run_id, resumeNo: state.resume_no, requestId: crypto.randomUUID() });
        }}>重新核对并发布报告</Button> : null}
      <Button variant="secondary" size="sm" type="button" disabled={busy || loading} onClick={() => void load()}>核对恢复条件</Button>
      {storageError ? <Button variant="secondary" size="sm" type="button" disabled={busy || unavailable || loading || !state || state.run_id !== runId} onClick={() => setRepairStorage(true)}>修复本地恢复记录</Button> : null}
    </div>
    {message ? <p ref={result} tabIndex={-1} role="status">{message}</p> : null}
    <ConfirmDialog open={!!choice} title="重新核对并发布报告？" confirmLabel="确认恢复发布" onClose={() => setChoice(null)}
      confirmDisabled={blocked || loading || !!error || !state?.eligible || state.run_id !== choice?.runId || state.resume_no !== choice?.resumeNo}
      onConfirm={() => { if (choice) void submit(choice); }}>
      <p>保留原任务与分析结果，重新检查引用资料和访问权限，通过后发布报告。本次恢复不会重新调用模型生成内容。</p>
      <p className="text-12 text-ink-muted">如果资料仍不可用，任务会保留结果并再次等待处理。恢复请求被接受不代表报告已经发布。</p>
    </ConfirmDialog>
    <ConfirmDialog open={repairStorage} title="清理本标签页的恢复记录？" confirmLabel="清理并重新核对" onClose={() => setRepairStorage(false)}
      confirmDisabled={busy || unavailable || loading || !state || state.run_id !== runId} onConfirm={repairLocalRecord}>
      <p>只清理无法读取的本地编号，不撤销服务端已经接受的请求，也不会删除分析结果或自动恢复任务。</p>
      <p>清理后先核对当前状态；如果服务端仍允许恢复，需要你再次确认。浏览器存储仍不可用时会继续阻止提交。</p>
    </ConfirmDialog>
  </section>;
}
