"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button } from "../ui/shadcn/button";
import { ConfirmDialog } from "../ui/overlays";
import { personalDeletionErrorMessage, personalDeletionSubmissionErrorMessage, requestDeletionPreview, requestPersonalDeletion, type DeletionBlocker, type PersonalDeletionPreview } from "../../lib/personal-deletion-api";

const PENDING_KEY = "cr-personal-deletion-pending-v2";
type PendingDeletion = { requestId: string; scopeBinding: string };

const BLOCKER_MESSAGES: Record<DeletionBlocker, string> = {
  tasks_must_stop: "还有未结束的面试准备，需要先结束任务。",
  model_request_in_flight: "模型仍在处理请求，需要等待请求结束并确认结果。",
  model_usage_requires_reconciliation: "部分模型用量尚未确认，需要先完成用量核对。",
  linked_sources_require_ownership_review: "部分背景关联了资料原文件，需要先确认文件归属与清理范围。",
  background_work_must_finish: "后台仍在处理或交接任务，需要等待处理结束后重新查询。",
};

const DATA_ACTION = "flex items-start justify-between gap-6 max-[720px]:flex-col max-[720px]:gap-3 max-[720px]:[&_button]:self-start";
const DATA_USE = "mt-4 m-0 grid gap-4 [&>div]:grid [&>div]:grid-cols-[minmax(0,220px)_minmax(0,1fr)] [&>div]:gap-x-6 [&>div]:gap-y-2 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] max-[720px]:[&_>div]:gap-y-1 [&_dt]:text-14 [&_dt]:font-(--weight-control) [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-13 [&_dd]:leading-(--line-prose) [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";
const RULE = "mt-5 border-t border-line-quiet pt-4";
const PROSE = "m-0 mb-2 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary [&:first-child]:mt-0 [&:last-child]:mb-0";
const CLEAN_RESULT = "text-13 leading-(--line-prose) text-success [overflow-wrap:anywhere] [&_strong]:mb-1 [&_strong]:block [&_strong]:font-(--weight-section) [&_code]:text-12 [&_code]:[overflow-wrap:anywhere] [&_p]:mt-1 [&_p:first-child]:mt-0";

export default function DeletionPreview() {
  const [preview, setPreview] = useState<PersonalDeletionPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [receipt, setReceipt] = useState<{ requestId: string; requestedAt: string; completedAt: string } | null>(null);
  const [retryRequestId, setRetryRequestId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const [storageReady, setStorageReady] = useState(false);
  const request = useRef<AbortController | null>(null);
  const deleteRequest = useRef<AbortController | null>(null);
  const pendingId = useRef<PendingDeletion | null>(null);
  const resultRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    try {
      const raw = sessionStorage.getItem(PENDING_KEY);
      const saved = raw ? JSON.parse(raw) : null;
      if (sessionStorage.getItem("cr-personal-deletion-pending-v1") || (saved &&
          (typeof saved.requestId !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(saved.requestId) ||
          typeof saved.scopeBinding !== "string" || !/^[a-f0-9]{64}$/.test(saved.scopeBinding)))) {
        setDeleteError("本浏览器保存的删除请求编号无效。请联系维护者核对服务端记录后再操作。");
      } else {
        pendingId.current = saved;
        setRetryRequestId(saved?.requestId ?? null);
        setStorageReady(true);
      }
    } catch { setDeleteError("无法保存删除请求编号。请允许本页面使用会话存储后刷新，以便安全核对删除结果。"); }
    return () => { request.current?.abort(); deleteRequest.current?.abort(); };
  }, []);
  useEffect(() => { if (deleting || receipt || retryRequestId) resultRef.current?.focus(); }, [deleting, receipt, retryRequestId]);

  async function check() {
    if (request.current || deleteRequest.current || pendingId.current) return;
    const controller = new AbortController();
    request.current = controller;
    setLoading(true); setError(""); setPreview(null);
    try {
      const result = await requestDeletionPreview(controller.signal);
      if (!controller.signal.aborted) setPreview(result);
    } catch (cause) {
      if (!controller.signal.aborted) setError(personalDeletionErrorMessage(cause));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  async function erase() {
    if (deleteRequest.current || request.current || !storageReady) return;
    if (!pendingId.current && (!confirmed || !acknowledged || !preview || preview.blockers.length)) return;
    const pending = pendingId.current ?? { requestId: crypto.randomUUID(), scopeBinding: preview!.scope_binding };
    const { requestId, scopeBinding } = pending;
    try { sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending)); }
    catch { setDeleteError("无法保存删除请求编号，本次未发送删除请求。请允许会话存储后重试。"); return; }
    pendingId.current = pending;
    setRetryRequestId(requestId);
    const controller = new AbortController();
    deleteRequest.current = controller;
    setDeleting(true); setDeleteError(""); setConfirmed(false); setReceipt(null); setPreview(null);
    try {
      const result = await requestPersonalDeletion(requestId, scopeBinding, controller.signal);
      if (!controller.signal.aborted) {
        setReceipt({ requestId: result.request_id, requestedAt: result.requested_at, completedAt: result.completed_at });
        pendingId.current = null;
        try { sessionStorage.removeItem(PENDING_KEY); } catch { /* Replaying a completed receipt is idempotent. */ }
        setRetryRequestId(null); setPreview(null); setConfirmed(false);
      }
    } catch (cause) {
      if (!controller.signal.aborted) {
        setRetryRequestId(requestId);
        setDeleteError(personalDeletionSubmissionErrorMessage(cause));
      }
    } finally {
      deleteRequest.current = null;
      if (!controller.signal.aborted) setDeleting(false);
    }
  }

  return <div className="mt-4">
    <div className={DATA_ACTION}>
      <div className="min-w-0"><h2 id="deletion-heading" className="m-0 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">删除服务端个人数据</h2><p id="deletion-description" className="m-0 mt-1 max-w-[78ch] text-12 leading-[1.55] text-ink-muted">先查询范围，确认后不可恢复。删除会在提交时再次检查任务和关联记录。</p></div>
      <Button variant="secondary" aria-describedby="deletion-description" aria-controls="deletion-preview" aria-expanded={Boolean(preview)} disabled={loading || deleting || Boolean(retryRequestId)} aria-busy={loading} onClick={check}>{loading ? "正在查询…" : error ? "重试查询" : preview ? "重新查询范围" : "查看删除范围"}</Button>
    </div>
    <div id="deletion-preview" aria-busy={loading}>
      {loading ? <p className="m-0 mt-4" role="status">正在读取数据数量与任务状态…</p> : null}
      {error ? <p className="block my-4 py-3 px-4 rounded-control bg-danger-tint text-(--color-notice-danger-ink) text-13 leading-normal mt-4" role="alert">{error}</p> : null}
      {preview ? <>
        <h3 className="mt-5 mb-3 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">当前数据范围</h3>
        <p className={PROSE} role="status">查询完成，未提交删除申请。统计时间：<time dateTime={preview.snapshot_at}>{new Date(preview.snapshot_at).toLocaleString("zh-CN", { hour12: false })}</time>。</p>
        <dl className={DATA_USE}>
          <div><dt>简历经历与目标岗位</dt><dd>{preview.counts.profile_versions} 个简历经历版本、{preview.counts.role_versions} 个岗位版本，包含历史版本。</dd></div>
          <div><dt>投递与复盘</dt><dd>{preview.counts.role_progress} 条岗位进度、{preview.counts.interview_reviews} 条面试复盘。</dd></div>
          <div><dt>每日练习与收藏</dt><dd>{preview.counts.preparation_drafts} 份准备草稿、{preview.counts.preparation_schedules} 份日程、{preview.counts.saved_resources} 条收藏，包含已移除记录。</dd></div>
          <div><dt>面试准备与报告</dt><dd>{preview.counts.tasks} 个任务、{preview.counts.task_answers} 组补充回答、{preview.counts.runs} 次执行、{preview.counts.reports} 份报告，以及相应进展和恢复记录。</dd></div>
          <div><dt>偏好与我的经历</dt><dd>{preview.counts.preferences} 份偏好设置；{preview.memory_availability === "installed" ? `${preview.counts.memories} 条经历` : "我的经历尚未启用"}。</dd></div>
        </dl>
        <h3 className="mt-5 mb-3 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">删除前需要处理</h3>
        {preview.blockers.length ? <><ul className="m-0 pl-5 text-13 leading-(--line-prose) text-ink-secondary">{preview.blockers.map((code) => <li key={code}>{BLOCKER_MESSAGES[code]}</li>)}</ul><p className={PROSE}><Link href="/research/history">查看面试准备 →</Link></p></> : <p className={PROSE}>本次查询未发现进行中的任务、后台处理、待确认用量或待核对文件。实际删除前仍需再次检查。</p>}
        <h3 className="mt-5 mb-3 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">不在本次范围内</h3>
        <p className={PROSE}>共享资料原文件与索引、其他成员的数据、本浏览器记录、已经下载的导出文件、外部服务留存和备份。查询不代表这些副本已被清理。</p>
        {preview.blockers.length === 0 && !retryRequestId ? <div className={DATA_ACTION + " " + RULE}>
          <p className="m-0 mb-3 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary">检查范围无误后，可删除本工作区内上述个人数据。此操作不可撤销。</p>
          <Button variant="destructive" disabled={deleting || loading || !storageReady} onClick={() => { setAcknowledged(false); setConfirmed(true); setDeleteError(""); }}>确认删除个人数据</Button>
        </div> : null}
      </> : null}
    </div>
    {receipt || deleting || deleteError || retryRequestId ? <div ref={resultRef} tabIndex={-1} className="mt-5 flex min-w-0 flex-col gap-4 outline-none pt-4 border-t border-line-quiet">
      {receipt ? <div className={CLEAN_RESULT} role="status" aria-live="polite">
        <strong>个人数据已删除</strong>
        <p>本工作区内属于你的预览范围数据已清除。共享资料、浏览器记录、已下载文件和外部副本不在本次范围内。</p>
        <p>请求编号：<code>{receipt.requestId}</code></p>
        <p>完成时间：<time dateTime={receipt.completedAt}>{new Date(receipt.completedAt).toLocaleString("zh-CN", { hour12: false })}</time></p>
      </div> : null}
      {deleting ? <p role="status" aria-live="polite">正在删除并核对结果，请勿新增或修改个人数据…</p> : null}
      {deleteError ? <p className="block my-4 py-3 px-4 rounded-control bg-danger-tint text-(--color-notice-danger-ink) text-13 leading-normal m-0" role="alert">{deleteError}</p> : null}
      {retryRequestId && !deleting ? <div className="mt-5 border-t border-line-quiet pt-4 [&_a]:text-13">
        <p className={PROSE}>有一项删除请求尚未确认结果。请勿新增或修改个人数据；重试会沿用原编号，完成尚未执行的删除或读取已完成回执。</p>
        <p>请求编号：<code>{retryRequestId}</code></p>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" onClick={() => void erase()}>使用原请求重试</Button>
        </div>
        <p><Link href="/research/history">查看并处理面试准备 →</Link></p>
      </div> : null}
    </div> : null}
    <ConfirmDialog open={confirmed} title="确认删除本工作区个人数据？" confirmLabel="永久删除个人数据" danger busy={deleting} confirmDisabled={!acknowledged} onClose={() => setConfirmed(false)} onConfirm={() => void erase()}>
      <p>此操作会删除预览中列出的个人背景、岗位、每日练习、收藏、任务、补充回答、报告、记录、偏好和我的经历；其他成员数据及共享资料原文件不受影响。</p>
      <p><strong>删除后无法恢复。</strong>操作会再次检查任务、模型请求、用量和关联记录；若状态已变化，将停止删除并说明原因。</p>
      <label className="mt-5 flex cursor-pointer items-start gap-3 text-14 leading-(--line-prose) [&>input]:m-0 [&>input]:mt-1 [&>input]:size-[18px] [&>input]:shrink-0 [&>input]:accent-action"><input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} />我已了解删除范围及不可恢复后果</label>
    </ConfirmDialog>
  </div>;
}
