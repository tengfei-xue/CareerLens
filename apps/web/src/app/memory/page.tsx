"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { correctMemory, deleteMemory, fetchMemory, invalidateMemory, saveMemory, type MemoryContent, type MemoryFact } from "../../lib/memory-api";

function message(error: unknown) {
  return error instanceof Error ? error.message : "背景资料暂不可用，请稍后刷新。";
}
function date(value: string) { return new Date(value).toLocaleString("zh-CN"); }

export default function MemoryPage() {
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [page, setPage] = useState(0);
  const [statement, setStatement] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [evidence, setEvidence] = useState<MemoryContent["evidence_status"]>("self_reported");
  const [confirmed, setConfirmed] = useState(false);
  const [editing, setEditing] = useState<MemoryFact | null>(null);
  const [decision, setDecision] = useState<{ fact: MemoryFact; action: "delete" | "invalidate" } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const lock = useRef(false);
  const attempt = useRef<{ signature: string; id: string } | null>(null);

  async function load(next: number) {
    const result = await fetchMemory(next);
    setFacts(result.facts); setPage(result.page);
  }
  async function perform(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(null); setNotice(null);
    try { await action(); }
    catch (reason) { setError(message(reason)); }
    finally { lock.current = false; setBusy(false); }
  }
  useEffect(() => { void perform(() => load(0)); }, []);

  function reset() {
    setEditing(null); setStatement(""); setExcerpt(""); setEvidence("self_reported");
    setConfirmed(false); attempt.current = null;
  }
  function edit(item: MemoryFact) {
    setEditing(item); setStatement(item.statement); setExcerpt(item.excerpt ?? "");
    setEvidence(item.evidence_status); setConfirmed(false); setDecision(null); setNotice(null);
    document.getElementById("memory-statement")?.focus();
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!confirmed) return;
    const content: MemoryContent = { statement: statement.trim(), excerpt: excerpt.trim() || null,
      evidence_status: evidence, confirmed: true, expires_at: editing?.expires_at ?? null };
    const signature = JSON.stringify(content);
    if (!attempt.current || attempt.current.signature !== signature) {
      attempt.current = { signature, id: crypto.randomUUID() };
    }
    const id = attempt.current.id;
    await perform(async () => {
      const saved = editing ? await correctMemory(editing, content) : await saveMemory(id, content);
      setFacts((rows) => [saved, ...rows.filter((row) => row.id !== saved.id)].slice(0, 20));
      reset(); setNotice("已确认并保存背景事实。下次研究时仍需主动选择。");
    });
  }
  async function decide() {
    if (!decision) return;
    const { fact, action } = decision;
    await perform(async () => {
      if (action === "delete") {
        await deleteMemory(fact); setFacts((rows) => rows.filter((row) => row.id !== fact.id));
        setNotice("已删除当前背景事实正文。已复制到研究中的资料和已有报告仍保留。");
      } else {
        const changed = await invalidateMemory(fact);
        setFacts((rows) => rows.map((row) => row.id === changed.id ? changed : row));
        setNotice("已失效；这条事实不能再用于新研究。你可以纠正并重新确认。");
      }
      if (editing?.id === fact.id) reset();
      setDecision(null);
    });
  }

  return <main>
    <header className="topbar"><span className="brand">CR / 背景资料</span><Link href="/">返回研究</Link></header>
    <section className="workspace" aria-labelledby="memory-heading">
      <div className="section-heading"><h1 id="memory-heading">自己确认的背景事实</h1><button type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新资料</button></div>
      <p className="notice">仅限本地受控主体的合成资料。不要保存真实简历、联系方式或凭证。确认保存只代表你的自述，不代表事实经过独立核验。</p>
      <p className="report-goal">每次研究前由你选择要复用的事实。资料变化不会修改已经确认的研究；资料不可用时，仍可返回研究页手工填写。</p>
      {error && <p role="alert" className="notice">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</p>}
      {notice && <p role="status" className="notice">{notice}</p>}
      <form className="task-form" onSubmit={save}>
        <fieldset className="plan-fields" disabled={busy}>
          <legend><h2>{editing ? "纠正并重新确认" : "保存一条背景事实"}</h2></legend>
          <label htmlFor="memory-statement">事实陈述</label>
          <textarea id="memory-statement" maxLength={500} required value={statement} onChange={(event) => { setStatement(event.target.value); setConfirmed(false); }} />
          <label htmlFor="memory-excerpt">可选原文片段（须包含完整陈述）</label>
          <textarea id="memory-excerpt" maxLength={1000} value={excerpt} onChange={(event) => { setExcerpt(event.target.value); setConfirmed(false); }} />
          <label htmlFor="memory-evidence">事实状态</label>
          <select id="memory-evidence" value={evidence} onChange={(event) => { setEvidence(event.target.value as MemoryContent["evidence_status"]); setConfirmed(false); }}>
            <option value="self_reported">个人自述</option><option value="insufficient">证据不足</option>
          </select>
          <p className="notice"><label><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} required /> 我已核对这段合成资料，并明确确认保存。</label></p>
          <div className="plan-actions"><button type="submit" disabled={!confirmed}>{editing ? "确认纠正并保存" : "确认保存事实"}</button>{editing && <button type="button" className="secondary" onClick={reset}>取消纠正</button>}</div>
        </fieldset>
      </form>
    </section>
    <section className="task-section" aria-labelledby="saved-heading">
      <div className="section-heading"><h2 id="saved-heading">已保存资料</h2><span>第 {page + 1} 页</span></div>
      {!facts.length && !busy && <p>这一页还没有背景事实。你可以在上方确认保存，或返回研究页直接填写。</p>}
      {facts.map((item) => <article className="claim" key={item.id} aria-label={item.statement}>
        <div className="claim-heading"><span>{item.status === "invalidated" ? "已失效" : item.expires_at && Date.parse(item.expires_at) <= Date.now() ? "已过期" : "有效"}</span><span>{item.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span><span>版本 {item.revision}</span></div>
        <p className="plan-text">{item.statement}</p>
        <dl className="task-meta"><div><dt>来源</dt><dd>用户输入并显式确认</dd></div><div><dt>确认时间</dt><dd>{date(item.confirmed_at)}</dd></div><div><dt>更新时间</dt><dd>{date(item.updated_at)}</dd></div>{item.expires_at && <div><dt>到期时间</dt><dd>{date(item.expires_at)}</dd></div>}</dl>
        {item.excerpt && <blockquote><p>{item.excerpt}</p></blockquote>}
        <div className="plan-actions"><button type="button" className="secondary" disabled={busy} onClick={() => edit(item)}>纠正事实</button><button type="button" className="secondary" disabled={busy || item.status === "invalidated"} onClick={() => setDecision({ fact: item, action: "invalidate" })}>使其失效</button><button type="button" className="secondary" disabled={busy} onClick={() => setDecision({ fact: item, action: "delete" })}>删除正文</button></div>
        {decision?.fact.id === item.id && <div className="notice" role="group" aria-label="确认资料变更"><p>{decision.action === "delete" ? "删除将清除这条背景事实的当前正文和原文片段，不能撤销。已复制到研究中的资料、已有报告和备份不会被追溯删除。" : "失效后不再允许用于新研究；已确认的研究保持原样。"}</p><div className="plan-actions"><button type="button" disabled={busy} onClick={() => void decide()}>{decision.action === "delete" ? "确认删除正文" : "确认失效"}</button><button type="button" className="secondary" disabled={busy} onClick={() => setDecision(null)}>取消</button></div></div>}
      </article>)}
      <nav className="plan-actions" aria-label="背景资料分页"><button type="button" className="secondary" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</button><button type="button" className="secondary" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</button></nav>
    </section>
  </main>;
}
