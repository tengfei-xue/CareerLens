"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "../ui/shadcn";
import {
  fetchReviewedLearningSnapshot,
  saveReviewedLearningSnapshot,
  type ReviewedLearningSnapshot as Snapshot,
} from "../../lib/learning-resources-api";

const NOTE = "m-0 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]";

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

  if (loadState === "loading") return <p className={NOTE + " mt-4 rounded-control bg-surface-soft px-3 py-2"} role="status">正在读取已审阅的固定资料…</p>;
  if (loadState === "failed") return null;
  if (!snapshot) return null;

  const commit = snapshot.url.split("/blob/")[1]?.split("/")[0] ?? "";
  const saved = Boolean(snapshot.source_version_id);
  return <div className="mt-4 rounded-control bg-surface-soft px-3 py-2" aria-busy={saving}>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-13">
      <span className="text-11 font-(--weight-control) tracking-[0.04em] text-ink-muted">已审阅</span>
      <a className="text-13 text-action [overflow-wrap:anywhere] hover:underline" href={snapshot.url} target="_blank" rel="noopener noreferrer">README.md</a>
      {commit ? <span className="font-mono text-11 text-ink-muted">提交 {commit.slice(0, 12)}</span> : null}
      <span className="text-11 text-ink-muted">固定到原始提交，不随仓库变化</span>
      <div className="ms-auto flex flex-none items-center gap-2">
        <Button variant="link" asChild><a href={snapshot.url} target="_blank" rel="noopener noreferrer">打开原文</a></Button>
        <Button variant="secondary" size="sm" type="button" disabled={saving || saved} onClick={() => void save()}>
          {saved ? "已保存" : saving ? "正在保存…" : "保存快照"}
        </Button>
      </div>
    </div>
    {saveFailed ? <p className={NOTE + " mt-1"} role="alert">资料快照保存失败，请稍后重试。</p> : null}
  </div>;
}
