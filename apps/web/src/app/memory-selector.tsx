"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { fetchMemory, selectMemory, type MemoryFact } from "../lib/memory-api";
import type { ProfileFact } from "../lib/research-api";

export default function MemorySelector({ onCopy, onBusyChange }: { onCopy: (facts: ProfileFact[]) => void; onBusyChange: (busy: boolean) => void }) {
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [page, setPage] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const lock = useRef(false);
  const copy = useRef(onCopy);
  copy.current = onCopy; // Use latest manual inputs after an asynchronous request.
  async function perform(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; onBusyChange(true); setBusy(true); setNotice(null);
    try { await action(); }
    catch (error) { setNotice((error instanceof TypeError || (error instanceof DOMException && error.name === "AbortError") || !(error instanceof Error) ? "背景资料暂不可用。" : error.message) + " 手工输入仍然保留，可以直接生成计划。"); }
    finally { lock.current = false; onBusyChange(false); setBusy(false); }
  }
  async function load(next: number) {
    await perform(async () => {
      const result = await fetchMemory(next);
      setFacts(result.facts); setSelected([]); setPage(next); setLoaded(true);
    });
  }
  const available = (fact: MemoryFact) => fact.status === "active" && (!fact.expires_at || Date.parse(fact.expires_at) > Date.now());
  return <fieldset className="memory-pick" disabled={busy} aria-label="主动选择背景资料">
    <legend className="visually-hidden">复用已保存的背景资料</legend>
    <div className="memory-pick-head">
      <p className="memory-pick-text">已经保存过背景资料？可以选择最多 5 条复制到这里，复制后仍可编辑。</p>
      <div className="actions">
        <button type="button" className="secondary" onClick={() => void load(0)}>加载可选背景资料</button>
        <Link href="/memory">管理</Link>
      </div>
    </div>
    {loaded && <div className="memory-pick-body">
      {!facts.length && <p className="muted">这一页没有可选资料；可以继续手工填写。</p>}
      {facts.map((fact) => <label key={fact.id} className={available(fact) ? "memory-pick-item" : "memory-pick-item is-unavailable"}>
        <input type="checkbox" checked={selected.includes(fact.id)}
          disabled={!available(fact) || (!selected.includes(fact.id) && selected.length >= 5)}
          onChange={(event) => setSelected((values) => event.target.checked ? [...values, fact.id] : values.filter((id) => id !== fact.id))} />
        <span><span className="memory-pick-statement">{fact.statement}</span>
          <span className="muted">{fact.evidence_status === "self_reported" ? "个人自述" : "证据不足"} · 用户显式确认 · 版本 {fact.revision}{!available(fact) && " · 已失效或过期"}</span></span>
      </label>)}
      <div className="actions memory-pick-actions">
        <button type="button" disabled={!selected.length} onClick={() => void perform(async () => {
          const references = facts.filter((fact) => selected.includes(fact.id)).map(({ id, revision }) => ({ id, revision }));
          const profile = await selectMemory(references);
          copy.current(profile); setSelected([]); setNotice("已复制为本次普通事实。请核对后生成并审阅计划；尚未启动研究。");
        })}>复制所选事实到本次输入</button>
        <span className="muted">已选 {selected.length} / 5</span>
        <span className="memory-pick-pager">
          <button type="button" className="text-button" disabled={page === 0} onClick={() => void load(page - 1)}>上一页资料</button>
          <button type="button" className="text-button" disabled={facts.length < 20} onClick={() => void load(page + 1)}>下一页资料</button>
        </span>
      </div>
    </div>}
    {notice && <p role="status" className="notice">{notice}</p>}
  </fieldset>;
}
