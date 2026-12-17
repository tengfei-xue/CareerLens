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

  if (loadState === "loading") return <p className={NOTE + " mt-3"} role="status">正在读取参考版本…</p>;
  if (loadState === "failed") return null;
  if (!snapshot) return null;

  const saved = Boolean(snapshot.source_version_id);
  return <div className="mt-3 border-t border-line-quiet pt-2.5" aria-busy={saving}>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-12">
      <span className="text-ink-muted">该方向的固定参考版本</span>
      <a className="text-action-text [overflow-wrap:anywhere] hover:underline" href={snapshot.url} target="_blank" rel="noopener noreferrer">README.md</a>
      <div className="ms-auto flex flex-none items-center gap-2">
        {/* 「已收藏」在这里是状态而不是可点按钮：之前仍渲染成置灰的描边按钮，
            和上方资料列表里的灰字「已收藏」不是同一种东西，同一页出现两种。 */}
        {saved
          ? <span className="inline-flex min-h-7 items-center text-12 font-(--weight-control) text-ink-muted">已收藏</span>
          : <Button variant="secondary" size="sm" type="button" disabled={saving} onClick={() => void save()}>
              {saving ? "正在收藏…" : "收藏"}
            </Button>}
      </div>
    </div>
    {saveFailed ? <p className={NOTE + " mt-1"} role="alert">收藏失败，请稍后重试。</p> : null}
  </div>;
}
