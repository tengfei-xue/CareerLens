"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import { CapabilityGap } from "../../components/ui/status";
import StatusLabel from "../../components/ui/status";
import { CheckboxRow, SelectField, TextAreaField } from "../../components/ui/form";
import { Callout, EmptyState, LoadingRegion } from "../../components/ui/states";
import {
  correctMemory, deleteMemory, fetchMemory, invalidateMemory, saveMemory, MemoryApiError,
  type MemoryContent, type MemoryFact,
} from "../../lib/memory-api";

function isDisabled(error: unknown): boolean {
  return error instanceof MemoryApiError && (error.status === 404 || error.status === 501);
}

function message(error: unknown) {
  if (error instanceof TypeError || (error instanceof DOMException && error.name === "AbortError")) {
    return "背景资料服务暂不可用。你仍可以在新建研究里手工填写事实。";
  }
  return error instanceof Error ? error.message : "背景资料服务暂不可用，请稍后刷新。";
}

function date(value: string) {
  return new Date(value).toLocaleString("zh-CN");
}

function factState(item: MemoryFact) {
  if (item.status === "invalidated") return "已失效";
  if (item.expires_at && Date.parse(item.expires_at) <= Date.now()) return "已过期";
  return "有效";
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
  const [disabled, setDisabled] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const lock = useRef(false);
  const attempt = useRef<{ signature: string; id: string } | null>(null);

  async function load(next: number) {
    try {
      const result = await fetchMemory(next);
      setFacts(result.facts);
      setPage(result.page);
      setLoaded(true);
      setDisabled(false);
    } catch (reason) {
      if (isDisabled(reason)) setDisabled(true);
      throw reason;
    }
  }

  async function perform(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(null);
    setNotice(null);
    try { await action(); }
    catch (reason) { setError(message(reason)); }
    finally { lock.current = false; setBusy(false); }
  }

  useEffect(() => { void perform(() => load(0)); }, []);

  function reset() {
    setEditing(null);
    setStatement("");
    setExcerpt("");
    setEvidence("self_reported");
    setConfirmed(false);
    attempt.current = null;
  }

  function edit(item: MemoryFact) {
    setEditing(item);
    setStatement(item.statement);
    setExcerpt(item.excerpt ?? "");
    setEvidence(item.evidence_status);
    setConfirmed(false);
    setDecision(null);
    setNotice(null);
    document.getElementById("memory-statement")?.focus();
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!confirmed) return;
    const content: MemoryContent = {
      statement: statement.trim(),
      excerpt: excerpt.trim() || null,
      evidence_status: evidence,
      confirmed: true,
      expires_at: editing?.expires_at ?? null,
    };
    const signature = JSON.stringify(content);
    if (!attempt.current || attempt.current.signature !== signature) {
      attempt.current = { signature, id: crypto.randomUUID() };
    }
    const id = attempt.current.id;
    await perform(async () => {
      const saved = editing ? await correctMemory(editing, content) : await saveMemory(id, content);
      setFacts((rows) => [saved, ...rows.filter((row) => row.id !== saved.id)].slice(0, 20));
      reset();
      setNotice("已确认并保存背景事实。下次研究时仍需主动选择。");
    });
  }

  async function decide() {
    if (!decision) return;
    const { fact, action } = decision;
    await perform(async () => {
      if (action === "delete") {
        await deleteMemory(fact);
        setFacts((rows) => rows.filter((row) => row.id !== fact.id));
        setNotice("已删除当前背景事实正文。已复制到研究中的资料和已有报告仍保留。");
      } else {
        const changed = await invalidateMemory(fact);
        setFacts((rows) => rows.map((row) => (row.id === changed.id ? changed : row)));
        setNotice("已失效；这条事实不能再用于新研究。你可以纠正并重新确认。");
      }
      if (editing?.id === fact.id) reset();
      setDecision(null);
    });
  }

  const editor = (
    <Panel title={editing ? "纠正这条事实" : "添加一条背景事实"} caption="保存只代表你的自述，不代表经过核验">
      <form onSubmit={save}>
        <fieldset className="field-set" disabled={busy}>
          <legend className="visually-hidden">背景事实编辑</legend>
          <TextAreaField
            id="memory-statement"
            label="事实陈述"
            hint="一条一件事，最多 500 字。"
            maxLength={500}
            required
            rows={4}
            value={statement}
            placeholder="例如：用 FastAPI 做过两年后端服务"
            onChange={(event) => { setStatement(event.target.value); setConfirmed(false); }}
          />
          <div className="form-grid">
            <SelectField
              id="memory-evidence"
              label="事实状态"
              value={evidence}
              onChange={(event) => { setEvidence(event.target.value as MemoryContent["evidence_status"]); setConfirmed(false); }}
            >
              <option value="self_reported">个人自述</option>
              <option value="insufficient">证据不足</option>
            </SelectField>
          </div>
          <details className="disclosure" open={Boolean(excerpt)}>
            <summary>附原文片段（可选）</summary>
            <TextAreaField
              id="memory-excerpt"
              label="原文片段"
              hint="片段必须包含完整的事实陈述。"
              maxLength={1000}
              rows={4}
              value={excerpt}
              onChange={(event) => { setExcerpt(event.target.value); setConfirmed(false); }}
            />
          </details>
          <CheckboxRow checked={confirmed} onChange={setConfirmed}>
            我已核对这段资料，并明确确认保存。保存只代表你的自述，不代表经过核验。
          </CheckboxRow>
          <div className="row submit-bar-inline">
            <button className="btn btn-primary" type="submit" disabled={!confirmed}>
              {editing ? "确认纠正并保存" : "确认保存事实"}
            </button>
            {editing ? <button className="btn btn-quiet" type="button" onClick={reset}>取消纠正</button> : null}
          </div>
        </fieldset>
      </form>
    </Panel>
  );

  return (
    <>
      <PageHeader
        title="长期记忆"
        subtitle="保存你确认过的经历，新建研究时可选择其中几条复制使用"
        actions={<Link className="btn btn-primary" href="/research/new">新建研究</Link>}
      />

      {error && !disabled ? <Callout tone="warning" title="操作没有完成">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</Callout> : null}
      {notice ? <p className="notice" role="status">{notice}</p> : null}

      {disabled ? (
        <Panel title="用户已确认的记忆">
          <EmptyState title="当前没有已确认的记忆" actions={<Link className="btn btn-primary" href="/profile">改用本机背景草稿</Link>}>
            长期记忆接口在当前运行时未启用；个人背景页的草稿保存在本浏览器，并在新建研究时带入。
          </EmptyState>
        </Panel>
      ) : null}

      {disabled ? (
        <Panel title="待审核建议" caption="服务端没有提供建议接口">
          <p className="panel-empty">没有可审核的建议；记忆事实只能由你手动确认后保存。</p>
        </Panel>
      ) : null}

      {!disabled ? (
        <div className="two-col">
          <div>{editor}</div>
          <div>
            <Panel
              title="已保存"
              caption={facts.length ? `第 ${page + 1} 页 · ${facts.length} 条` : "服务端记忆事实"}
              headAction={<button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新资料</button>}
            >
              {busy && !loaded ? <LoadingRegion label="正在读取记忆事实…" /> : null}
              {!loaded && !busy ? <p className="panel-empty">暂时无法读取已保存的资料。你仍可以在新建研究里手工填写背景。</p> : null}
              {loaded && !facts.length && !busy ? <p className="panel-empty">还没有保存的背景事实。</p> : null}
              <ul className="memory-list">
                {facts.map((item) => (
                  <li key={item.id} className="memory-fact" data-state={factState(item)}>
                    <p className="memory-fact-statement">{item.statement}</p>
                    {item.excerpt ? <blockquote><p>{item.excerpt}</p></blockquote> : null}
                    <p className="memory-fact-meta">
                      <StatusLabel
                        label={factState(item)}
                        tone={factState(item) === "有效" ? "green" : factState(item) === "已过期" ? "amber" : "gray"}
                      />
                      <span className="tiny muted">{item.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
                      <span className="tiny muted">版本 {item.revision}</span>
                      <span className="tiny muted" title={`确认于 ${date(item.confirmed_at)}`}>更新于 {date(item.updated_at)}</span>
                      {item.expires_at ? <span className="tiny muted">到期 {date(item.expires_at)}</span> : null}
                    </p>
                    <div className="memory-fact-actions">
                      <button type="button" className="link-action" disabled={busy} onClick={() => edit(item)}>纠正事实</button>
                      <button type="button" className="link-action" disabled={busy || item.status === "invalidated"} onClick={() => setDecision({ fact: item, action: "invalidate" })}>使其失效</button>
                      <button type="button" className="link-action is-danger" disabled={busy} onClick={() => setDecision({ fact: item, action: "delete" })}>删除正文</button>
                    </div>
                    {decision?.fact.id === item.id ? (
                      <div className="memory-decision" role="group" aria-label="确认资料变更">
                        <p>{decision.action === "delete"
                          ? "删除将清除这条背景事实的当前正文和原文片段，不能撤销。已复制到研究中的资料、已有报告和备份不会被追溯删除。"
                          : "失效后不再允许用于新研究；已确认的研究保持原样。"}</p>
                        <div className="row">
                          <button type="button" className={decision.action === "delete" ? "btn btn-danger btn-sm" : "btn btn-primary btn-sm"} disabled={busy} onClick={() => void decide()}>
                            {decision.action === "delete" ? "确认删除正文" : "确认失效"}
                          </button>
                          <button type="button" className="btn btn-quiet btn-sm" disabled={busy} onClick={() => setDecision(null)}>取消</button>
                        </div>
                      </div>
                    ) : null}
                  </li>
                ))}
              </ul>
              {page > 0 || facts.length >= 20 ? (
                <nav className="row memory-pagination" aria-label="背景资料分页">
                  <button type="button" className="btn btn-secondary btn-sm" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</button>
                  <button type="button" className="btn btn-secondary btn-sm" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</button>
                </nav>
              ) : null}
              <CapabilityGap>
                记忆事实只能由你手动确认后保存；研究计划里通过选择器复制使用，不会被自动改写。
              </CapabilityGap>
            </Panel>
          </div>
        </div>
      ) : null}
    </>
  );
}
