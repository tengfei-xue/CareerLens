"use client";

import { useEffect, useRef, useState } from "react";
import { canPublishSavedLink, publicationError, publishSavedResource } from "../../lib/learning-resources-api";
import type { SavedResource } from "../../lib/saved-resources-api";
import { useSourcesWorkspace } from "./sources-context";
import { BTN_SAVED, BTN_SECONDARY_SM } from "./sources-surface";

type Bookmark = Pick<SavedResource, "id" | "url" | "source_version_id">;

export function usePublication(onPublished: (result: SavedResource) => void) {
  const { showToast, refreshSaved } = useSourcesWorkspace();
  const [publishing, setPublishing] = useState<string | null>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function publish(row: Bookmark) {
    if (pending.current || row.source_version_id) return;
    const controller = new AbortController();
    pending.current = controller;
    setPublishing(row.id);
    try {
      const saved = await publishSavedResource(row.id, controller.signal);
      if (controller.signal.aborted) return;
      if (row.url !== saved.url) throw new Error("收藏链接已变化");
      onPublished(saved);
      refreshSaved();
      showToast("已保存 README 引用版本，准备时可按岗位匹配");
    } catch (cause) {
      if (!controller.signal.aborted) showToast(publicationError(cause));
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setPublishing(null);
    }
  }

  function publicationAction(row: Bookmark, disabled = false) {
    if (row.source_version_id) return <span className={BTN_SAVED}>已有引用版本</span>;
    if (!canPublishSavedLink(row.url)) return null;
    return <button type="button" className={BTN_SECONDARY_SM} disabled={disabled || !!publishing}
      title="将公开仓库的 README 固定为工作区可引用的版本" onClick={() => void publish(row)}>
      {publishing === row.id ? "正在生成…" : "生成引用版本"}
    </button>;
  }

  return { publishing, publicationAction };
}
