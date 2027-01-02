"use client";

import { useRef, useState } from "react";
import {
  fetchSavedResource, resourceEdit, resourceErrorMessage, ResourceApiError,
  safeResourceUrl, saveResource, type SavedResource,
} from "../../lib/saved-resources-api";
import SourcesDrawer from "./sources-dialog";
import { useSourcesWorkspace } from "./sources-context";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM, TEXT_INPUT, TEXTAREA } from "./sources-surface";

export default function EditResourceDrawer({ row, onClose }: { row: SavedResource; onClose: () => void }) {
  const { refreshSaved, showToast } = useSourcesWorkspace();
  const [base, setBase] = useState(row);
  const [title, setTitle] = useState(row.title);
  const [note, setNote] = useState(row.note);
  const [url, setUrl] = useState(row.url ?? "");
  const [error, setError] = useState("");
  const [latest, setLatest] = useState<SavedResource | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const draft = resourceEdit(base, title, note, url);
  const changed = draft.title !== base.title || draft.url !== base.url || draft.note !== base.note;
  const valid = draft.title && (draft.url || draft.note || base.file_available);

  async function submit() {
    if (pending.current || !valid || !changed || latest) return;
    if (draft.url && !safeResourceUrl(draft.url)) {
      setError("请填写有效的 HTTP 或 HTTPS 链接。");
      return;
    }
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await saveResource(base.id, draft);
      refreshSaved();
      showToast("已更新收藏");
      onClose();
    } catch (cause) {
      if (cause instanceof ResourceApiError && cause.code === "SAVED_RESOURCE_REVISION_CONFLICT") {
        refreshSaved();
        try { setLatest(await fetchSavedResource(base.id)); }
        catch (failure) { setError(resourceErrorMessage(failure)); }
      } else setError(resourceErrorMessage(cause));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <SourcesDrawer open narrow title="编辑收藏" onClose={() => { if (!pending.current) onClose(); }}
      footer={<>
        <button className={BTN_SECONDARY_SM} disabled={busy} onClick={onClose}>取消</button>
        <button className={BTN_PRIMARY_SM} disabled={busy || !valid || !changed || !!latest} onClick={() => void submit()}>
          {busy ? "正在保存…" : "保存修改"}
        </button>
      </>}>
      <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0 text-[13px] text-slate-700">
        <label className="grid gap-1.5">标题<input className={TEXT_INPUT} maxLength={160} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        {base.url || !base.file_name ? (
          <label className="grid gap-1.5">{base.source_version_id ? "引用链接（已固定）" : "链接"}
            <input className={TEXT_INPUT} readOnly={!!base.source_version_id} value={url} maxLength={2048} onChange={(e) => setUrl(e.target.value)} />
          </label>
        ) : null}
        <label className="grid gap-1.5">笔记<textarea className={TEXTAREA} maxLength={12000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {base.file_available ? <span className="break-all">附件 · {base.file_name}</span> : null}
        {error ? <p role="alert" className="text-red-700">{error}</p> : null}
        {latest ? (
          <section className="grid gap-2 border-t border-slate-200 pt-3 [overflow-wrap:anywhere]">
            <strong role="alert">收藏已在其他位置更新，以下是最新版本</strong>
            <div>{latest.title}</div><div>{latest.url}</div><div className="whitespace-pre-wrap">{latest.note}</div>
            <button className={BTN_SECONDARY_SM} onClick={() => {
              setBase(latest); setTitle(latest.title); setUrl(latest.url ?? ""); setNote(latest.note); setLatest(null);
            }}>放弃草稿，载入最新版本</button>
            <button className={BTN_SECONDARY_SM} onClick={() => {
              if (latest.source_version_id || base.url === url) setUrl(latest.url ?? "");
              if (base.title === title) setTitle(latest.title);
              if (base.note === note) setNote(latest.note);
              setBase(latest); setLatest(null);
            }}>保留我的修改，继续编辑</button>
          </section>
        ) : null}
      </fieldset>
    </SourcesDrawer>
  );
}
