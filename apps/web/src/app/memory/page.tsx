"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import PageHeader, { Panel, Surface, SurfaceHead } from "../../components/ui/page-header";
import SideDrawer from "../../components/ui/overlays";
import { CapabilityGap } from "../../components/ui/status";
import StatusLabel from "../../components/ui/status";
import { CheckboxRow, SelectField, Switch, TextAreaField } from "../../components/ui/form";
import { Callout, EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { Button } from "../../components/ui/shadcn";
import { ListRow, RowActions } from "../../components/ui/list-row";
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
  const [loadFailed, setLoadFailed] = useState(false);
  const [suggestions, setSuggestions] = useState<MemorySuggestions | null>(null);
  const [suggestionError, setSuggestionError] = useState(false);
  const [suggestionRefresh, setSuggestionRefresh] = useState(0);
  const [includeTaskAnswers, setIncludeTaskAnswers] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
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
      setLoadFailed(false);
      setDisabled(false);
    } catch (reason) {
      setLoadFailed(true);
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
    setEditorOpen(true);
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
      setEditorOpen(false);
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
      <div>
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
            <CheckboxRow checked={confirmed} onChange={setConfirmed} label="我已核对这段资料，并明确确认保存">
              我已核对这段资料，并明确确认保存。保存只代表你的自述，不代表经过核验。
            </CheckboxRow>
            <div className="mt-4 flex flex-wrap content-start items-center gap-2 border-t border-line-quiet pt-4">
              <Button type="submit" disabled={!confirmed}>
                {editing ? "确认纠正并保存" : "确认保存事实"}
              </Button>
              {editing ? <Button variant="quiet" type="button" onClick={reset}>取消纠正</Button> : null}
            </div>
          </fieldset>
        </form>
      </div>
    </div>
  );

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
          : <div className="m-0 flex min-w-0 flex-col p-0" role="list">
            {suggestions.suggestions.map((candidate) => (
              <ListRow
                key={candidate.id}
                title={candidate.statement}
                meta={<span>{SUGGESTION_SOURCE[candidate.source]}</span>}
                detail={candidate.source === "task_answer" ? (
                  <Link className="text-ink-secondary underline-offset-3 hover:text-action" href={`/research/${candidate.task_id}`} prefetch={false}>查看原任务</Link>
                ) : null}
                actions={<RowActions>
                  <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={() => review(candidate, "accept")}>确认并保存</Button>
                  <Button variant="quiet" size="sm" type="button" disabled={busy} onClick={() => review(candidate, "dismiss")}>暂不采纳</Button>
                </RowActions>}
              />
            ))}
          </div>}
      </div>
    </Surface>
  );

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
      <PageHeader
        title="长期记忆"
        subtitle="保存已确认的经历，需要时可在后续任务中选用。"
        stats={[{ label: "已确认记忆", value: loaded ? facts.length : "—", hint: "条" }]}
        actions={<Button type="button" onClick={() => { reset(); setEditorOpen(true); }}>添加背景事实</Button>}
      />
      <p className="-mt-3 mb-0 max-w-[96ch] text-12 leading-[1.65] text-ink-muted">
        记忆只在你手动确认后保存，并保留来源与确认时间。
      </p>

      {error && !disabled ? <Callout tone="warning" title="操作没有完成">{error} 输入已保留；重试同一请求不会主动创建新事实。若提示冲突，请刷新并重新选择要纠正的版本。</Callout> : null}
      {notice ? <p className="m-0 rounded-control border-l-3 border-l-line-strong bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary" role="status">{notice}</p> : null}

      {disabled ? (
        <Panel title="用户已确认的记忆">
          <EmptyState title="当前没有已确认的记忆" actions={<Button asChild><Link href="/profile">改用本机背景草稿</Link></Button>}>
            长期记忆当前不可用。你仍可在个人背景中维护经历。
          </EmptyState>
        </Panel>
      ) : null}

      {!disabled ? (
        <>
          <div className="grid min-w-0 flex-1 items-start gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,1fr)_380px]">
          <div className="flex min-w-0 flex-col gap-6">
          {suggestionsPanel}
          </div>
          <aside className="flex min-w-0 flex-col gap-6 lg:border-l lg:border-line lg:pl-8" aria-label="已确认的记忆">
          <Surface labelledBy="memory-facts-heading">
            <SurfaceHead id="memory-facts-heading" title="已确认的记忆"
              note={facts.length ? `第 ${page + 1} 页 · ${facts.length} 条` : "保存后用于后续任务"}
              action={<>
                <span className="flex items-center gap-2 text-12 text-ink-muted">
                  新任务复用
                  <Switch label="复用已确认的记忆" checked={reuse?.enabled ?? false}
                    disabled={busy || !reuse} onChange={changeReuse} />
                </span>
                <Button variant="quiet" size="sm" type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新</Button>
              </>} />
            <div className="pt-1">
              {!loaded && !loadFailed ? <LoadingRegion label="正在读取记忆事实…" /> : null}
              {!loaded && loadFailed && !disabled ? (
                <ErrorNotice actions={
                  <Button variant="secondary" size="sm" type="button" disabled={busy}
                    onClick={() => void perform(() => load(page))}>重试</Button>
                }>暂时无法读取已保存的记忆。</ErrorNotice>
              ) : null}
              {loaded && !facts.length && !busy ? (
                <div className="flex flex-wrap items-center justify-between gap-3 border-y border-line-quiet py-3">
                  <p className="m-0 text-13 leading-[1.6] text-ink-secondary">
                    <span className="text-ink">还没有保存的背景事实。</span> 从左侧审核建议，或手动添加一条。
                  </p>
                  <Button variant="secondary" size="sm" type="button" onClick={() => { reset(); setEditorOpen(true); }}>手动添加</Button>
                </div>
              ) : null}
              <div className="m-0 flex min-w-0 flex-col p-0" role="list">
                {facts.map((item) => {
                  const state = factState(item);
                  return (
                    <ListRow
                      key={item.id}
                      className="items-start [&>div:last-child]:self-start"
                      title={item.statement}
                      meta={<>
                        <StatusLabel label={state}
                          tone={state === "有效" ? "green" : state === "已过期" ? "amber" : "gray"} />
                        <span title={item.provenance_kind}>来源：{FACT_PROVENANCE[item.provenance_kind]}</span>
                        <span className="before:mr-2 before:text-line-strong before:content-['·']">{item.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
                      </>}
                      detail={<>
                        {item.excerpt ? <blockquote className="m-0 border-l-2 border-line-strong pl-3 text-12 leading-[1.6] text-ink-secondary"><p className="m-0 [overflow-wrap:anywhere]">{item.excerpt}</p></blockquote> : null}
                        <p className="m-0 mt-2 text-12 text-ink-muted">
                          更新于 {date(item.updated_at)}
                          {item.last_used_at && item.last_used_task_id ? <> · 最近用于 <Link className="text-ink-secondary underline-offset-3 hover:text-action" href={`/research/${item.last_used_task_id}`} prefetch={false}>准备任务</Link>（{date(item.last_used_at)}）</> : " · 尚无实际使用记录"}
                        </p>
                        <details className="mt-1.5">
                          <summary className="inline-flex min-h-7 w-fit cursor-pointer text-12 text-ink-muted hover:text-ink">核对信息</summary>
                          <p className="m-0 mt-1 text-12 leading-[1.6] text-ink-secondary">版本 {item.revision} · 确认于 {date(item.confirmed_at)}{item.expires_at ? ` · 到期 ${date(item.expires_at)}` : ""}</p>
                        </details>
                        {decision?.fact.id === item.id ? (
                          <div className="mt-2 bg-danger-tint p-3 text-12 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]" role="group" aria-label="确认资料变更">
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
                      </>}
                      actions={<details className="group relative">
                        <summary className="flex min-h-8 cursor-pointer list-none items-center rounded-control border border-line-strong px-3 text-12 font-(--weight-control) text-ink [&::-webkit-details-marker]:hidden">管理</summary>
                        <div className="absolute right-0 z-10 mt-1 flex min-w-32 flex-col border border-line bg-paper p-1 shadow-md">
                          <button type="button" className="cursor-pointer px-3 py-2 text-left text-12 text-ink hover:bg-surface-row disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); edit(item); }}>纠正事实</button>
                          <button type="button" className="cursor-pointer px-3 py-2 text-left text-12 text-ink hover:bg-surface-row disabled:opacity-50" disabled={busy || item.status === "invalidated"} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); setDecision({ fact: item, action: "invalidate" }); }}>使其失效</button>
                          <button type="button" className="cursor-pointer px-3 py-2 text-left text-12 text-danger hover:bg-surface-row disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); setDecision({ fact: item, action: "delete" }); }}>删除正文</button>
                        </div>
                      </details>}
                    />
                  );
                })}
              </div>
              {page > 0 || facts.length >= 20 ? (
                <nav className="mt-4 flex flex-wrap items-center gap-2" aria-label="背景资料分页">
                  <Button variant="secondary" size="sm" type="button" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</Button>
                  <Button variant="secondary" size="sm" type="button" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</Button>
                </nav>
              ) : null}
            </div>
          </Surface>
          {reuseError ? <ErrorNotice actions={
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => void perform(loadReuse)} type="button">重新读取设置</Button>
          }>{reuseError}</ErrorNotice> : null}
          </aside>
          </div>
        </>
      ) : null}
      <SideDrawer open={editorOpen} title={editing ? "纠正这条事实" : "添加一条背景事实"} caption="保存只代表你的自述，不代表经过核验" onClose={() => setEditorOpen(false)} labelledBy="memory-editor-heading">
        {editor}
      </SideDrawer>
    </div>
  );
}
