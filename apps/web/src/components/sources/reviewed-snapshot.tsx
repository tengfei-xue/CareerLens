"use client";

import { useEffect, useRef, useState } from "react";
import {
  fetchReviewedLearningSnapshot, saveReviewedLearningSnapshot, type ReviewedLearningSnapshot as Snapshot,
} from "../../lib/learning-resources-api";
import { cn } from "../ui/lib/utils";
import { BTN_SECONDARY_SM, FOCUS_RING } from "./sources-surface";

/* 某个准备方向有一份固定参考版本（官方 README）时显示在列表底部：
   只有真正选定了岗位与方向才渲染，避免「全部方向」时出现一条无处归属的记录。 */
export default function ReviewedSnapshot({ roleId, topic }: { roleId: string; topic: string }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "failed">("loading");
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const saveRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setSnapshot(null);
    setSaving(false);
    setLoadState("loading");
    setSaveFailed(false);
    void fetchReviewedLearningSnapshot(roleId, topic, controller.signal).then((value) => {
      if (controller.signal.aborted) return;
      setSnapshot(value);
      setLoadState("ready");
    }).catch(() => {
      if (!controller.signal.aborted) setLoadState("failed");
    });
    return () => { controller.abort(); saveRequest.current?.abort(); };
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

  if (loadState === "loading") return <p className="m-0 py-3 text-[12px] text-[#64748b]" role="status">正在读取参考版本…</p>;
  if (loadState === "failed" || !snapshot) return null;

  const published = Boolean(snapshot.source_version_id);
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-3 text-[12px]" aria-busy={saving}>
      <span className="text-[#64748b]">该方向的固定参考版本</span>
      <a
        className={cn("text-[#0066ff] [overflow-wrap:anywhere] hover:underline", FOCUS_RING)}
        href={snapshot.url}
        target="_blank"
        rel="noopener noreferrer"
      >
        README.md
      </a>
      <span className="ms-auto flex flex-none items-center gap-2">
        {published
          ? <span className="text-[#64748b]">已有引用版本</span>
          : (
            <button type="button" className={BTN_SECONDARY_SM} disabled={saving} onClick={() => void save()}>
              {saving ? "正在导入…" : "导入参考版本"}
            </button>
          )}
      </span>
      {saveFailed ? <p className="m-0 w-full text-[12px] text-[#dc2626]" role="alert">导入失败，请稍后重试。</p> : null}
    </div>
  );
}
