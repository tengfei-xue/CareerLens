"use client";

import { useEffect, useRef, useState } from "react";
import { ProfileApiError, type PersonalProfile } from "../lib/profile-api";
import { mergeResume, parseResume, type ResumeEntry, type ResumePreview, type ResumeSection } from "../lib/resume-import";
import SideDrawer from "./ui/overlays";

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
  const merge = mergeResume(base, entries, basics);

  useEffect(() => {
    const leave = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    if (preview || busy) window.addEventListener("beforeunload", leave);
    return () => window.removeEventListener("beforeunload", leave);
  }, [preview, busy]);
  useEffect(() => { if (preview) target.current?.focus(); }, [preview]);

  function close() {
    if (active.current) return;
    if (preview && !window.confirm("退出后将清除本次解析和核对内容，个人背景不会更改。确定退出吗？")) return;
    onClose();
  }
  async function parse() {
    if (!file || active.current) return;
    if (preview && !window.confirm("重新解析会清除当前核对内容，确定继续吗？")) return;
    active.current = true; setBusy(true); setError("");
    try {
      const result = await parseResume(file);
      setPreview(result); setEntries(result.entries); setConflict(false); basicEdits.current.clear();
      setBasics({ city: base.basics.city || result.basics.city, target: base.basics.target || result.basics.target, summary: base.basics.summary });
    } catch (cause) { setError(cause instanceof Error ? cause.message : "解析未完成，请重试。"); }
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
      setError(collision ? "个人背景已在其他位置更新。核对内容已保留，请读取最新背景后再次确认。" : "保存未确认，核对内容已保留。可重试同一保存请求，请勿重复导入。");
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
    city: basicEdits.current.has("city") ? value.city : base.basics.city || value.city,
    target: basicEdits.current.has("target") ? value.target : base.basics.target || value.target,
    summary: basicEdits.current.has("summary") ? value.summary : base.basics.summary,
  })); }, [base.basics]);

  return <SideDrawer open title="导入简历" caption="解析 → 核对内容 → 确认保存" onClose={close} footer={<>
    <button className="btn btn-secondary" disabled={busy} onClick={close}>取消</button>
    {preview ? <button className="btn btn-primary" disabled={busy || conflict || !!merge.error} onClick={() => void save()}>{saving ? "正在保存…" : "确认并保存个人背景"}</button> : <button className="btn btn-primary" disabled={busy || !file} onClick={() => void parse()}>{busy ? "正在解析…" : "解析简历"}</button>}
  </>}>
    <div className="resume-import" aria-busy={busy}>
      <p className="resume-privacy">文件仅用于本次解析，不会加入资料库或发送给模型。确认后只保存你核对过的个人背景。</p>
      {!preview ? <div className="resume-file-picker"><label htmlFor="resume-file">选择简历文件</label><input id="resume-file" type="file" accept=".pdf,.txt,.md" disabled={busy} onChange={(event) => { setFile(event.target.files?.[0] ?? null); setError(""); }} /><p>PDF、TXT 或 Markdown · 最大 2 MB · PDF 最多 20 页</p><p>扫描件请先转为可复制文字的文件。文本文件支持 UTF-8 / UTF-16。</p></div> : <>
        <div className="resume-file-summary"><div><strong>{file?.name}</strong><p>已读到 {preview.page_count} 页 · {entries.length} 段内容</p></div><button className="link-action" disabled={busy} onClick={() => { if (window.confirm("更换文件会清除本次核对内容，确定继续吗？")) { setPreview(null); setEntries([]); setError(""); setConflict(false); } }}>更换文件</button></div>
        <h3 ref={target} tabIndex={-1}>核对个人背景</h3>
        <p>已有经历会保留，相同内容会跳过。请排除联系方式等无须保存的内容；未分类段落需选择保存位置。</p>
        {preview.warnings.includes("pages_without_text") ? <p role="status" className="resume-warning">部分页面没有读到文字，请对照原文件检查是否遗漏。</p> : null}
        <fieldset disabled={busy} className="resume-basics"><legend>基本信息</legend>
          <p>已填写的信息会保留。你可在此核对或调整。</p>
          {([["city", "所在城市", 80], ["target", "期望方向", 160], ["summary", "职业概况", 1200]] as const).map(([key, label, max]) => <label className="field" key={key}><span id={`resume-${key}-label`}>{label}</span>{key === "summary" ? <textarea className="control" aria-labelledby={`resume-${key}-label`} maxLength={max} value={basics[key]} onChange={(e) => { basicEdits.current.add(key); setBasics({ ...basics, [key]: e.target.value }); }} /> : <input className="control" aria-labelledby={`resume-${key}-label`} maxLength={max} value={basics[key]} onChange={(e) => { basicEdits.current.add(key); setBasics({ ...basics, [key]: e.target.value }); }} />}</label>)}
        </fieldset>
        <fieldset disabled={busy} className="resume-entries"><legend>经历与补充信息</legend>
          {entries.map((entry, index) => <section className={"resume-entry" + (!entry.selected ? " is-excluded" : "")} key={entry.id} aria-label={`第 ${index + 1} 段`}>
            <label className="resume-include"><input type="checkbox" checked={entry.selected} onChange={(event) => edit(index, { selected: event.target.checked })} />导入第 {index + 1} 段</label>
            <label className="field"><span>保存到</span><select className="control" disabled={!entry.selected} value={entry.section} onChange={(e) => edit(index, { section: e.target.value as ResumeSection })}><option value="unassigned">待分类（请选择）</option><option value="work">工作经历</option><option value="projects">项目经历</option><option value="learning">教育经历</option><option value="summary">职业概况 / 技能补充</option></select></label>
            {entry.section !== "summary" ? <div className="resume-entry-fields"><label className="field"><span>经历名称</span><input className="control" disabled={!entry.selected} maxLength={160} value={entry.title} onChange={(e) => edit(index, { title: e.target.value })} /></label><div className="resume-pair"><label className="field"><span>单位 / 组织</span><input className="control" disabled={!entry.selected} maxLength={160} value={entry.organization} onChange={(e) => edit(index, { organization: e.target.value })} /></label><label className="field"><span>时间</span><input className="control" disabled={!entry.selected} maxLength={80} value={entry.period} onChange={(e) => edit(index, { period: e.target.value })} /></label></div></div> : null}
            <label className="field"><span id={`resume-description-${index}`}>内容</span><textarea className="control" aria-labelledby={`resume-description-${index}`} disabled={!entry.selected} rows={4} maxLength={2400} value={entry.description} onChange={(e) => edit(index, { description: e.target.value })} /></label>
          </section>)}
        </fieldset>
        <details className="resume-original"><summary>查看解析全文</summary><pre>{preview.text}</pre></details>
        <p className="resume-import-summary" role="status">{merge.error ?? `将保存 ${merge.added} 段新内容，跳过 ${merge.duplicates} 段重复内容。`}</p>
      </>}
      {busy ? <p role="status">{saving ? "正在保存核对后的个人背景，请稍候…" : "正在处理，请稍候…"}</p> : null}
      {error ? <div role="alert" className="resume-error"><p>{error}</p>{conflict ? <button className="btn btn-secondary" disabled={busy} onClick={() => void reload()}>读取最新背景并重新核对</button> : null}</div> : null}
    </div>
  </SideDrawer>;
}
