"use client";

import { useEffect, useRef, useState } from "react";
import { FileText, FileUp, ShieldCheck } from "lucide-react";
import { ProfileApiError, type PersonalProfile } from "../../lib/profile-api";
import { duplicateEntryIds, mergeResume, parseResume, prefillBasics, summarySupplement, type ResumeEntry, type ResumePreview, type ResumeSection } from "../../lib/resume-import";
import { cleanDescription, decodeDescription } from "../../lib/profile-entry-view";
import { readableError } from "../../lib/readable-error";
import SideDrawer from "../ui/overlays";
import { ErrorNotice } from "../ui/states";
import { Button } from "../ui/shadcn";
import { useConfirm } from "../ui/use-confirm";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import { FooterHint } from "./profile-fields";

const SECTION_LABEL: Record<ResumeSection, string> = {
  work: "工作经历",
  projects: "项目经历",
  learning: "教育经历",
  summary: "职业概况",
  unassigned: "待分类",
};

const STEPS = ["上传文件", "核对内容", "确认保存"];

function StepIndicator({ step }: { step: number }) {
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-[11.5px]">
      {STEPS.map((label, index) => {
        const state = index < step ? "done" : index === step ? "current" : "todo";
        return (
          <span key={label} className="inline-flex items-center gap-2">
            {index > 0 ? <span className="text-slate-300">→</span> : null}
            <span
              className={
                state === "current"
                  ? "inline-flex items-center gap-1 font-semibold text-[#0066ff]"
                  : state === "done"
                    ? "inline-flex items-center gap-1 font-medium text-emerald-600"
                    : "inline-flex items-center gap-1 text-slate-400"
              }
            >
              <span
                className={
                  state === "current"
                    ? "grid size-4 place-items-center rounded-full bg-[#0066ff] text-[10px] text-white"
                    : state === "done"
                      ? "grid size-4 place-items-center rounded-full bg-emerald-500 text-[10px] text-white"
                      : "grid size-4 place-items-center rounded-full bg-slate-200 text-[10px] text-slate-500"
                }
              >
                {index + 1}
              </span>
              {label}
            </span>
          </span>
        );
      })}
    </div>
  );
}

/** 解析出的原始结构提示：概述 + 要点 / 分条要点 / 自由段落，以及清洗掉了多少断行与技术栈行。 */
function structureHint(entry: ResumeEntry): string {
  if (entry.section === "summary") return "职业概况补充";
  if (entry.section === "unassigned") return "待分类，选择保存位置后按内容自动整理";
  const decoded = entry.format
    ? { body: entry.description.split("\n"), summary: entry.summary ?? "", format: entry.format, tags: entry.tags ?? [], merged: 0, stack: [] }
    : decodeDescription(entry.description);
  const body = decoded.body.length;
  const shape = decoded.summary
    ? `已识别为「概述 + ${body} 条要点」`
    : decoded.format === "bullets"
      ? `已识别为 ${body} 条要点`
      : "识别为自由段落，按原样展示";
  const notes = [
    decoded.merged ? `合并 ${decoded.merged} 处断行` : "",
    decoded.stack.length ? `提取 ${decoded.stack.length} 个技术栈标签` : "",
  ].filter(Boolean);
  return notes.length ? `${shape} · ${notes.join(" · ")}` : shape;
}

export default function ResumeImportDrawer({ base, onClose, onSave, onReload }: {
  base: PersonalProfile; onClose: () => void;
  onSave: (content: PersonalProfile) => Promise<void>; onReload: () => Promise<void>;
}) {
  const [preview, setPreview] = useState<ResumePreview | null>(null);
  const [entries, setEntries] = useState<ResumeEntry[]>([]);
  const [basics, setBasics] = useState(base.basics);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [dragging, setDragging] = useState(false);
  const active = useRef(false);
  const target = useRef<HTMLHeadingElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const basicEdits = useRef(new Set<keyof PersonalProfile["basics"]>());
  const { confirm, dialog: confirmDialog } = useConfirm();
  const merge = mergeResume(base, entries, basics);
  const duplicates = duplicateEntryIds(base, entries);
  const step = preview ? 1 : 0;

  useEffect(() => {
    const leave = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    if (preview || busy) window.addEventListener("beforeunload", leave);
    return () => window.removeEventListener("beforeunload", leave);
  }, [preview, busy]);
  useEffect(() => { if (preview) target.current?.focus(); }, [preview]);

  async function close() {
    if (active.current) return;
    if (preview && !(await confirm({
      title: "退出简历导入？",
      description: "退出后会清除本次解析和核对内容，个人背景不会更改。",
      confirmLabel: "退出并清除",
      danger: true,
    }))) return;
    onClose();
  }
  async function parse() {
    if (!file || active.current) return;
    if (preview && !(await confirm({
      title: "重新解析这份简历？",
      description: "当前核对内容会被清除，已保存的个人背景不受影响。",
      confirmLabel: "重新解析",
      danger: true,
    }))) return;
    active.current = true; setBusy(true); setError("");
    try {
      const result = await parseResume(file);
      setPreview(result); setEntries(summarySupplement(result.entries, base.basics, result.basics)); setConflict(false); basicEdits.current.clear();
      setBasics(prefillBasics(base.basics, result.basics));
    } catch (cause) { setError(readableError(cause, "解析未完成，请重试。")); }
    finally { active.current = false; setBusy(false); }
  }
  function edit(index: number, patch: Partial<ResumeEntry>) {
    setEntries((items) => items.map((item, i) => i === index ? { ...item, ...patch } : item));
    setError("");
  }
  async function save() {
    if (active.current || merge.error || conflict) return;
    active.current = true; setBusy(true); setSaving(true); setError("");
    try { await onSave(merge.content); onClose(); }
    catch (cause) {
      const collision = cause instanceof ProfileApiError && cause.status === 409;
      setConflict(collision);
      setError(collision ? "个人背景已在其他位置更新。核对内容已保留，请读取最新内容后再次确认。" : "保存未确认，核对内容已保留。可重试同一保存请求，请勿重复导入。");
    } finally { active.current = false; setBusy(false); setSaving(false); }
  }
  async function reload() {
    if (active.current) return;
    active.current = true; setBusy(true); setError("");
    try { await onReload(); setConflict(false); }
    catch { setError("无法读取最新背景，本次核对内容已保留，请稍后重试。"); }
    finally { active.current = false; setBusy(false); }
  }
  // Rebase only untouched basics after an explicit reload; keep the user's reviewed edits.
  useEffect(() => { setBasics((value) => ({
    ...value,
    city: basicEdits.current.has("city") ? value.city : base.basics.city || value.city,
    target: basicEdits.current.has("target") ? value.target : base.basics.target || value.target,
    summary: basicEdits.current.has("summary") ? value.summary : base.basics.summary,
  })); }, [base.basics]);

  function pick(next: File | null) {
    setFile(next);
    setError("");
  }

  const blockedReason = !preview
    ? file ? null : "请选择要导入的文件"
    : conflict ? "请先读取最新背景，再确认保存"
    : merge.error;
  const chosen = entries.filter((entry) => entry.selected);

  return <>
  <SideDrawer open title="导入简历" caption={<StepIndicator step={step} />} onClose={() => void close()} footer={<>
    <FooterHint
      reason={blockedReason}
      dirty={false}
      idle={!preview ? "已就绪，点击开始解析" : `将新增 ${merge.added} 段到你的背景档案`}
    />
    <div className="flex shrink-0 items-center gap-2">
      <button type="button" disabled={busy} onClick={() => void close()} className={`${BTN_GHOST} h-[34px] px-3.5 text-[12.5px] font-medium`}>
        取消
      </button>
      {preview
        ? <button type="button" disabled={busy || conflict || !!merge.error} onClick={() => void save()} className={`${BTN_PRIMARY} h-[34px] px-4 text-[12.5px] font-medium`}>
            {saving ? "正在保存…" : chosen.length ? `确认导入 ${chosen.length} 段` : "确认导入"}
          </button>
        : <button type="button" disabled={busy || !file} onClick={() => void parse()} className={`${BTN_PRIMARY} h-[34px] px-4 text-[12.5px] font-medium`}>
            {busy ? "正在解析…" : "开始解析简历"}
          </button>}
    </div>
  </>}>
    <div className="grid gap-4" aria-busy={busy}>
      <div className="flex items-start gap-2.5 rounded-xl bg-[#f8fafc] p-3 text-[12px] leading-relaxed text-slate-600 ring-1 ring-slate-900/[0.06]">
        <ShieldCheck className="mt-0.5 size-4 shrink-0 text-emerald-600" />
        <span>文件仅用于本次解析，不会加入资料库或直接发送给模型。联系方式等隐私字段不会被自动导入到经历中。</span>
      </div>

      {!preview ? (
        <div className="grid gap-3">
          <div
            role="button"
            tabIndex={0}
            aria-label="点击选择或拖拽简历文件到此处"
            onClick={() => input.current?.click()}
            onKeyDown={(event) => {
              if (event.key !== "Enter" && event.key !== " ") return;
              event.preventDefault();
              input.current?.click();
            }}
            onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragging(false);
              pick(event.dataTransfer.files?.[0] ?? null);
            }}
            className={`cursor-pointer rounded-2xl border-2 border-dashed p-8 text-center transition-all outline-none focus-visible:ring-[3px] focus-visible:ring-[#0066ff]/25 ${
              dragging ? "border-[#0066ff] bg-blue-50/40" : "border-slate-200 hover:border-[#0066ff]/50 hover:bg-blue-50/30"
            }`}
          >
            <input
              ref={input}
              type="file"
              accept=".pdf,.txt,.md"
              className="sr-only"
              disabled={busy}
              onChange={(event) => pick(event.target.files?.[0] ?? null)}
            />
            <div className="mx-auto mb-3 grid size-11 place-items-center rounded-xl bg-blue-50 text-[#0066ff] ring-1 ring-blue-500/15">
              <FileUp className="size-5" />
            </div>
            <div className="text-[14px] font-semibold text-slate-900">点击选择或拖拽简历文件到此处</div>
            <div className="mt-1 text-[12px] text-slate-500">支持 PDF、TXT 或 Markdown · 最大 2 MB · PDF 最多 20 页</div>
          </div>
          {file ? (
            <div className="flex items-center justify-between gap-3 rounded-xl bg-white p-3.5 ring-1 ring-slate-900/[0.08]">
              <div className="flex min-w-0 items-center gap-3">
                <div className="grid size-9 shrink-0 place-items-center rounded-lg bg-red-50 text-red-600">
                  <FileText className="size-4" />
                </div>
                <div className="min-w-0">
                  <div className="truncate text-[13px] font-semibold text-slate-900">{file.name}</div>
                  <div className="text-[11.5px] text-slate-500 tabular-nums">
                    {(file.name.split(".").at(-1) ?? "").toUpperCase()} · {Math.max(1, Math.round(file.size / 1024))} KB
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => { pick(null); if (input.current) input.current.value = ""; }}
                className="shrink-0 rounded-md px-2 py-1 text-[12px] text-slate-400 transition-colors hover:bg-red-50 hover:text-red-600"
              >
                移除
              </button>
            </div>
          ) : null}
          <p className="m-0 text-[12px] leading-[1.65] text-slate-500">扫描件请先转为可复制文字的文件。文本文件支持 UTF-8 / UTF-16。</p>
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between gap-3 rounded-xl bg-blue-50/60 p-3.5 ring-1 ring-blue-500/15">
            <div className="min-w-0">
              <div className="truncate text-[13px] font-semibold text-slate-900">
                {file?.name} · 已读到 {preview.page_count} 页 · {entries.length} 段内容
              </div>
              <div className="mt-0.5 text-[11.5px] text-slate-600 tabular-nums">
                {merge.added} 段将新增 · {merge.duplicates} 段已存在（保存时跳过）
              </div>
            </div>
            <button
              type="button"
              disabled={busy}
              className="shrink-0 text-[12px] font-medium text-[#0066ff] hover:underline disabled:text-slate-400"
              onClick={() => { void (async () => {
                if (!(await confirm({
                  title: "更换简历文件？",
                  description: "本次核对内容会被清除，已保存的个人背景不受影响。",
                  confirmLabel: "更换文件",
                  danger: true,
                }))) return;
                setPreview(null); setEntries([]); setError(""); setConflict(false); pick(null);
              })(); }}
            >
              更换文件
            </button>
          </div>
          {preview.warnings.includes("pages_without_text") ? (
            <p role="status" className="m-0 rounded-lg bg-amber-50 px-3 py-2 text-[12px] text-amber-700">部分页面没有读到文字，请对照原文件检查是否遗漏。</p>
          ) : null}

          <h3 ref={target} tabIndex={-1} className="m-0 text-[13px] font-semibold text-slate-900 outline-none">核对个人背景</h3>
          <p className="m-0 text-[12px] leading-[1.65] text-slate-500">已有经历会保留，相同内容会跳过。请排除联系方式等无须保存的内容；未分类段落需选择保存位置。</p>

          <details className="rounded-xl bg-white ring-1 ring-slate-900/[0.08]">
            <summary className="cursor-pointer px-3.5 py-2.5 text-[12.5px] font-medium text-slate-700">基本信息（已填写的信息会保留，可在此核对）</summary>
            <div className="grid gap-3 px-3.5 pb-3.5">
              {([["city", "所在城市", 80], ["target", "求职方向", 160], ["summary", "职业概况", 1200]] as const).map(([key, label, max]) => (
                <label className="grid gap-1 text-[12.5px] font-medium text-slate-700" key={key}>
                  {label}
                  {key === "summary" ? (
                    <textarea
                      className={`${SAAS_INPUT} min-h-[96px] resize-y p-3 text-[13px] leading-relaxed`}
                      maxLength={max}
                      value={basics[key]}
                      onChange={(event) => { basicEdits.current.add(key); setBasics({ ...basics, [key]: event.target.value }); }}
                    />
                  ) : (
                    <input
                      className={`${SAAS_INPUT} h-9 px-3`}
                      maxLength={max}
                      value={basics[key]}
                      onChange={(event) => { basicEdits.current.add(key); setBasics({ ...basics, [key]: event.target.value }); }}
                    />
                  )}
                </label>
              ))}
            </div>
          </details>

          <div className="grid gap-2.5">
            {entries.map((entry, index) => {
              const exists = duplicates.has(entry.id);
              return (
                <div
                  key={entry.id}
                  className={`rounded-xl bg-white p-3.5 ring-1 transition-all ${
                    entry.selected ? "ring-blue-500/30" : "ring-slate-900/[0.08]"
                  }`}
                >
                  <label className="flex cursor-pointer items-start gap-3">
                    <input
                      type="checkbox"
                      className="mt-1 size-3.5 shrink-0 accent-[#0066ff]"
                      checked={entry.selected}
                      onChange={(event) => edit(index, { selected: event.target.checked })}
                    />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[13px] font-semibold text-slate-900">{entry.title || `第 ${index + 1} 段`}</span>
                        {exists ? (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10.5px] font-medium text-slate-500">已存在 · 保存时跳过</span>
                        ) : (
                          <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[10.5px] font-medium text-[#0066ff]">
                            将新增{entry.section === "unassigned" ? "" : ` · ${SECTION_LABEL[entry.section]}`}
                          </span>
                        )}
                      </span>
                      <span className="mt-0.5 block text-[11.5px] text-slate-500">
                        {[entry.organization, entry.period].filter(Boolean).join(" · ") || "未识别单位或时间"}
                      </span>
                      <span className="mt-1.5 block text-[12px] text-slate-600">{structureHint(entry)}</span>
                    </span>
                  </label>
                  {entry.selected ? (
                    <details className="mt-2.5 pl-6">
                      <summary className="cursor-pointer text-[12px] font-medium text-[#0066ff]">调整保存位置或内容</summary>
                      <div className="mt-2.5 grid gap-2.5">
                        <label className="grid gap-1 text-[12px] font-medium text-slate-600">
                          保存到
                          <select
                            className={`${SAAS_INPUT} h-9 px-2.5`}
                            value={entry.section}
                            onChange={(event) => edit(index, { section: event.target.value as ResumeSection })}
                          >
                            <option value="unassigned">待分类（请选择）</option>
                            <option value="work">工作经历</option>
                            <option value="projects">项目经历</option>
                            <option value="learning">教育经历</option>
                            <option value="summary">职业概况 / 技能补充</option>
                          </select>
                        </label>
                        {entry.section !== "summary" ? (
                          <div className="grid gap-2.5 sm:grid-cols-2">
                            <label className="grid gap-1 text-[12px] font-medium text-slate-600 sm:col-span-2">
                              经历名称
                              <input className={`${SAAS_INPUT} h-9 px-3`} maxLength={160} value={entry.title} onChange={(event) => edit(index, { title: event.target.value })} />
                            </label>
                            <label className="grid gap-1 text-[12px] font-medium text-slate-600">
                              单位 / 组织
                              <input className={`${SAAS_INPUT} h-9 px-3`} maxLength={160} value={entry.organization} onChange={(event) => edit(index, { organization: event.target.value })} />
                            </label>
                            <label className="grid gap-1 text-[12px] font-medium text-slate-600">
                              时间
                              <input className={`${SAAS_INPUT} h-9 px-3`} maxLength={80} value={entry.period} onChange={(event) => edit(index, { period: event.target.value })} />
                            </label>
                          </div>
                        ) : null}
                        <label className="grid gap-1 text-[12px] font-medium text-slate-600">
                          内容
                          <textarea
                            className={`${SAAS_INPUT} min-h-[110px] resize-y p-3 text-[13px] leading-relaxed`}
                            maxLength={2400}
                            value={entry.description}
                            onChange={(event) => edit(index, { description: event.target.value })}
                          />
                        </label>
                      </div>
                    </details>
                  ) : null}
                </div>
              );
            })}
          </div>

          <details className="rounded-xl bg-white ring-1 ring-slate-900/[0.08]">
            <summary className="cursor-pointer px-3.5 py-2.5 text-[12.5px] font-medium text-slate-700">查看解析全文</summary>
            <pre className="m-0 max-h-[300px] overflow-auto px-3.5 pb-3.5 font-inherit text-[12.5px] leading-[1.7] whitespace-pre-wrap text-slate-600 [overflow-wrap:anywhere]">{preview.text}</pre>
          </details>
        </>
      )}
      {busy ? <p className="m-0 text-[12px] text-slate-500" role="status">{saving ? "正在保存核对后的个人背景，请稍候…" : "正在处理，请稍候…"}</p> : null}
      {error ? <ErrorNotice actions={conflict ? <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={() => void reload()}>读取最新背景并重新核对</Button> : undefined}>{error}</ErrorNotice> : null}
    </div>
  </SideDrawer>
  {confirmDialog}
  </>;
}
