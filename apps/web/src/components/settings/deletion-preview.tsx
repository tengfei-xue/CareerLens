"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { personalDeletionErrorMessage, requestDeletionPreview, type DeletionBlocker, type PersonalDeletionPreview } from "../../lib/personal-deletion-api";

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
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function check() {
    if (request.current) return;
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

  return <div className="settings-deletion">
    <div className="settings-data-action">
      <div><strong>删除服务端个人数据</strong><p id="deletion-description">先查看当前工作区中属于你的数据和需要处理的事项。查询只读取数量，不会删除数据或停止任务。</p><p>实际删除流程尚未开放，当前可查询影响范围。</p></div>
      <button type="button" className="btn btn-secondary" aria-describedby="deletion-description" aria-controls="deletion-preview" aria-expanded={Boolean(preview)} disabled={loading} aria-busy={loading} onClick={check}>{loading ? "正在查询…" : error ? "重试查询" : preview ? "重新查询范围" : "查看删除范围"}</button>
    </div>
    <div id="deletion-preview" aria-busy={loading}>
      {loading ? <p role="status">正在读取数据数量与任务状态…</p> : null}
      {error ? <p className="notice" role="alert">{error}</p> : null}
      {preview ? <>
        <h3>当前数据范围</h3>
        <p role="status">查询完成，未提交删除申请。统计时间：<time dateTime={preview.snapshot_at}>{new Date(preview.snapshot_at).toLocaleString("zh-CN", { hour12: false })}</time>。</p>
        <dl className="settings-data-use">
          <div><dt>个人背景与目标岗位</dt><dd>{preview.counts.profile_versions} 个背景版本、{preview.counts.role_versions} 个岗位版本，包含历史版本。</dd></div>
          <div><dt>准备计划与收藏</dt><dd>{preview.counts.preparation_drafts} 份准备草稿、{preview.counts.preparation_schedules} 份日程、{preview.counts.saved_resources} 条收藏，包含已移除记录。</dd></div>
          <div><dt>准备任务与成果</dt><dd>{preview.counts.tasks} 个任务、{preview.counts.runs} 次执行、{preview.counts.reports} 份成果，以及相应进展和恢复记录。</dd></div>
          <div><dt>偏好与长期记忆</dt><dd>{preview.counts.preferences} 份偏好设置；{preview.memory_availability === "installed" ? `${preview.counts.memories} 条记忆` : "长期记忆尚未启用"}。</dd></div>
        </dl>
        <h3>删除前需要处理</h3>
        {preview.blockers.length ? <><ul>{preview.blockers.map((code) => <li key={code}>{BLOCKER_MESSAGES[code]}</li>)}</ul><p><Link href="/research/history">查看准备任务 →</Link></p></> : <p>本次查询未发现进行中的任务、后台处理、待确认用量或待核对文件。实际删除前仍需再次检查。</p>}
        <h3>不在本次范围内</h3>
        <p>共享资料原文件与索引、其他成员的数据、本浏览器记录、已经下载的导出文件、外部服务留存和备份。查询不代表这些副本已被清理。</p>
      </> : null}
    </div>
  </div>;
}
