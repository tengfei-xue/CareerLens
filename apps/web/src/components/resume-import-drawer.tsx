"use client";

import { useEffect, useRef, useState } from "react";
import { ProfileApiError, type PersonalProfile } from "../lib/profile-api";
import { mergeResume, parseResume, prefillBasics, summarySupplement, type ResumeEntry, type ResumePreview, type ResumeSection } from "../lib/resume-import";
import { readableError } from "../lib/readable-error";
import SideDrawer from "./ui/overlays";
import { ErrorNotice } from "./ui/states";
import { Button, Input, Textarea } from "./ui/shadcn";
import { useConfirm } from "./ui/use-confirm";

const FIELD = "flex min-w-0 flex-col gap-1 text-13 text-ink-secondary";
const ENTRY = "grid gap-4 border-t border-line-quiet pt-5 first:border-t-0 first:pt-0";
const EXCLUDED = " text-ink-muted";
const NOTICE = "m-0 rounded-control bg-surface-soft px-3 py-3 text-13 leading-[1.65] text-ink-secondary";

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
  const active = useRef(false);
  const target = useRef<HTMLHeadingElement>(null);
  const basicEdits = useRef(new Set<keyof PersonalProfile["basics"]>());
  const { confirm, dialog: confirmDialog } = useConfirm();
  const merge = mergeResume(base, entries, basics);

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

  return <>
  <SideDrawer open title="导入简历" caption="解析 → 核对内容 → 确认保存" onClose={() => void close()} footer={<>
    <Button variant="secondary" type="button" disabled={busy} onClick={() => void close()}>取消</Button>
    {preview ? <Button type="button" disabled={busy || conflict || !!merge.error} onClick={() => void save()}>{saving ? "正在保存…" : "确认并保存个人背景"}</Button> : <Button type="button" disabled={busy || !file} onClick={() => void parse()}>{busy ? "正在解析…" : "解析简历"}</Button>}
  </>}>
    <div className="grid gap-5 text-14" aria-busy={busy}>
      <p className={NOTICE}>文件仅用于本次解析，不会加入资料库或发送给模型。确认后只保存你核对过的个人背景。</p>
      {!preview ? <div className="grid gap-3 py-5"><label htmlFor="resume-file" className="font-semibold">选择简历文件</label><input id="resume-file" type="file" accept=".pdf,.txt,.md" disabled={busy} className="max-w-full font-inherit text-ink" onChange={(event) => { setFile(event.target.files?.[0] ?? null); setError(""); }} /><p className="m-0 text-12 leading-[1.65] text-ink-secondary">PDF、TXT 或 Markdown · 最大 2 MB · PDF 最多 20 页</p><p className="m-0 text-12 leading-[1.65] text-ink-secondary">扫描件请先转为可复制文字的文件。文本文件支持 UTF-8 / UTF-16。</p></div> : <>
        <div className="flex items-start justify-between gap-4 border-b border-line-quiet pb-4"><div className="min-w-0 [overflow-wrap:anywhere]"><strong>{file?.name}</strong><p className="m-0 text-ink-secondary leading-[1.65]">已读到 {preview.page_count} 页 · {entries.length} 段内容</p></div><Button variant="link" type="button" className="flex-none" disabled={busy} onClick={() => { void (async () => {
          if (!(await confirm({
            title: "更换简历文件？",
            description: "本次核对内容会被清除，已保存的个人背景不受影响。",
            confirmLabel: "更换文件",
            danger: true,
          }))) return;
          setPreview(null); setEntries([]); setError(""); setConflict(false);
        })(); }}>更换文件</Button></div>
        <h3 ref={target} tabIndex={-1} className="m-0 text-16">核对个人背景</h3>
        <p>已有经历会保留，相同内容会跳过。请排除联系方式等无须保存的内容；未分类段落需选择保存位置。</p>
        {preview.warnings.includes("pages_without_text") ? <p role="status" className="m-0 border-t border-line-quiet py-3 text-ink-secondary">部分页面没有读到文字，请对照原文件检查是否遗漏。</p> : null}
        <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0"><legend className="mb-4 font-semibold">基本信息</legend>
          <p>已填写的信息会保留。你可在此核对或调整。</p>
          {([["city", "所在城市", 80], ["target", "期望方向", 160], ["summary", "职业概况", 1200]] as const).map(([key, label, max]) => <label className={FIELD} key={key}><span id={`resume-${key}-label`}>{label}</span>{key === "summary" ? <Textarea aria-labelledby={`resume-${key}-label`} maxLength={max} value={basics[key]} onChange={(e) => { basicEdits.current.add(key); setBasics({ ...basics, [key]: e.target.value }); }} /> : <Input aria-labelledby={`resume-${key}-label`} maxLength={max} value={basics[key]} onChange={(e) => { basicEdits.current.add(key); setBasics({ ...basics, [key]: e.target.value }); }} />}</label>)}
        </fieldset>
        <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0"><legend className="mb-4 font-semibold">经历与补充信息</legend>
          {entries.map((entry, index) => <section className={ENTRY + (!entry.selected ? EXCLUDED : "")} key={entry.id} aria-label={`第 ${index + 1} 段`}>
            <label className="flex items-center gap-2 font-semibold"><input type="checkbox" checked={entry.selected} onChange={(event) => edit(index, { selected: event.target.checked })} />导入第 {index + 1} 段</label>
            <label className={FIELD}><span>保存到</span><select className="h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper px-2 pr-8 text-13 text-ink" disabled={!entry.selected} value={entry.section} onChange={(e) => edit(index, { section: e.target.value as ResumeSection })}><option value="unassigned">待分类（请选择）</option><option value="work">工作经历</option><option value="projects">项目经历</option><option value="learning">教育经历</option><option value="summary">职业概况 / 技能补充</option></select></label>
            {entry.section !== "summary" ? <div className="grid gap-3"><label className={FIELD}><span>经历名称</span><Input disabled={!entry.selected} maxLength={160} value={entry.title} onChange={(e) => edit(index, { title: e.target.value })} /></label><div className="grid gap-3 max-md:grid-cols-1 [grid-template-columns:1fr_1fr]"><label className={FIELD}><span>单位 / 组织</span><Input disabled={!entry.selected} maxLength={160} value={entry.organization} onChange={(e) => edit(index, { organization: e.target.value })} /></label><label className={FIELD}><span>时间</span><Input disabled={!entry.selected} maxLength={80} value={entry.period} onChange={(e) => edit(index, { period: e.target.value })} /></label></div></div> : null}
            <label className={FIELD}><span id={`resume-description-${index}`}>内容</span><Textarea aria-labelledby={`resume-description-${index}`} disabled={!entry.selected} rows={4} maxLength={2400} value={entry.description} onChange={(e) => edit(index, { description: e.target.value })} /></label>
          </section>)}
        </fieldset>
        <details className="border-t border-line-quiet pt-4"><summary className="cursor-pointer">查看解析全文</summary><pre className="mt-3 mb-0 max-h-[300px] overflow-auto whitespace-pre-wrap font-inherit leading-[1.7] [overflow-wrap:anywhere]">{preview.text}</pre></details>
        <p className="m-0 border-t border-line-quiet py-3 text-ink-secondary" role="status">{merge.error ?? `将保存 ${merge.added} 段新内容，跳过 ${merge.duplicates} 段重复内容。`}</p>
      </>}
      {busy ? <p className="m-0 text-ink-secondary leading-[1.65]" role="status">{saving ? "正在保存核对后的个人背景，请稍候…" : "正在处理，请稍候…"}</p> : null}
      {error ? <ErrorNotice actions={conflict ? <Button variant="secondary" type="button" disabled={busy} onClick={() => void reload()}>读取最新背景并重新核对</Button> : undefined}>{error}</ErrorNotice> : null}
    </div>
  </SideDrawer>
  {confirmDialog}
  </>;
}
