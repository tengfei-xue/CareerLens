"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Plus } from "lucide-react";
import {
  acceptMemorySuggestion, deleteMemory, dismissMemorySuggestion, fetchMemory, fetchMemoryReuse,
  fetchMemorySuggestions, invalidateMemory, MemoryApiError, memoryState, memoryStatement, saveMemoryReuse,
  type MemoryFact, type MemoryReuse, type MemorySuggestion, type MemorySuggestions,
} from "../../lib/memory-api";
import { memoryPagination } from "../../lib/memory-pagination";
import { fetchPreferences, formatPreferenceTime, type DisplayTimezone } from "../../lib/preferences-api";
import { BTN_GHOST, BTN_PRIMARY, CARD_HEAD, CARD_TITLE, SURFACE_CARD } from "../ui/saas-surface";
import { useConfirm } from "../ui/use-confirm";
import MemoryEditor from "./memory-editor";

const sourceLabels = {
  user_entered: "手动添加", profile_work: "工作经历", profile_project: "项目经历",
  profile_learning: "学习经历", profile_target: "求职方向", task_answer: "准备回答",
};
const action = "cursor-pointer rounded px-1 py-1 text-[13px] font-medium text-blue-600 hover:underline disabled:opacity-50";

function ReuseSetting() {
  const [reuse, setReuse] = useState<MemoryReuse | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  useEffect(() => {
    let active = true;
    void fetchMemoryReuse().then((value) => { if (active) setReuse(value); })
      .catch(() => { if (active) setError("暂时无法读取复用设置。"); });
    return () => { active = false; };
  }, [reload]);

  async function toggle() {
    if (!reuse || saving) return;
    setSaving(true);
    setError("");
    try { setReuse(await saveMemoryReuse(!reuse.enabled, reuse.revision)); }
    catch {
      setError("未能确认设置已保存，请核对当前状态。");
      setReuse(null);
      setReload((value) => value + 1);
    } finally { setSaving(false); }
  }

  return <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-slate-600">
    <label className="flex items-center gap-2">
      <input type="checkbox" role="switch" checked={reuse?.enabled ?? false} disabled={saving || !reuse} onChange={() => void toggle()} />
      允许在准备时选用已确认的经历
    </label>
    {error ? <span role="alert" className="text-rose-700">{error} {!reuse ? <button className={action} onClick={() => {
      setError(""); setReload((value) => value + 1);
    }}>重新读取</button> : null}</span> : null}
  </div>;
}

function Suggestions({ onAdded }: { onAdded: () => void }) {
  const [includeAnswers, setIncludeAnswers] = useState(false);
  const [data, setData] = useState<MemorySuggestions | null>(null);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let active = true;
    setData(null);
    void fetchMemorySuggestions(includeAnswers).then((next) => { if (active) setData(next); })
      .catch(() => { if (active) setError("暂时无法读取建议。"); });
    return () => { active = false; };
  }, [includeAnswers, reload]);

  async function decide(item: MemorySuggestion, accept: boolean) {
    if (!data || saving) return;
    setSaving(true);
    setError("");
    try {
      if (accept) {
        await acceptMemorySuggestion(item, data.profile_revision);
        onAdded();
      } else await dismissMemorySuggestion(item, data.profile_revision);
      setReload((value) => value + 1);
    } catch (cause) {
      if (cause instanceof MemoryApiError && cause.status === 409) {
        setError("建议已更新，请核对最新内容。");
        setReload((value) => value + 1);
      } else setError("处理建议失败，请重试。");
    } finally { setSaving(false); }
  }

  return <section className={SURFACE_CARD} aria-label="经历建议">
    <div className={`${CARD_HEAD} flex-wrap`}>
      <h2 className={CARD_TITLE}>待确认的经历</h2>
      <label className="flex items-center gap-2 text-[13px] text-slate-600">
        <input type="checkbox" checked={includeAnswers} disabled={saving}
          onChange={(event) => { setError(""); setIncludeAnswers(event.target.checked); }} />包含准备时的回答
      </label>
    </div>
    {error ? <p role="alert" className="m-0 px-5 py-3 text-[13px] text-rose-700">{error} <button className={action}
      onClick={() => { setError(""); setReload((value) => value + 1); }}>重新读取</button></p> : null}
    {data?.suggestions.length ? <ul className="m-0 list-none divide-y divide-slate-100 p-0">
      {data.suggestions.map((item) => <li key={item.id} className="space-y-2 px-5 py-4">
        <div className="text-[12px] text-slate-500">{item.source === "task_answer"
          ? <Link href={`/research/${item.task_id}`}>查看原回答所在任务</Link> : `个人背景 · ${sourceLabels[item.source]}`}</div>
        <p className="m-0 text-[14px] leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]">{item.statement}</p>
        <div className="flex flex-wrap gap-3">
          <button className={action} disabled={saving} onClick={() => void decide(item, true)}>确认并保存</button>
          <button className={`${action} text-slate-500`} disabled={saving} onClick={() => void decide(item, false)}>暂不采纳</button>
        </div>
      </li>)}
    </ul> : !error ? <p className="m-0 px-5 py-4 text-[13px] text-slate-500">{data ? "没有待确认的经历。" : "正在读取建议…"}</p> : null}
  </section>;
}

export default function MemoryManager({ returnTo }: { returnTo: string | null }) {
  const [page, setPage] = useState(0);
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [timezone, setTimezone] = useState<DisplayTimezone>("Asia/Shanghai");
  const [editor, setEditor] = useState<MemoryFact | "new" | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState(false);
  const epoch = useRef(0);
  const { confirm, dialog } = useConfirm();
  const busy = loading || saving;
  const pages = memoryPagination(page, facts.length);

  const load = useCallback(async (next: number) => {
    const current = ++epoch.current;
    setLoading(true);
    setError("");
    try {
      const result = await fetchMemory(next);
      if (current !== epoch.current) return;
      setFacts(result.facts);
      setPage(result.page);
    } catch { if (current === epoch.current) setError("暂时无法读取我的经历。"); }
    finally { if (current === epoch.current) setLoading(false); }
  }, []);

  useEffect(() => {
    void load(0);
    void fetchPreferences().then((preferences) => setTimezone(preferences.timezone)).catch(() => {});
    return () => { epoch.current++; };
  }, [load]);

  function added() {
    setNotice("经历已保存。");
    void load(0);
  }

  async function remove(item: MemoryFact, erase: boolean) {
    if (busy || !await confirm({
      title: erase ? "删除这条经历？" : "将这条经历标为失效？",
      description: erase ? "经历正文和原文片段将被永久删除。已保存的草案、历史任务和备份仍可能含有副本。"
        : "新的准备将无法使用这条经历。之后可以修改并重新确认。",
      confirmLabel: erase ? "确认删除" : "确认失效", danger: true,
    })) return;
    setNotice("");
    setSaving(true);
    try {
      if (erase) await deleteMemory(item);
      else await invalidateMemory(item);
      setNotice(erase ? "经历已删除。" : "经历已失效。");
      await load(erase && facts.length === 1 && page > 0 ? page - 1 : page);
    } catch (cause) { setError(cause instanceof MemoryApiError ? cause.message : "未能确认操作结果，请重新读取。"); }
    finally { setSaving(false); }
  }

  return <div className="w-full min-w-0 space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div className="space-y-2">
        <Link className="inline-flex items-center gap-1 text-[13px] text-slate-500 hover:text-blue-600" href={returnTo ?? "/profile"}>
          <ArrowLeft className="size-4" />{returnTo ? "返回上一页" : "返回我的背景"}
        </Link>
        <h1 className="m-0 text-2xl font-semibold tracking-tight text-slate-900">我的经历</h1>
      </div>
      <div className="flex flex-wrap gap-2">
        <button className={BTN_GHOST} aria-expanded={review} onClick={() => setReview(!review)}>{review ? "收起建议" : "查看经历建议"}</button>
        <button className={BTN_PRIMARY} onClick={() => setEditor("new")} disabled={busy}><Plus className="size-4" />添加经历</button>
      </div>
    </header>
    <ReuseSetting />
    {review ? <Suggestions onAdded={added} /> : null}
    {notice ? <p className="m-0 text-[13px] text-emerald-700" role="status">{notice}</p> : null}
    {error ? <p className="m-0 text-[13px] text-rose-700" role="alert">{error} <button className={action} disabled={busy} onClick={() => void load(page)}>重新读取</button></p> : null}
    <section className={SURFACE_CARD} aria-busy={loading} aria-label="已确认的经历">
      {facts.length ? <div className="divide-y divide-slate-100">{facts.map((item) => {
        const status = memoryState(item);
        return <article className="space-y-2 px-5 py-4" key={item.id}>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-slate-500">
            <span>{sourceLabels[item.provenance_kind]}</span><span>版本 {item.revision}</span>
            <span>{item.evidence_status === "self_reported" ? "本人自述" : "依据不足"}</span>
            {status !== "有效" ? <span className="text-amber-700">{status}</span> : null}
            {item.expires_at ? <span>有效期至 {formatPreferenceTime(item.expires_at, timezone)}</span> : null}
          </div>
          <p className="m-0 text-[14px] leading-relaxed whitespace-pre-wrap text-slate-900 [overflow-wrap:anywhere]">{memoryStatement(item)}</p>
          {item.excerpt ? <details className="text-[13px] leading-relaxed whitespace-pre-wrap text-slate-600 [overflow-wrap:anywhere]"><summary className="cursor-pointer">原文片段</summary>{item.excerpt}</details> : null}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {item.last_used_task_id ? <Link href={`/research/${item.last_used_task_id}`} className="mr-auto text-[12px] text-slate-500 hover:underline">上次使用 · {formatPreferenceTime(item.last_used_at, timezone)}</Link> : null}
            <button className={action} disabled={busy} onClick={() => setEditor(item)}>{item.status === "invalidated" ? "修改并恢复" : "修改"}</button>
            {status === "有效" ? <button className={`${action} text-slate-600`} disabled={busy} onClick={() => void remove(item, false)}>标为失效</button> : null}
            <button className={`${action} text-rose-600`} disabled={busy} onClick={() => void remove(item, true)}>删除</button>
          </div>
        </article>;
      })}</div> : <p className="m-0 px-5 py-8 text-center text-[14px] text-slate-500">{loading ? "正在读取经历…" : error ? "经历列表暂不可用" : page ? "本页没有更多经历" : "还没有已确认的经历"}</p>}
      {!pages.hidden ? <div className="flex items-center justify-end gap-3 border-t border-slate-100 px-5 py-3 text-[13px]">
        <button className={BTN_GHOST} disabled={busy || !pages.hasPrev} onClick={() => void load(page - 1)}>上一页</button>
        第 {page + 1} 页
        <button className={BTN_GHOST} disabled={busy || !pages.hasNext} onClick={() => void load(page + 1)}>下一页</button>
      </div> : null}
    </section>
    {editor ? <MemoryEditor original={editor === "new" ? null : editor} onClose={() => setEditor(null)} onSaved={() => { setEditor(null); added(); }} /> : null}
    {dialog}
  </div>;
}
