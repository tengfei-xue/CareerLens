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

  return <main className="memory-page">
    <header className="topbar"><span className="brand">CR / 背景资料</span><Link href="/">返回研究</Link></header>

    <section className="memory-hero" aria-labelledby="memory-heading">
      <p className="eyebrow">背景资料 / 本地</p>
      <div className="memory-hero-row">
        <div className="memory-hero-copy">
          <h1 id="memory-heading">自己确认的背景事实</h1>
          <p className="memory-lead">每次研究前由你选择要复用的事实。资料变化不会修改已经确认的研究；资料不可用时，仍可返回研究页手工填写。</p>
        </div>
        <div className="memory-hero-status">
          <span className="memory-page-count">第 {page + 1} 页 · 本页 {facts.length} 条</span>
          <button type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新资料</button>
        </div>
      </div>
      <p className="notice">仅限本地受控主体的合成资料。不要保存真实简历、联系方式或凭证。确认保存只代表你的自述，不代表事实经过独立核验。</p>
    </section>

    {error && <p role="alert" className="notice">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</p>}
    {notice && <p role="status" className="notice">{notice}</p>}

    <div className="memory-layout">
      <section className="memory-library" aria-labelledby="saved-heading">
        <div className="section-heading">
          <div>
            <p className="eyebrow">资料库</p>
            <h2 id="saved-heading">已保存资料</h2>
          </div>
          <span className="memory-list-count">本页 {facts.length} 条</span>
        </div>
        {!facts.length && !busy && <div className="memory-empty">
          <p>这一页还没有背景事实。你可以在编辑区确认保存，或返回研究页直接填写。</p>
          <Link href="/">返回研究页手工填写</Link>
        </div>}
        <div className="memory-list">
          {facts.map((item, index) => <article className="memory-fact" key={item.id} aria-label={item.statement}>
            <div className="memory-fact-rail">
              <span className="memory-fact-index">{String(index + 1).padStart(2, "0")}</span>
              <span className={`memory-state memory-state-${factTone(item)}`}>{factState(item)}</span>
            </div>
            <div className="memory-fact-main">
              <div className="memory-fact-meta">
                <span>{item.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
                <span>版本 {item.revision}</span>
                <span>用户输入并显式确认</span>
              </div>
              <p className="memory-fact-statement">{item.statement}</p>
              <dl className="task-meta memory-fact-dates">
                <div><dt>确认时间</dt><dd>{date(item.confirmed_at)}</dd></div>
                <div><dt>更新时间</dt><dd>{date(item.updated_at)}</dd></div>
                {item.expires_at && <div><dt>到期时间</dt><dd>{date(item.expires_at)}</dd></div>}
              </dl>
              {item.excerpt && <blockquote><p>{item.excerpt}</p></blockquote>}
              <div className="plan-actions memory-fact-actions">
                <button type="button" className="secondary" disabled={busy} onClick={() => edit(item)}>纠正事实</button>
                <button type="button" className="secondary" disabled={busy || item.status === "invalidated"} onClick={() => setDecision({ fact: item, action: "invalidate" })}>使其失效</button>
                <button type="button" className="secondary" disabled={busy} onClick={() => setDecision({ fact: item, action: "delete" })}>删除正文</button>
              </div>
              {decision?.fact.id === item.id && <div className="notice" role="group" aria-label="确认资料变更">
                <p>{decision.action === "delete" ? "删除将清除这条背景事实的当前正文和原文片段，不能撤销。已复制到研究中的资料、已有报告和备份不会被追溯删除。" : "失效后不再允许用于新研究；已确认的研究保持原样。"}</p>
                <div className="plan-actions">
                  <button type="button" disabled={busy} onClick={() => void decide()}>{decision.action === "delete" ? "确认删除正文" : "确认失效"}</button>
                  <button type="button" className="secondary" disabled={busy} onClick={() => setDecision(null)}>取消</button>
                </div>
              </div>}
            </div>
          </article>)}
        </div>
        <nav className="plan-actions memory-pagination" aria-label="背景资料分页">
          <button type="button" className="secondary" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</button>
          <button type="button" className="secondary" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</button>
        </nav>
      </section>

      <aside className="memory-editor" aria-labelledby="memory-editor-heading">
        <div className="memory-editor-head">
          <p className="eyebrow">{editing ? "纠正 / 重新确认" : "新增 / 显式确认"}</p>
          <h2 id="memory-editor-heading">{editing ? "纠正并重新确认" : "保存一条背景事实"}</h2>
          <p className="muted">保存时必须勾选确认。确认只代表你的自述，不代表事实经过独立核验。</p>
        </div>
        <form className="task-form" onSubmit={save}>
          <fieldset className="plan-fields memory-fields" disabled={busy}>
            <legend className="visually-hidden">背景事实编辑</legend>
            <label htmlFor="memory-statement">事实陈述</label>
            <textarea id="memory-statement" maxLength={500} required value={statement} onChange={(event) => { setStatement(event.target.value); setConfirmed(false); }} />
            <label htmlFor="memory-excerpt">可选原文片段（须包含完整陈述）</label>
            <textarea id="memory-excerpt" maxLength={1000} value={excerpt} onChange={(event) => { setExcerpt(event.target.value); setConfirmed(false); }} />
            <label htmlFor="memory-evidence">事实状态</label>
            <select id="memory-evidence" value={evidence} onChange={(event) => { setEvidence(event.target.value as MemoryContent["evidence_status"]); setConfirmed(false); }}>
              <option value="self_reported">个人自述</option><option value="insufficient">证据不足</option>
            </select>
            <p className="notice"><label><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} required /> 我已核对这段合成资料，并明确确认保存。</label></p>
            <div className="plan-actions">
              <button type="submit" disabled={!confirmed}>{editing ? "确认纠正并保存" : "确认保存事实"}</button>
              {editing && <button type="button" className="secondary" onClick={reset}>取消纠正</button>}
            </div>
          </fieldset>
        </form>
        <p className="memory-editor-foot">研究前仍需主动选择并复制；复制后可编辑，后续资料变化不会回写。 <Link href="/">返回研究页</Link></p>
      </aside>
    </div>
  </main>;
}
