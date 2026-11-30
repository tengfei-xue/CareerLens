"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ConfirmDialog } from "../ui/overlays";
import { personalDeletionErrorMessage, personalDeletionSubmissionErrorMessage, requestDeletionPreview, requestPersonalDeletion, type DeletionBlocker, type PersonalDeletionPreview } from "../../lib/personal-deletion-api";

const PENDING_KEY = "cr-personal-deletion-pending-v2";
type PendingDeletion = { requestId: string; scopeBinding: string };

const BLOCKER_MESSAGES: Record<DeletionBlocker, string> = {
  tasks_must_stop: "还有未结束的准备任务，需要先结束任务。",
  model_request_in_flight: "模型仍在处理请求，需要等待请求结束并确认结果。",
  model_usage_requires_reconciliation: "部分模型用量尚未确认，需要先完成用量核对。",
  linked_sources_require_ownership_review: "部分背景关联了资料原文件，需要先确认文件归属与清理范围。",
  background_work_must_finish: "后台仍在处理或交接任务，需要等待处理结束后重新查询。",
};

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

  return <div className="settings-deletion">
    <div className="settings-data-action">
      <div><strong>删除服务端个人数据</strong><p id="deletion-description">先查看当前工作区中属于你的数据和需要处理的事项。删除会在提交时再次检查任务和关联记录。</p></div>
      <button type="button" className="btn btn-secondary" aria-describedby="deletion-description" aria-controls="deletion-preview" aria-expanded={Boolean(preview)} disabled={loading || deleting || Boolean(retryRequestId)} aria-busy={loading} onClick={check}>{loading ? "正在查询…" : error ? "重试查询" : preview ? "重新查询范围" : "查看删除范围"}</button>
    </div>
    <div id="deletion-preview" aria-busy={loading}>
      {loading ? <p role="status">正在读取数据数量与任务状态…</p> : null}
      {error ? <p className="notice notice-error" role="alert">{error}</p> : null}
      {preview ? <>
        <h3>当前数据范围</h3>
        <p role="status">查询完成，未提交删除申请。统计时间：<time dateTime={preview.snapshot_at}>{new Date(preview.snapshot_at).toLocaleString("zh-CN", { hour12: false })}</time>。</p>
        <dl className="settings-data-use">
          <div><dt>个人背景与目标岗位</dt><dd>{preview.counts.profile_versions} 个背景版本、{preview.counts.role_versions} 个岗位版本，包含历史版本。</dd></div>
          <div><dt>准备计划与收藏</dt><dd>{preview.counts.preparation_drafts} 份准备草稿、{preview.counts.preparation_schedules} 份日程、{preview.counts.saved_resources} 条收藏，包含已移除记录。</dd></div>
          <div><dt>准备任务与成果</dt><dd>{preview.counts.tasks} 个任务、{preview.counts.task_answers} 组补充回答、{preview.counts.runs} 次执行、{preview.counts.reports} 份成果，以及相应进展和恢复记录。</dd></div>
          <div><dt>偏好与长期记忆</dt><dd>{preview.counts.preferences} 份偏好设置；{preview.memory_availability === "installed" ? `${preview.counts.memories} 条记忆` : "长期记忆尚未启用"}。</dd></div>
        </dl>
        <h3>删除前需要处理</h3>
        {preview.blockers.length ? <><ul>{preview.blockers.map((code) => <li key={code}>{BLOCKER_MESSAGES[code]}</li>)}</ul><p><Link href="/research/history">查看准备任务 →</Link></p></> : <p>本次查询未发现进行中的任务、后台处理、待确认用量或待核对文件。实际删除前仍需再次检查。</p>}
        <h3>不在本次范围内</h3>
        <p>共享资料原文件与索引、其他成员的数据、本浏览器记录、已经下载的导出文件、外部服务留存和备份。查询不代表这些副本已被清理。</p>
        {preview.blockers.length === 0 && !retryRequestId ? <div className="settings-data-action settings-delete-action">
          <p>检查范围无误后，可删除本工作区内上述个人数据。此操作不可撤销。</p>
          <button type="button" className="btn btn-danger" disabled={deleting || loading || !storageReady} onClick={() => { setAcknowledged(false); setConfirmed(true); setDeleteError(""); }}>确认删除个人数据</button>
        </div> : null}
      </> : null}
    </div>
    <div ref={resultRef} tabIndex={-1} className="settings-deletion-result">
      {receipt ? <div className="settings-clean-result" role="status" aria-live="polite">
        <strong>个人数据已删除</strong>
        <p>本工作区内属于你的预览范围数据已清除。共享资料、浏览器记录、已下载文件和外部副本不在本次范围内。</p>
        <p>请求编号：<code>{receipt.requestId}</code></p>
        <p>完成时间：<time dateTime={receipt.completedAt}>{new Date(receipt.completedAt).toLocaleString("zh-CN", { hour12: false })}</time></p>
      </div> : null}
      {deleting ? <p role="status" aria-live="polite">正在删除并核对结果，请勿新增或修改个人数据…</p> : null}
      {deleteError ? <p className="notice notice-error" role="alert">{deleteError}</p> : null}
      {retryRequestId && !deleting ? <div className="settings-deletion-pending">
        <p>有一项删除请求尚未确认结果。请勿新增或修改个人数据；重试会沿用原编号，完成尚未执行的删除或读取已完成回执。</p>
        <p>请求编号：<code>{retryRequestId}</code></p>
        <div className="row">
          <button type="button" className="btn btn-secondary" onClick={() => void erase()}>使用原请求重试</button>
        </div>
        <p><Link href="/research/history">查看并处理准备任务 →</Link></p>
      </div> : null}
    </div>
    <ConfirmDialog open={confirmed} title="确认删除本工作区个人数据？" confirmLabel="永久删除个人数据" danger busy={deleting} confirmDisabled={!acknowledged} onClose={() => setConfirmed(false)} onConfirm={() => void erase()}>
      <p>此操作会删除预览中列出的个人背景、岗位、准备计划、收藏、任务、补充回答、成果、记录、偏好和长期记忆；其他成员数据及共享资料原文件不受影响。</p>
      <p><strong>删除后无法恢复。</strong>操作会再次检查任务、模型请求、用量和关联记录；若状态已变化，将停止删除并说明原因。</p>
      <label className="settings-deletion-consent"><input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} />我已了解删除范围及不可恢复后果</label>
    </ConfirmDialog>
  </div>;
}
