"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { correctMemory, deleteMemory, fetchMemory, invalidateMemory, saveMemory, type MemoryContent, type MemoryFact } from "../../lib/memory-api";

function message(error: unknown) {
  if (error instanceof TypeError || (error instanceof DOMException && error.name === "AbortError")) {
    return "背景资料暂不可用。你仍可返回研究页手工填写事实。";
  }
  return error instanceof Error ? error.message : "背景资料暂不可用，请稍后刷新。";
}
function date(value: string) { return new Date(value).toLocaleString("zh-CN"); }
function factState(item: MemoryFact) {
  if (item.status === "invalidated") return "已失效";
  if (item.expires_at && Date.parse(item.expires_at) <= Date.now()) return "已过期";
  return "有效";
}
function factTone(item: MemoryFact) {
  const state = factState(item);
  return state === "有效" ? "active" : state === "已过期" ? "expired" : "invalid";
}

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
  const [loaded, setLoaded] = useState(false);
  const lock = useRef(false);
  const attempt = useRef<{ signature: string; id: string } | null>(null);

  async function load(next: number) {
    const result = await fetchMemory(next);
    setFacts(result.facts); setPage(result.page); setLoaded(true);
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

  const editor = <section className="memory-editor" aria-labelledby="memory-editor-heading">
    <h2 id="memory-editor-heading">{editing ? "纠正这条事实" : "添加一条背景事实"}</h2>
    <form onSubmit={save}>
      <fieldset className="memory-fields" disabled={busy}>
        <legend className="visually-hidden">背景事实编辑</legend>
        <div className="field">
          <label htmlFor="memory-statement">事实陈述</label>
          <textarea id="memory-statement" maxLength={500} required value={statement} placeholder="例如：用 FastAPI 做过两年后端服务"
            onChange={(event) => { setStatement(event.target.value); setConfirmed(false); }} />
        </div>
        <div className="field-row">
          <div className="field">
            <label htmlFor="memory-evidence">事实状态</label>
            <select id="memory-evidence" value={evidence} onChange={(event) => { setEvidence(event.target.value as MemoryContent["evidence_status"]); setConfirmed(false); }}>
              <option value="self_reported">个人自述</option><option value="insufficient">证据不足</option>
            </select>
          </div>
        </div>
        <details className="fact-excerpt" open={!!excerpt}>
          <summary>附原文片段（可选）</summary>
          <label htmlFor="memory-excerpt" className="visually-hidden">原文片段</label>
          <p className="hint">片段必须包含完整的事实陈述。</p>
          <textarea id="memory-excerpt" maxLength={1000} value={excerpt} onChange={(event) => { setExcerpt(event.target.value); setConfirmed(false); }} />
        </details>
        <label className="memory-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} required />
          <span>我已核对这段合成资料，并明确确认保存。保存只代表你的自述，不代表经过核验。</span></label>
        <div className="actions">
          <button type="submit" disabled={!confirmed}>{editing ? "确认纠正并保存" : "确认保存事实"}</button>
          {editing && <button type="button" className="text-button" onClick={reset}>取消纠正</button>}
        </div>
      </fieldset>
    </form>
  </section>;

  return <main className="page memory-page">
    <header className="page-head page-head-row">
      <div>
        <h1 id="memory-heading">背景资料</h1>
        <p className="lede">保存你确认过的经历。新建研究时可以选择其中几条复制使用；之后修改这里，不会影响已经开始的研究。</p>
      </div>
    </header>

    {error && <p role="alert" className="notice">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</p>}
    {notice && <p role="status" className="notice">{notice}</p>}

    <div className="memory-layout">
      {editor}
      <section className="memory-library" aria-labelledby="saved-heading">
        <div className="memory-library-head">
          <h2 id="saved-heading">已保存</h2>
          <span className="muted">{facts.length ? `第 ${page + 1} 页 · ${facts.length} 条` : ""}</span>
          <button type="button" className="text-button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新资料</button>
        </div>
        {!loaded && !busy && <p className="memory-empty muted">暂时无法读取已保存的资料。你仍可以在<Link href="/research/new">新建研究</Link>里手工填写背景。</p>}
        {loaded && !facts.length && !busy && <p className="memory-empty muted">还没有保存的背景事实。可以在左侧添加，或者直接在<Link href="/research/new">新建研究</Link>里手工填写。</p>}
        <ul className="memory-list">
          {facts.map((item) => <li key={item.id}><article className={`memory-fact memory-fact-${factTone(item)}`} aria-label={item.statement}>
            <p className="memory-fact-statement">{item.statement}</p>
            {item.excerpt && <blockquote><p>{item.excerpt}</p></blockquote>}
            <p className="memory-fact-meta">
              <span className={`state state-${factTone(item)}`}>{factState(item)}</span>
              <span>{item.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
              <span>用户输入并显式确认</span>
              <span>版本 {item.revision}</span>
              <span title={`确认于 ${date(item.confirmed_at)}`}>更新于 {date(item.updated_at)}</span>
              {item.expires_at && <span>到期 {date(item.expires_at)}</span>}
            </p>
            <div className="memory-fact-actions">
              <button type="button" className="text-button" disabled={busy} onClick={() => edit(item)}>纠正事实</button>
              <button type="button" className="text-button" disabled={busy || item.status === "invalidated"} onClick={() => setDecision({ fact: item, action: "invalidate" })}>使其失效</button>
              <button type="button" className="text-button danger-text" disabled={busy} onClick={() => setDecision({ fact: item, action: "delete" })}>删除正文</button>
            </div>
            {decision?.fact.id === item.id && <div className="memory-decision" role="group" aria-label="确认资料变更">
              <p>{decision.action === "delete" ? "删除将清除这条背景事实的当前正文和原文片段，不能撤销。已复制到研究中的资料、已有报告和备份不会被追溯删除。" : "失效后不再允许用于新研究；已确认的研究保持原样。"}</p>
              <div className="actions">
                <button type="button" className={decision.action === "delete" ? "danger" : undefined} disabled={busy} onClick={() => void decide()}>{decision.action === "delete" ? "确认删除正文" : "确认失效"}</button>
                <button type="button" className="text-button" disabled={busy} onClick={() => setDecision(null)}>取消</button>
              </div>
            </div>}
          </article></li>)}
        </ul>
        {(page > 0 || facts.length >= 20) && <nav className="actions memory-pagination" aria-label="背景资料分页">
          <button type="button" className="text-button" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</button>
          <button type="button" className="text-button" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</button>
        </nav>}
      </section>
    </div>
  </main>;
}
