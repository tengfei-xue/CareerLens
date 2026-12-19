"use client";

import { useEffect, useId, useState } from "react";
import { X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, REQUIRED_MARK, SAAS_INPUT } from "../ui/saas-surface";

export type PasteMode = "url" | "text";
export type PasteRoleInput = { mode: PasteMode; url: string; title: string; company: string; text: string };

const TITLE_LIMIT = 60;
const COMPANY_LIMIT = 50;
const JD_LIMIT = 3000;
const JD_MIN = 20;

function counterClass(length: number, limit: number): string {
  if (length >= limit) return "text-red-600";
  if (length >= limit * 0.9) return "text-amber-600";
  return "text-slate-400";
}

function Counter({ length, limit }: { length: number; limit: number }) {
  return <span className={cn("text-[11px] tabular-nums", counterClass(length, limit))}>{length} / {limit}</span>;
}

/* 粘贴招聘链接 / JD 文本抽屉：必填标红、字数上限计数、Sticky Footer 写明禁用原因。 */
export default function PasteRoleDrawer({
  open,
  busy,
  busyLabel,
  error,
  onClose,
  onSubmit,
}: {
  open: boolean;
  busy: boolean;
  busyLabel: string;
  error: string | null;
  onClose: () => void;
  onSubmit: (input: PasteRoleInput) => void;
}) {
  const baseId = useId();
  const [mode, setMode] = useState<PasteMode>("url");
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [company, setCompany] = useState("");
  const [text, setText] = useState("");

  useEffect(() => {
    if (!open) return;
    setMode("url");
    setUrl("");
    setTitle("");
    setCompany("");
    setText("");
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape" && !busy) onClose(); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, busy, onClose]);

  if (!open) return null;

  const urlReady = /^https?:\/\/\S+$/.test(url.trim());
  const textReady = Boolean(title.trim()) && text.trim().length >= JD_MIN;
  const ready = mode === "url" ? urlReady : textReady;
  const reason = mode === "url"
    ? (urlReady ? "已就绪，点击开始解析" : "请输入以 http:// 或 https:// 开头的链接")
    : (textReady ? "已就绪，提交后自动对照背景" : `请填写岗位名称与不少于 ${JD_MIN} 字的 JD 内容`);

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/28 backdrop-blur-[2px]" onClick={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${baseId}-title`}
        className="flex h-full w-[min(560px,100vw)] flex-col bg-white shadow-[-12px_0_40px_rgba(15,23,42,0.12)]"
      >
        <div className="flex shrink-0 items-start justify-between gap-4 border-b border-slate-900/[0.07] px-6 py-4">
          <div className="min-w-0">
            <div className="text-[11px] font-medium tracking-wide text-[#0066ff]">手动添加</div>
            <h2 id={`${baseId}-title`} className="m-0 mt-0.5 text-[17px] font-semibold text-slate-900">粘贴招聘链接或 JD</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="关闭"
            className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-lg border-0 bg-transparent text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed"
          >
            <X className="size-4" />
          </button>
        </div>

        <form
          id={`${baseId}-form`}
          className="flex-1 space-y-4 overflow-y-auto px-6 py-5"
          onSubmit={(event) => {
            event.preventDefault();
            if (!ready || busy) return;
            onSubmit({ mode, url: url.trim(), title: title.trim(), company: company.trim(), text: text.trim() });
          }}
        >
          <div className="inline-flex rounded-lg bg-slate-100 p-0.5 ring-1 ring-slate-900/[0.05]" role="tablist" aria-label="添加方式">
            {(["url", "text"] as const).map((value) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={mode === value}
                onClick={() => setMode(value)}
                className={cn(
                  "cursor-pointer rounded-[6px] border-0 bg-transparent px-3 py-1 text-[12px] font-medium",
                  mode === value ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800",
                )}
              >
                {value === "url" ? "招聘链接" : "粘贴 JD 文本"}
              </button>
            ))}
          </div>

          {mode === "url" ? (
            <div>
              <label className="mb-1.5 block text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-url`}>
                岗位详情链接 <span className={REQUIRED_MARK}>*</span>
              </label>
              <input
                id={`${baseId}-url`}
                type="url"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                className={cn(SAAS_INPUT, "h-9 px-3")}
                placeholder="https://www.zhipin.com/job_detail/..."
              />
              <p className="m-0 mt-1.5 text-[11.5px] text-slate-400">
                支持牛客及企业官网的公开岗位页面；需登录访问时请切换为「粘贴 JD 文本」。
              </p>
            </div>
          ) : (
            <div className="space-y-3.5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <div className="mb-1.5 flex items-center justify-between">
                    <label className="text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-title-field`}>
                      岗位名称 <span className={REQUIRED_MARK}>*</span>
                    </label>
                    <Counter length={title.length} limit={TITLE_LIMIT} />
                  </div>
                  <input
                    id={`${baseId}-title-field`}
                    type="text"
                    maxLength={TITLE_LIMIT}
                    value={title}
                    onChange={(event) => setTitle(event.target.value)}
                    className={cn(SAAS_INPUT, "h-9 px-3")}
                    placeholder="例如：Java 后端开发实习生"
                  />
                </div>
                <div>
                  <div className="mb-1.5 flex items-center justify-between">
                    <label className="text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-company`}>公司名称</label>
                    <Counter length={company.length} limit={COMPANY_LIMIT} />
                  </div>
                  <input
                    id={`${baseId}-company`}
                    type="text"
                    maxLength={COMPANY_LIMIT}
                    value={company}
                    onChange={(event) => setCompany(event.target.value)}
                    className={cn(SAAS_INPUT, "h-9 px-3")}
                    placeholder="例如：蚂蚁集团"
                  />
                </div>
              </div>
              <div>
                <div className="mb-1.5 flex items-center justify-between">
                  <label className="text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-jd`}>
                    岗位描述与任职要求 <span className={REQUIRED_MARK}>*</span>
                  </label>
                  <Counter length={text.length} limit={JD_LIMIT} />
                </div>
                <textarea
                  id={`${baseId}-jd`}
                  rows={8}
                  maxLength={JD_LIMIT}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  className={cn(SAAS_INPUT, "min-h-[190px] resize-y p-3 leading-relaxed")}
                  placeholder="直接粘贴完整 JD 内容…"
                />
              </div>
            </div>
          )}

          {error ? <p className="m-0 text-[12px] text-red-600" role="alert">{error}</p> : null}
        </form>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-slate-900/[0.07] bg-[#fbfcfd] px-6 py-3.5">
          <span className="text-[12px] text-slate-400" role="status">{busy ? busyLabel : reason}</span>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} disabled={busy} className={cn(BTN_GHOST, "h-[34px] cursor-pointer px-3.5 text-[12.5px] font-medium text-slate-700")}>
              取消
            </button>
            <button
              type="submit"
              form={`${baseId}-form`}
              disabled={!ready || busy}
              className={cn(BTN_PRIMARY, "h-[34px] cursor-pointer px-4 text-[12.5px] font-medium")}
            >
              {busy ? busyLabel : "解析并添加"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
