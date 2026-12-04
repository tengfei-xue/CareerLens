"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import PageHeader, { Panel, Surface, SurfaceHead } from "../../components/ui/page-header";
import { CapabilityGap } from "../../components/ui/status";
import StatusLabel from "../../components/ui/status";
import { CheckboxRow, SelectField, Switch, TextAreaField } from "../../components/ui/form";
import { Callout, EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { Button } from "../../components/ui/shadcn";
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
    <div id="memory-fact-editor" className="min-w-0 scroll-mt-[calc(var(--topbar-height)+var(--space-4))]">
      <Surface labelledBy="memory-editor-heading">
        <SurfaceHead id="memory-editor-heading" title={editing ? "纠正这条事实" : "添加一条背景事实"} note="保存只代表你的自述，不代表经过核验" />
        <form className="pt-4" onSubmit={save}>
          <fieldset className="m-0 flex min-w-0 flex-col gap-4 border-0 p-0" disabled={busy}>
            <legend className="visually-hidden">背景事实编辑</legend>
            <TextAreaField
              id="memory-statement"
              label="事实陈述"
              hint="一条一件事，最多 500 字。"
              maxLength={500}
              required
              rows={3}
              value={statement}
              placeholder="例如：用 FastAPI 做过两年后端服务"
              onChange={(event) => { setStatement(event.target.value); setConfirmed(false); }}
            />
            <div className="grid min-w-0 grid-cols-1 gap-4 [&>*]:min-w-0">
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
            <details className="mt-4" open={Boolean(excerpt)}>
              <summary className="inline-flex min-h-7 w-fit cursor-pointer items-center text-12 text-ink-muted hover:text-ink open:mb-3 max-md:min-h-(--touch-min)">附原文片段（可选）</summary>
              <TextAreaField
                id="memory-excerpt"
                label="原文片段"
                hint="片段必须包含完整的事实陈述。"
                maxLength={1000}
                rows={3}
                value={excerpt}
                onChange={(event) => { setExcerpt(event.target.value); setConfirmed(false); }}
              />
            </details>
            <CheckboxRow checked={confirmed} onChange={setConfirmed}>
              我已核对这段资料，并明确确认保存。保存只代表你的自述，不代表经过核验。
            </CheckboxRow>
            <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line-quiet pt-4">
              <Button type="submit" disabled={!confirmed}>
                {editing ? "确认纠正并保存" : "确认保存事实"}
              </Button>
              {editing ? <Button variant="quiet" type="button" onClick={reset}>取消纠正</Button> : null}
            </div>
          </fieldset>
        </form>
      </Surface>
    </div>
  );

  const isEmpty = loaded && !facts.length;

  const suggestionsPanel = (
    <Surface labelledBy="memory-suggestions-heading">
      <SurfaceHead id="memory-suggestions-heading" title="待审核建议" note="确认后才会加入长期记忆。" action={
        <Button variant="secondary" size="sm" type="button" disabled={busy}
          aria-expanded={includeTaskAnswers} aria-controls="memory-suggestion-results" onClick={() => {
            setSuggestions(null);
            setSuggestionError(false);
            setIncludeTaskAnswers((value) => !value);
          }}>
          {includeTaskAnswers ? "收起任务经历建议" : "查看任务经历建议"}
        </Button>
      } />
      <div className="pt-1" id="memory-suggestion-results">
        {suggestionError ? (
          <ErrorNotice title="暂时无法读取建议" actions={
            <Button variant="secondary" size="sm" type="button" onClick={() => setSuggestionRefresh((value) => value + 1)}>重新读取</Button>
          }>已确认的记忆仍可查看和编辑。</ErrorNotice>
        ) : !suggestions ? <LoadingRegion label="正在读取记忆建议…" />
          : !suggestions.suggestions.length ? <EmptyState title="没有待审核的建议">来源内容更新后，新的建议会显示在这里。</EmptyState>
          : <ul className="m-0 flex min-w-0 list-none flex-col p-0">
            {suggestions.suggestions.map((candidate) => (
              <li key={candidate.id} className="grid min-w-0 gap-1.5 border-b border-line-quiet py-3 last:border-b-0 md:grid-cols-[minmax(0,1fr)_auto] md:items-center md:gap-x-6">
                <p className="m-0 text-14 leading-[1.6] text-ink [overflow-wrap:anywhere]">{candidate.statement}</p>
                <div className="flex flex-wrap items-center gap-2 [overflow-wrap:anywhere] md:col-start-1">
                  <span className="text-12 text-ink-muted">{SUGGESTION_SOURCE[candidate.source]}</span>
                  <StatusLabel label="待审核" tone="amber" />
                  {candidate.source === "task_answer" && <Link href={`/research/${candidate.task_id}`} prefetch={false}>查看原任务</Link>}
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2 md:col-start-2 md:row-span-2 md:row-start-1">
                  <Button variant="link" type="button" disabled={busy} onClick={() => review(candidate, "accept")}>确认并保存</Button>
                  <Button variant="quiet" size="sm" type="button" disabled={busy} onClick={() => review(candidate, "dismiss")}>暂不采纳</Button>
                </div>
              </li>
            ))}
          </ul>}
      </div>
    </Surface>
  );

  return (
    <>
      <PageHeader
        title="长期记忆"
        subtitle="保存已确认的经历，需要时可在后续任务中选用。"
        stats={[
          { label: "待审核建议", value: suggestions?.suggestions.length ?? "—", hint: "条" },
          { label: "已确认记忆", value: loaded ? facts.length : "—", hint: "条" },
          { label: "复用开关", value: reuse ? (reuse.enabled ? "开" : "关") : "—" },
        ]}
        actions={isEmpty ? undefined : <Button variant="secondary" asChild><a href="#memory-fact-editor">跳到新增事实</a></Button>}
      />

      {error && !disabled ? <Callout tone="warning" title="操作没有完成">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</Callout> : null}
      {notice ? <p className="m-0 my-4 rounded-control border-l-3 border-l-line-strong bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary" role="status">{notice}</p> : null}

      {disabled ? (
        <Panel title="用户已确认的记忆">
          <EmptyState title="当前没有已确认的记忆" actions={<Button asChild><Link href="/profile">改用本机背景草稿</Link></Button>}>
            长期记忆当前不可用。你仍可在个人背景中维护经历。
          </EmptyState>
        </Panel>
      ) : null}

      {!disabled ? (
        <div className="mt-6 grid min-w-0 items-start gap-6 [&>*]:min-w-0 xl:grid-cols-[minmax(0,1fr)_minmax(0,380px)]">
          <div className="grid min-w-0 content-start gap-6">
          {suggestionsPanel}
          <Surface labelledBy="memory-facts-heading">
            <SurfaceHead id="memory-facts-heading" title="已确认的记忆"
              note={facts.length ? `第 ${page + 1} 页 · ${facts.length} 条` : "保存后用于后续任务"}
              action={<Button variant="quiet" size="sm" type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新</Button>} />
            <div className="pt-1">
              {busy && !loaded ? <LoadingRegion label="正在读取记忆事实…" /> : null}
              {!loaded && !busy ? <ErrorNotice>暂时无法读取已保存的记忆，请刷新资料后重试。</ErrorNotice> : null}
              {loaded && !facts.length && !busy ? <EmptyState title="还没有保存的背景事实">保存一条你确认过的经历后，它会显示在这里。</EmptyState> : null}
              <ul className="m-0 flex min-w-0 list-none flex-col gap-2 p-0">
                {facts.map((item) => (
                  <li key={item.id} className="min-w-0 border-b border-line-quiet py-4 data-[state=已失效]:text-ink-secondary data-[state=已过期]:text-ink-secondary" data-state={factState(item)}>
                    <p className="m-0 text-14 leading-[1.6] text-ink [overflow-wrap:anywhere]">{item.statement}</p>
                    {item.excerpt ? <blockquote className="mt-2 mb-0 border-l-2 border-line-strong pl-3 text-12 leading-[1.6] text-ink-secondary"><p className="m-0">{item.excerpt}</p></blockquote> : null}
                    <p className="mt-2 mb-0 flex flex-wrap items-center gap-2 [overflow-wrap:anywhere]">
                      <StatusLabel
                        label={factState(item)}
                        tone={factState(item) === "有效" ? "green" : factState(item) === "已过期" ? "amber" : "gray"}
                      />
                      <span className="text-12 text-ink-muted">{item.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
                      <span className="text-12 text-ink-muted" title={item.provenance_kind}>来源：{FACT_PROVENANCE[item.provenance_kind]}</span>
                      <span className="text-12 text-ink-muted">版本 {item.revision}</span>
                      <span className="text-12 text-ink-muted" title={`确认于 ${date(item.confirmed_at)}`}>更新于 {date(item.updated_at)}</span>
                      {item.expires_at ? <span className="text-12 text-ink-muted">到期 {date(item.expires_at)}</span> : null}
                    </p>
                    {item.last_used_at && item.last_used_task_id ? (
                      <p className="mt-2 mb-0 flex flex-wrap items-baseline gap-2 text-12 text-ink-secondary [overflow-wrap:anywhere]">
                        最近用于准备任务 <Link href={`/research/${item.last_used_task_id}`} prefetch={false}>查看任务</Link>
                        <time dateTime={item.last_used_at}>{date(item.last_used_at)}</time>
                      </p>
                    ) : <p className="mt-2 mb-0 text-12 text-ink-muted">尚无实际使用记录</p>}
                    <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2">
                      <Button variant="link" type="button" className="min-h-(--touch-min) max-md:flex-[1_1_auto] max-md:justify-center" disabled={busy} onClick={() => edit(item)}>纠正事实</Button>
                      <Button variant="link" type="button" className="min-h-(--touch-min) max-md:flex-[1_1_auto] max-md:justify-center" disabled={busy || item.status === "invalidated"} onClick={() => setDecision({ fact: item, action: "invalidate" })}>使其失效</Button>
                      <Button variant="link" type="button" className="min-h-(--touch-min) text-danger hover:text-danger max-md:flex-[1_1_auto] max-md:justify-center" disabled={busy} onClick={() => setDecision({ fact: item, action: "delete" })}>删除正文</Button>
                    </div>
                    {decision?.fact.id === item.id ? (
                      <div className="mt-3 bg-danger-tint p-3 text-12 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]" role="group" aria-label="确认资料变更">
                        <p className="m-0">{decision.action === "delete"
                          ? "这将永久删除当前记忆的正文与原文片段。已有任务中的资料、报告和备份仍保留。"
                          : "失效后无法在新任务中选择这条记忆。已确认的任务仍保留原资料。"}</p>
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                          <Button type="button" variant={decision.action === "delete" ? "destructive" : "default"} size="sm" disabled={busy} onClick={() => void decide()}>
                            {decision.action === "delete" ? "确认删除正文" : "确认失效"}
                          </Button>
                          <Button variant="quiet" size="sm" type="button" disabled={busy} onClick={() => setDecision(null)}>取消</Button>
                        </div>
                      </div>
                    ) : null}
                  </li>
                ))}
              </ul>
              {page > 0 || facts.length >= 20 ? (
                <nav className="mt-4 flex flex-wrap items-center gap-2" aria-label="背景资料分页">
                  <Button variant="secondary" size="sm" type="button" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</Button>
                  <Button variant="secondary" size="sm" type="button" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</Button>
                </nav>
              ) : null}
              <div className="mt-5 flex items-center justify-between gap-3 border-t border-line pt-4 [overflow-wrap:anywhere] max-md:items-start">
                <span className="text-13 text-ink-secondary">复用已确认的记忆</span>
                <Switch label="复用已确认的记忆" checked={reuse?.enabled ?? false}
                  disabled={busy || !reuse} onChange={changeReuse} />
              </div>
              <details className="mt-2 border-t border-line-quiet pt-2 text-12 text-ink-muted">
                <summary className="w-fit cursor-pointer py-1 hover:text-ink">记忆如何被使用</summary>
                <ul className="m-0 mt-1 grid list-none gap-0 p-0">
                  {[
                    "每条记忆都由你手动确认后才保存，来源和确认时间都会保留。",
                    "后续准备任务按需选用；选用记录写回这里，可随时核对。",
                    "关闭复用只影响新任务，已确认的任务和报告不受影响。",
                  ].map((line) => (
                    <li className="border-b border-line-quiet py-2 leading-[1.65] text-ink-secondary last:border-b-0" key={line}>{line}</li>
                  ))}
                </ul>
                <CapabilityGap>
                  关闭复用会阻止新的选用操作。已确认的任务不受影响。
                </CapabilityGap>
              </details>
              {reuseError ? <ErrorNotice actions={
                <Button variant="secondary" size="sm" disabled={busy} onClick={() => void perform(loadReuse)} type="button">重新读取设置</Button>
              }>{reuseError}</ErrorNotice> : null}
            </div>
          </Surface>
          </div>
          <aside className="min-w-0" aria-label="添加背景事实">
            {editor}
          </aside>
        </div>
      ) : null}
    </>
  );
}
