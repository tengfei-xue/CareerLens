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
    catch (error) { setNotice((error instanceof Error ? error.message : "背景资料不可用。") + " 手工输入仍然保留，可以直接生成计划。"); }
    finally { lock.current = false; onBusyChange(false); setBusy(false); }
  }
  async function load(next: number) {
    await perform(async () => {
      const result = await fetchMemory(next);
      setFacts(result.facts); setSelected([]); setPage(next); setLoaded(true);
    });
  }
  const available = (fact: MemoryFact) => fact.status === "active" && (!fact.expires_at || Date.parse(fact.expires_at) > Date.now());
  return <fieldset className="fact-fields" disabled={busy} aria-label="主动选择背景资料">
    <legend>可选：复用已确认的合成背景资料</legend>
    <p>仅在你加载并主动选择后复制；最多 5 条。复制后请继续审阅事实与计划。资料变化不会更改本次输入或已确认研究。</p>
    <Link href="/memory">管理背景资料</Link>{" "}
    <button type="button" className="secondary" onClick={() => void load(0)}>加载可选背景资料</button>
    {loaded && <>
      {!facts.length && <p>这一页没有可选资料；可以继续手工填写。</p>}
      {facts.map((fact) => <label key={fact.id} style={{ display: "block" }}>
        <input type="checkbox" style={{ width: "auto" }} checked={selected.includes(fact.id)}
          disabled={!available(fact) || (!selected.includes(fact.id) && selected.length >= 5)}
          onChange={(event) => setSelected((values) => event.target.checked ? [...values, fact.id] : values.filter((id) => id !== fact.id))} />
        {fact.statement} · {fact.evidence_status === "self_reported" ? "个人自述" : "证据不足"} · 用户显式确认 · 版本 {fact.revision}{!available(fact) && " · 已失效或过期"}
      </label>)}
      <div className="plan-actions">
        <button type="button" disabled={!selected.length} onClick={() => void perform(async () => {
          const references = facts.filter((fact) => selected.includes(fact.id)).map(({ id, revision }) => ({ id, revision }));
          const profile = await selectMemory(references);
          copy.current(profile); setSelected([]); setNotice("已复制为本次普通事实。请核对后生成并审阅计划；尚未启动研究。");
        })}>复制所选事实到本次输入</button>
        <button type="button" className="secondary" disabled={page === 0} onClick={() => void load(page - 1)}>上一页资料</button>
        <button type="button" className="secondary" disabled={facts.length < 20} onClick={() => void load(page + 1)}>下一页资料</button>
      </div>
    </>}
    {notice && <p role="status" className="notice">{notice}</p>}
  </fieldset>;
}
