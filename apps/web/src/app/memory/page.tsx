"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import "./memory.css";
import { CapabilityGap } from "../../components/ui/status";
import StatusLabel from "../../components/ui/status";
import { CheckboxRow, SelectField, Switch, TextAreaField } from "../../components/ui/form";
import { Callout, EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import {
  acceptMemorySuggestion, correctMemory, deleteMemory, dismissMemorySuggestion, fetchMemory, fetchMemorySuggestions,
  invalidateMemory, saveMemory, fetchMemoryReuse, saveMemoryReuse, MemoryApiError,
  type MemoryContent, type MemoryFact, type MemoryReuse, type MemorySuggestion, type MemorySuggestions,
} from "../../lib/memory-api";

const SUGGESTION_SOURCE: Record<MemorySuggestion["source"], string> = {
  profile_target: "个人背景 · 求职方向",
  profile_work: "个人背景 · 工作经历",
  profile_project: "个人背景 · 项目经历",
  profile_learning: "个人背景 · 教育经历",
  task_answer: "任务经历 · 已提交的回答",
};
const FACT_PROVENANCE: Record<MemoryFact["provenance_kind"], string> = {
  user_entered: "手动录入",
  profile_target: "个人背景 · 求职方向",
  profile_work: "个人背景 · 工作经历",
  profile_project: "个人背景 · 项目经历",
  profile_learning: "个人背景 · 教育经历",
  task_answer: "任务经历 · 已提交的回答",
};

function isDisabled(error: unknown): boolean {
  return error instanceof MemoryApiError && (error.status === 404 || error.status === 501);
}

function message(error: unknown) {
  if (error instanceof TypeError || (error instanceof DOMException && error.name === "AbortError")) {
    return "背景资料服务暂不可用。你仍可以在个人背景中补充经历。";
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
  const [suggestions, setSuggestions] = useState<MemorySuggestions | null>(null);
  const [suggestionError, setSuggestionError] = useState(false);
  const [suggestionRefresh, setSuggestionRefresh] = useState(0);
  const [includeTaskAnswers, setIncludeTaskAnswers] = useState(false);
  const [reuse, setReuse] = useState<MemoryReuse | null>(null);
  const [reuseError, setReuseError] = useState<string | null>(null);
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

  async function loadReuse() {
    try {
      setReuse(await fetchMemoryReuse());
      setReuseError(null);
    } catch {
      setReuse(null);
      setReuseError("暂时无法读取记忆复用设置。");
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

  useEffect(() => { void perform(() => Promise.all([load(0), loadReuse()]).then(() => {})); }, []);

  function changeReuse(enabled: boolean) {
    if (!reuse) return;
    void perform(async () => {
      try {
        setReuse(await saveMemoryReuse(enabled, reuse.revision));
        setReuseError(null);
        setNotice(enabled ? "已开启记忆复用。" : "已关闭记忆复用。");
      } catch {
        await loadReuse();
        setReuseError("未能确认设置已保存，请核对当前状态后重试。");
      }
    });
  }

  useEffect(() => {
    if (!loaded || disabled) return;
    let active = true;
    setSuggestions(null);
    setSuggestionError(false);
    void fetchMemorySuggestions(includeTaskAnswers).then((result) => {
      if (active) setSuggestions(result);
    }).catch(() => {
      if (active) setSuggestionError(true);
    });
    return () => { active = false; };
  }, [loaded, disabled, suggestionRefresh, includeTaskAnswers]);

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
      setSuggestionRefresh((value) => value + 1);
      reset();
      setNotice("已保存。需要复用时，请在任务中选择这条记忆。");
    });
  }

  function review(candidate: MemorySuggestion, action: "accept" | "dismiss") {
    if (!suggestions) return;
    void perform(async () => {
      try {
        if (action === "accept") {
          const saved = await acceptMemorySuggestion(candidate, suggestions.profile_revision);
          if (page === 0) {
            setFacts((rows) => [saved, ...rows.filter((row) => row.id !== saved.id)].slice(0, 20));
          }
          setNotice("已加入用户确认的记忆。");
        } else {
          await dismissMemorySuggestion(candidate, suggestions.profile_revision);
          setNotice("已跳过这条建议。");
        }
        setSuggestions((current) => current && {
          ...current, suggestions: current.suggestions.filter((row) => row.id !== candidate.id),
        });
      } catch (reason) {
        if (reason instanceof MemoryApiError && reason.status === 409) {
          setSuggestionRefresh((value) => value + 1);
          throw new Error("建议已变化或已被处理。请核对刷新后的建议。");
        }
        throw reason;
      }
    });
  }

  async function decide() {
    if (!decision) return;
    const { fact, action } = decision;
    await perform(async () => {
      if (action === "delete") {
        await deleteMemory(fact);
        setFacts((rows) => rows.filter((row) => row.id !== fact.id));
        setNotice("已删除这条记忆的正文。已有任务中的资料和报告仍保留。");
      } else {
        const changed = await invalidateMemory(fact);
        setFacts((rows) => rows.map((row) => (row.id === changed.id ? changed : row)));
        setNotice("已失效。纠正并重新确认后才可再次选用。");
      }
      if (editing?.id === fact.id) reset();
      setDecision(null);
    });
  }

  const editor = (
    <div id="memory-fact-editor" className="memory-fact-editor">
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
    </div>
  );

  return (
    <>
      <PageHeader
        title="长期记忆"
        subtitle="保存已确认的经历，需要时可在后续任务中选用。"
        actions={<a className="btn btn-primary" href="#memory-fact-editor">确认保存事实</a>}
      />

      {error && !disabled ? <Callout tone="warning" title="操作没有完成">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</Callout> : null}
      {notice ? <p className="notice" role="status">{notice}</p> : null}

      {disabled ? (
        <Panel title="用户已确认的记忆">
          <EmptyState title="当前没有已确认的记忆" actions={<Link className="btn btn-primary" href="/profile">改用本机背景草稿</Link>}>
            长期记忆当前不可用。你仍可在个人背景中维护经历。
          </EmptyState>
        </Panel>
      ) : null}

      {!disabled ? (
        <div className="layout-duo memory-layout">
          <div className="memory-secondary">{editor}</div>
          <div className="memory-primary">
            <Panel
              title="用户已确认的记忆"
              caption={facts.length ? `第 ${page + 1} 页 · ${facts.length} 条` : "服务端记忆事实"}
              headAction={<button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新资料</button>}
            >
              {busy && !loaded ? <LoadingRegion label="正在读取记忆事实…" /> : null}
              {!loaded && !busy ? <ErrorNotice>暂时无法读取已保存的记忆，请刷新资料后重试。</ErrorNotice> : null}
              {loaded && !facts.length && !busy ? <EmptyState title="还没有保存的背景事实">保存一条你确认过的经历后，它会显示在这里。</EmptyState> : null}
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
                      <span className="tiny muted" title={item.provenance_kind}>来源：{FACT_PROVENANCE[item.provenance_kind]}</span>
                      <span className="tiny muted">版本 {item.revision}</span>
                      <span className="tiny muted" title={`确认于 ${date(item.confirmed_at)}`}>更新于 {date(item.updated_at)}</span>
                      {item.expires_at ? <span className="tiny muted">到期 {date(item.expires_at)}</span> : null}
                    </p>
                    {item.last_used_at && item.last_used_task_id ? (
                      <p className="memory-fact-last-used">
                        最近用于准备任务 <Link href={`/research/${item.last_used_task_id}`} prefetch={false}>查看任务</Link>
                        <time dateTime={item.last_used_at}>{date(item.last_used_at)}</time>
                      </p>
                    ) : <p className="memory-fact-last-used muted">尚无实际使用记录</p>}
                    <div className="memory-fact-actions">
                      <button type="button" className="link-action" disabled={busy} onClick={() => edit(item)}>纠正事实</button>
                      <button type="button" className="link-action" disabled={busy || item.status === "invalidated"} onClick={() => setDecision({ fact: item, action: "invalidate" })}>使其失效</button>
                      <button type="button" className="link-action is-danger" disabled={busy} onClick={() => setDecision({ fact: item, action: "delete" })}>删除正文</button>
                    </div>
                    {decision?.fact.id === item.id ? (
                      <div className="memory-decision" role="group" aria-label="确认资料变更">
                        <p>{decision.action === "delete"
                          ? "这将永久删除当前记忆的正文与原文片段。已有任务中的资料、报告和备份仍保留。"
                          : "失效后无法在新任务中选择这条记忆。已确认的任务仍保留原资料。"}</p>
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
                关闭复用会阻止新的选用操作。已确认的任务不受影响。
              </CapabilityGap>
              <div className="memory-reuse-control">
                <span>复用已确认的记忆</span>
                <Switch label="复用已确认的记忆" checked={reuse?.enabled ?? false}
                  disabled={busy || !reuse} onChange={changeReuse} />
              </div>
              {reuseError ? <ErrorNotice actions={
                <button className="btn btn-secondary btn-sm" disabled={busy} onClick={() => void perform(loadReuse)} type="button">重新读取设置</button>
              }>{reuseError}</ErrorNotice> : null}
            </Panel>
          </div>
        </div>
      ) : null}
      {!disabled && loaded ? (
        <Panel title="待审核建议" caption="确认后才会加入长期记忆。" headAction={
          <button className="btn btn-secondary btn-sm" type="button" disabled={busy}
            aria-expanded={includeTaskAnswers} aria-controls="memory-suggestion-results" onClick={() => {
              setSuggestions(null);
              setSuggestionError(false);
              setIncludeTaskAnswers((value) => !value);
            }}>
            {includeTaskAnswers ? "收起任务经历建议" : "查看任务经历建议"}
          </button>
        }>
          <div id="memory-suggestion-results">
          {suggestionError ? (
            <ErrorNotice title="暂时无法读取建议" actions={
              <button className="btn btn-secondary btn-sm" type="button" onClick={() => setSuggestionRefresh((value) => value + 1)}>重新读取</button>
            }>已确认的记忆仍可查看和编辑。</ErrorNotice>
          ) : !suggestions ? <LoadingRegion label="正在读取记忆建议…" />
            : !suggestions.suggestions.length ? <EmptyState title="没有待审核的建议">来源内容更新后，新的建议会显示在这里。</EmptyState>
            : <ul className="memory-list">
              {suggestions.suggestions.map((candidate) => (
                <li key={candidate.id} className="memory-fact">
                  <p className="memory-fact-statement">{candidate.statement}</p>
                  <div className="memory-fact-meta">
                    <span className="tiny muted">{SUGGESTION_SOURCE[candidate.source]}</span>
                    <StatusLabel label="待审核" tone="amber" />
                    {candidate.source === "task_answer" && <Link href={`/research/${candidate.task_id}`} prefetch={false}>查看原任务</Link>}
                  </div>
                  <div className="memory-fact-actions">
                    <button className="btn btn-primary btn-sm" type="button" disabled={busy} onClick={() => review(candidate, "accept")}>确认并保存</button>
                    <button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => review(candidate, "dismiss")}>暂不采纳</button>
                  </div>
                </li>
              ))}
            </ul>}
          </div>
        </Panel>
      ) : null}
    </>
  );
}
