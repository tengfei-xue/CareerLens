"use client";

import { useEffect, useId, useRef, useState } from "react";
import { cn } from "../ui/lib/utils";
import {
  previewSavedResourceFile, resourceErrorMessage, safeResourceUrl, saveResource,
  uploadSavedResourceFile, type SavedFilePreview,
} from "../../lib/saved-resources-api";
import SourcesDrawer from "./sources-dialog";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM, BTN_TEXT_DANGER, TEXT_INPUT, TEXTAREA } from "./sources-surface";

const URL_LINE = /^\s*(https?:\/\/\S+)\s*$/i;
const FILE_ACCEPT = ".pdf,.txt,.md,application/pdf,text/plain,text/markdown";

/* 统一的添加抽屉：只有标题（选填）、链接或笔记内容、附件（选填）三项。
   现有接口没有「一次提交混合内容」的入口，这里做最薄的一层映射：
   - 有附件：走文件上传接口，链接或笔记内容作为这条资料的备注保存；
   - 无附件：内容是一整行合法链接就存为链接，否则存为笔记。
   真正的统一接口（title / url_or_note / file 一次提交）已记入后端待办。 */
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

  useEffect(() => {
    if (!open) return;
    setTitle(""); setContent(""); setFile(null); setBusy(false); setError(null);
  }, [open]);

  const trimmedContent = content.trim();
  const asUrl = URL_LINE.test(trimmedContent) ? trimmedContent : null;
  const canSubmit = (Boolean(trimmedContent) || file !== null) && !busy;
  const disabledReason = busy ? "正在保存…" : !trimmedContent && !file ? "请填入链接或笔记内容，或选择一个附件" : null;
  /* 现有接口一次只落一条内容：选了附件就走上传，文本框里的内容不会另存成一条资料。
     两者同时填写时必须明说，否则用户以为文本也一起保存了。 */
  const bothFilled = Boolean(trimmedContent) && file !== null;

  async function submit() {
    if (!canSubmit || busyRef.current) return;
    if (asUrl && !safeResourceUrl(asUrl)) { setError("链接格式无法识别，请检查后重试。"); return; }
    busyRef.current = true; setBusy(true); setError(null);
    const id = crypto.randomUUID();
    try {
      if (file) {
        const preview: SavedFilePreview = await previewSavedResourceFile(id, file);
        await uploadSavedResourceFile(id, file, preview, {
          expected_revision: 0,
          title: title.trim() || file.name.slice(0, 160),
          category: "",
          note: trimmedContent,
          tags: [],
        });
        onAdded("已添加到我的收藏");
        return;
      }
      await saveResource(id, {
        expected_revision: 0,
        title: title.trim() || (asUrl ? asUrl.slice(0, 160) : trimmedContent.slice(0, 20)),
        url: asUrl,
        category: "",
        note: asUrl ? "" : trimmedContent,
        tags: [],
        source_id: null,
        source_version_id: null,
      });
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
            {disabledReason ?? error ?? (bothFilled ? "当前接口每次只保存一种内容，将仅上传所选文件。" : "")}
          </span>
          <button type="button" className={BTN_SECONDARY_SM} disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className={BTN_PRIMARY_SM} disabled={!canSubmit} onClick={() => void submit()}>
            {busy ? "正在添加…" : "添加"}
          </button>
        </>
      }
    >
      <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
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
      </form>
    </SourcesDrawer>
  );
}
