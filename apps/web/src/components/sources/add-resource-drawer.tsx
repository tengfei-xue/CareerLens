"use client";

import { useEffect, useId, useRef, useState } from "react";
import { cn } from "../ui/lib/utils";
import {
  createResource, resourceErrorMessage, safeResourceUrl,
} from "../../lib/saved-resources-api";
import SourcesDrawer from "./sources-dialog";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM, BTN_TEXT_DANGER, TEXT_INPUT, TEXTAREA } from "./sources-surface";

const URL_LINE = /^\s*(https?:\/\/\S+)\s*$/i;
const FILE_ACCEPT = ".pdf,.txt,.md,application/pdf,text/plain,text/markdown";

/* 统一的添加抽屉：链接／笔记与附件可在一次真实请求中保存。 */
export default function AddResourceDrawer({ open, onClose, onAdded }: {
  open: boolean;
  onClose: () => void;
  onAdded: (message: string) => void;
}) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const contentId = useId();
  const fileId = useId();
  const busyRef = useRef(false);
  const attempt = useRef<{ id: string; title: string; content: string; file: File | null } | null>(null);

  useEffect(() => {
    if (!open) return;
    attempt.current = null;
    setTitle(""); setContent(""); setFile(null); setBusy(false); setError(null);
  }, [open]);

  const trimmedContent = content.trim();
  const asUrl = URL_LINE.test(trimmedContent) ? trimmedContent : null;
  const canSubmit = (Boolean(trimmedContent) || file !== null) && !busy;
  const disabledReason = busy ? "正在保存…" : !trimmedContent && !file ? "请填入链接或笔记内容，或选择一个附件" : null;

  async function submit() {
    if (!canSubmit || busyRef.current) return;
    if (asUrl && !safeResourceUrl(asUrl)) { setError("链接格式无法识别，请检查后重试。"); return; }
    busyRef.current = true; setBusy(true); setError(null);
    const previous = attempt.current;
    const id = previous && previous.title === title && previous.content === content && previous.file === file
      ? previous.id : crypto.randomUUID();
    attempt.current = { id, title, content, file };
    try {
      await createResource(id, {
        expected_revision: 0,
        title: title.trim() || (file?.name.slice(0, 160) ?? (asUrl ? asUrl.slice(0, 160) : trimmedContent.slice(0, 20))),
        url: asUrl,
        category: "",
        note: asUrl ? "" : trimmedContent,
        tags: [],
        source_id: null,
        source_version_id: null,
      }, file ?? undefined);
      onAdded("已添加到我的收藏");
    } catch (cause) {
      setError(resourceErrorMessage(cause));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  return (
    <SourcesDrawer
      open={open}
      narrow
      title="添加资料"
      onClose={() => { if (!busyRef.current) onClose(); }}
      footer={
        <>
          <span className="min-w-0 flex-1 text-[12px] leading-[1.5] text-[#64748b]" role="status">
            {disabledReason ?? ""}
          </span>
          <button type="button" className={BTN_SECONDARY_SM} disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className={BTN_PRIMARY_SM} disabled={!canSubmit} onClick={() => void submit()}>
            {busy ? "正在添加…" : "添加"}
          </button>
        </>
      }
    >
      <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <fieldset className="m-0 grid min-w-0 gap-4 border-0 p-0" disabled={busy}>
          <div className="grid gap-1.5">
            <label className="text-[13px] font-semibold text-[#0f172a]" htmlFor={titleId}>标题（选填）</label>
            <input
              id={titleId}
              className={TEXT_INPUT}
              value={title}
              maxLength={160}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="留空将自动从链接或文件名获取"
            />
          </div>
          <div className="grid gap-1.5">
            <label className="text-[13px] font-semibold text-[#0f172a]" htmlFor={contentId}>链接或笔记内容</label>
            <textarea
              id={contentId}
              className={TEXTAREA}
              value={content}
              maxLength={12000}
              onChange={(event) => setContent(event.target.value)}
              placeholder="粘贴网页 / GitHub 链接，或直接写下你的笔记…"
            />
          </div>
          <div className="grid gap-1.5">
            <span className="text-[13px] font-semibold text-[#0f172a]" id={fileId}>附件（选填）</span>
            <input
              ref={fileInput}
              type="file"
              accept={FILE_ACCEPT}
              className="sr-only"
              aria-labelledby={fileId}
              onChange={(event) => { setFile(event.target.files?.[0] ?? null); setError(null); }}
            />
            {file ? (
              <div className="flex items-center justify-between gap-3 rounded-[8px] border border-slate-900/[0.08] bg-[#f8fafc] px-3 py-2.5 text-[13px] text-[#475569]">
                <span className="min-w-0 [overflow-wrap:anywhere]">{file.name} · {(file.size / 1024).toFixed(1)} KB</span>
                <button type="button" className={BTN_TEXT_DANGER} onClick={() => { setFile(null); if (fileInput.current) fileInput.current.value = ""; }}>
                  移除
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => fileInput.current?.click()}
                className={cn(
                  "cursor-pointer rounded-[9px] border-[1.5px] border-dashed border-slate-900/[0.14] bg-[#f8fafc] px-3.5 py-[18px] text-center text-[13px] text-[#475569] transition-colors hover:border-[#0066ff] hover:text-[#0066ff]",
                  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]",
                )}
              >
                + 点击上传文件（PDF / TXT / Markdown，≤ 2MB）
              </button>
            )}
          </div>
          {error ? <p className="m-0 text-[12.5px] text-[#dc2626]" role="alert">{error}</p> : null}
        </fieldset>
      </form>
    </SourcesDrawer>
  );
}
