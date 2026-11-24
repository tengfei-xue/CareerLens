"use client";

import { useEffect, useRef, useState } from "react";
import {
  fetchReviewedLearningSnapshot,
  saveReviewedLearningSnapshot,
  type ReviewedLearningSnapshot as Snapshot,
} from "../../lib/learning-resources-api";

export default function ReviewedSnapshot({ roleId, topic }: { roleId: string; topic: string }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "failed">("loading");
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const request = useRef<AbortController | null>(null);
  const saveRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    request.current = controller;
    setSnapshot(null);
    setLoadState("loading");
    setSaveFailed(false);
    void fetchReviewedLearningSnapshot(roleId, topic, controller.signal).then((value) => {
      if (controller.signal.aborted) return;
      setSnapshot(value);
      setLoadState("ready");
    }).catch(() => {
      if (!controller.signal.aborted) setLoadState("failed");
    });
    return () => {
      controller.abort();
      saveRequest.current?.abort();
    };
  }, [roleId, topic]);

  async function save() {
    if (!snapshot || snapshot.source_version_id || saving) return;
    const controller = new AbortController();
    saveRequest.current = controller;
    setSaving(true);
    setSaveFailed(false);
    try {
      const saved = await saveReviewedLearningSnapshot(roleId, topic, controller.signal);
      if (controller.signal.aborted) return;
      setSnapshot(saved);
      if (!saved.source_version_id) setSaveFailed(true);
    } catch {
      if (!controller.signal.aborted) setSaveFailed(true);
    } finally {
      if (saveRequest.current === controller) {
        saveRequest.current = null;
        if (!controller.signal.aborted) setSaving(false);
      }
    }
  }

  if (loadState === "loading") return <p className="learning-note" role="status">正在读取已审阅的固定资料…</p>;
  if (loadState === "failed") return <p className="learning-note" role="alert">暂时无法读取已审阅的固定资料。</p>;
  if (!snapshot) return null;

  const commit = snapshot.url.split("/blob/")[1]?.split("/")[0] ?? "";
  const saved = Boolean(snapshot.source_version_id);
  return <div className="learning-results" aria-busy={saving}>
    <div className="learning-result-summary">
      <h3>已审阅的固定资料</h3>
      <span className="mono">提交 {commit.slice(0, 12)}</span>
    </div>
    <ul className="learning-resource-list">
      <li>
        <div className="learning-resource-body">
          <a className="learning-resource-title" href={snapshot.url} target="_blank" rel="noopener noreferrer">README.md</a>
          <p>来自 GitHub 的已审阅资料，固定到原始提交，不随仓库后续变化。</p>
          <span className="learning-meta">原始链接 · 固定提交快照</span>
        </div>
        <div className="learning-resource-actions">
          <a className="btn btn-quiet" href={snapshot.url} target="_blank" rel="noopener noreferrer">打开原文</a>
          <button className="btn btn-secondary" type="button" disabled={saving || saved} onClick={() => void save()}>
            {saved ? "已保存" : saving ? "正在保存…" : "保存资料快照"}
          </button>
        </div>
      </li>
    </ul>
    {saved ? <p className="learning-note" role="status">资料快照已保存，可用于后续准备。</p> : null}
    {saveFailed ? <p className="learning-note" role="alert">资料快照保存失败，请稍后重试。</p> : null}
  </div>;
}
