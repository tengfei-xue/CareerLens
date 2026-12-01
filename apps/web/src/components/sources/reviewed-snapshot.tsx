"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "../ui/shadcn";
import {
  fetchReviewedLearningSnapshot,
  saveReviewedLearningSnapshot,
  type ReviewedLearningSnapshot as Snapshot,
} from "../../lib/learning-resources-api";

const NOTE = "m-0 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]";
const RESOURCE_ITEM = "flex items-center gap-6 py-5 border-b border-line-quiet last:border-b-0";
const RESOURCE_BODY = "min-w-0 flex-1";
const RESOURCE_TITLE = "text-16 font-(--weight-section) text-action [overflow-wrap:anywhere] hover:underline";
const RESOURCE_ACTIONS = "flex shrink-0 flex-wrap justify-end gap-2";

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

  if (loadState === "loading") return <p className={NOTE} role="status">正在读取已审阅的固定资料…</p>;
  if (loadState === "failed") return <p className={NOTE} role="alert">暂时无法读取已审阅的固定资料。</p>;
  if (!snapshot) return null;

  const commit = snapshot.url.split("/blob/")[1]?.split("/")[0] ?? "";
  const saved = Boolean(snapshot.source_version_id);
  return <div className="min-w-0" aria-busy={saving}>
    <div className="flex items-center justify-between gap-4 border-b border-line pb-4 max-md:flex-col max-md:items-start max-md:gap-2">
      <h3>已审阅的固定资料</h3>
      <span className="font-mono text-12 text-ink-muted [overflow-wrap:anywhere]">提交 {commit.slice(0, 12)}</span>
    </div>
    <ul className="m-0 list-none p-0">
      <li className={RESOURCE_ITEM}>
        <div className={RESOURCE_BODY}>
          <a className={RESOURCE_TITLE} href={snapshot.url} target="_blank" rel="noopener noreferrer">README.md</a>
          <p className="m-2 text-14 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">来自 GitHub 的已审阅资料，固定到原始提交，不随仓库后续变化。</p>
          <span className="text-12 text-ink-muted [overflow-wrap:anywhere]">原始链接 · 固定提交快照</span>
        </div>
        <div className={RESOURCE_ACTIONS}>
          <Button variant="quiet" asChild><a href={snapshot.url} target="_blank" rel="noopener noreferrer">打开原文</a></Button>
          <Button variant="secondary" type="button" disabled={saving || saved} onClick={() => void save()}>
            {saved ? "已保存" : saving ? "正在保存…" : "保存资料快照"}
          </Button>
        </div>
      </li>
    </ul>
    {saved ? <p className={NOTE} role="status">资料快照已保存，可用于后续准备。</p> : null}
    {saveFailed ? <p className={NOTE} role="alert">资料快照保存失败，请稍后重试。</p> : null}
  </div>;
}
