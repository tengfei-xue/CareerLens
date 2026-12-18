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
  invalidateMemory, saveMemory, fetchMemoryReuse, saveMemoryReuse, memoryStatement, MemoryApiError,
  memoryDraftSaveHint,
  type MemoryContent, type MemoryFact, type MemoryReuse, type MemorySuggestion, type MemorySuggestions,
} from "../../lib/memory-api";
import { readableError } from "../../lib/readable-error";

const SUGGESTION_SOURCE: Record<MemorySuggestion["source"], string> = {
  profile_target: "个人背景 · 求职方向",
  profile_work: "个人背景 · 工作经历",
  profile_project: "个人背景 · 项目经历",
  profile_learning: "个人背景 · 教育经历",
  task_answer: "任务经历 · 已提交的回答",
};
const FACT_GROUPS: { kind: MemoryFact["provenance_kind"]; label: string; note?: string }[] = [
  { kind: "profile_work", label: "工作经历" },
  { kind: "profile_project", label: "项目经历" },
  { kind: "profile_learning", label: "教育经历" },
  { kind: "task_answer", label: "任务回答" },
  { kind: "user_entered", label: "手动添加" },
];

/* 「求职方向」不是一条经历，是系统从个人背景里的求职意向整理过来的一句偏好。
   它和经历并排放在同一组里，读的人会把它当成第四类经历。单独放最后，并在组名下说明来源。 */
const TARGET_GROUP: { kind: MemoryFact["provenance_kind"]; label: string; note: string } = {
  kind: "profile_target",
  label: "求职方向",
  note: "来自个人背景里的求职意向，不是经历。准备时用它对齐方向。",
};

function isDisabled(error: unknown): boolean {
  return error instanceof MemoryApiError && (error.status === 404 || error.status === 501);
}

function message(error: unknown) {
  // 平台自己抛出的错误是英文（signal timed out / Failed to fetch），
  // 直接显示等于让用户去读浏览器内部信息；这里翻成能照做的一句话。
  return readableError(error, "经历与建议暂不可用，请稍后刷新。");
}

function shortDate(value: string) {
  return new Date(value).toLocaleDateString("zh-CN");
}

function displayStatement(item: MemoryFact) {
  if (item.provenance_kind === "user_entered" || item.provenance_kind === "task_answer") {
    return item.statement;
  }
  return memoryStatement(item).replace(/^(工作经历|项目经历|学习经历|教育经历|求职方向)[：:]\s*/, "");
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
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  /* 「删除」是菜单里的项：点完菜单就收起，焦点随之丢到页面上。
     确认区在行内展开后，把焦点交给「取消」——和对话框的规则一致，危险按钮不自动获得焦点。 */
  useEffect(() => { if (decision) cancelRef.current?.focus(); }, [decision]);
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
      setReuseError("暂时无法读取自动复用设置。");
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
        setNotice(enabled ? "已开启：新准备会自动带上已保存的经历。" : "已关闭：新准备需要手动选择经历。");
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
    if (!confirmed || saveHint) return;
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
      setNotice("已保存。需要时可在面试准备中选用这条经历。");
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
          setNotice("已加入已保存的经历。");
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
        setNotice("已删除这条经历。已有任务中的资料和报告仍保留。");
      } else {
        const changed = await invalidateMemory(fact);
        setFacts((rows) => rows.map((row) => (row.id === changed.id ? changed : row)));
        setNotice("已停用。编辑并重新确认后才可再次选用。");
      }
      if (editing?.id === fact.id) reset();
      setDecision(null);
    });
  }

  const saveHint = memoryDraftSaveHint(editing, { statement, excerpt: excerpt || null, evidence_status: evidence });

  const editor = (
    <div id="memory-fact-editor" className="min-w-0 scroll-mt-[calc(var(--topbar-height)+var(--space-4))]">
      <div>
        <form className="pt-4" onSubmit={save}>
          <fieldset className="m-0 flex min-w-0 flex-col gap-4 border-0 p-0" disabled={busy}>
            <legend className="sr-only">经历编辑</legend>
            <TextAreaField
              id="memory-statement"
              label="经历内容"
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
                label="这条经历的依据"
                value={evidence}
                onChange={(event) => { setEvidence(event.target.value as MemoryContent["evidence_status"]); setConfirmed(false); }}
              >
                <option value="self_reported">个人自述</option>
                <option value="insufficient">证据不足</option>
              </SelectField>
            </div>
            <details className="disclosure mt-4 open:[&>summary]:mb-3" open={Boolean(excerpt)}>
              <summary>附原文片段（可选）</summary>
              <TextAreaField
                id="memory-excerpt"
                label="原文片段"
                hint="片段须包含上面写的完整内容。"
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
              {saveHint ? <span className="text-12 text-ink-secondary" role="status">{saveHint}</span> : null}
              <Button type="submit" disabled={!confirmed || Boolean(saveHint)}>
                {editing ? "保存修改" : "确认保存"}
              </Button>
              {editing ? <Button variant="quiet" type="button" onClick={() => { reset(); setEditorOpen(false); }}>放弃修改</Button> : null}
            </div>
          </fieldset>
        </form>
      </div>
    </div>
  );

  const hasSuggestions = Boolean(suggestions?.suggestions.length);
  const suggestionsPanel = suggestions && !suggestions.suggestions.length && !suggestionError ? null : (
    <Surface labelledBy="memory-suggestions-heading">
      {suggestions && !suggestions.suggestions.length && !suggestionError ? (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <h2 id="memory-suggestions-heading" className="sr-only">待审核建议</h2>
          <p className="m-0 text-13 leading-[1.6] text-ink-secondary">
            <span className="text-ink">暂无待审核建议。</span> 个人背景或任务回答更新后，新的要点会出现在这里。
          </p>
          <Button variant="secondary" size="sm" type="button" disabled={busy}
            aria-expanded={includeTaskAnswers} aria-controls="memory-suggestion-results" onClick={() => {
              setSuggestions(null);
              setSuggestionError(false);
              setIncludeTaskAnswers((value) => !value);
            }}>
            {includeTaskAnswers ? "收起任务经历建议" : "查看任务经历建议"}
          </Button>
        </div>
      ) : <div className="pt-1" id="memory-suggestion-results">
        <SurfaceHead id="memory-suggestions-heading" title="待审核建议"
          note="系统从你的个人背景和任务回答里整理出的要点。确认并保存后才会成为「已保存」的经历，准备时可以选用。"
          action={
          <Button variant="secondary" size="sm" type="button" disabled={busy}
            aria-expanded={includeTaskAnswers} aria-controls="memory-suggestion-results" onClick={() => {
              setSuggestions(null);
              setSuggestionError(false);
              setIncludeTaskAnswers((value) => !value);
            }}>
            {includeTaskAnswers ? "收起任务经历建议" : "查看任务经历建议"}
          </Button>
        } />
        {suggestionError ? (
          <ErrorNotice title="暂时无法读取建议" actions={
            <Button variant="secondary" size="sm" type="button" onClick={() => setSuggestionRefresh((value) => value + 1)}>重新读取</Button>
          }>已保存的经历仍可查看和编辑。</ErrorNotice>
        ) : !suggestions ? <LoadingRegion label="正在读取待审核建议…" />
          : <div className="m-0 flex min-w-0 flex-col p-0" role="list">
            {suggestions.suggestions.map((candidate) => (
              <ListRow
                key={candidate.id}
                title={candidate.statement}
                metaBelow
                meta={<span>{SUGGESTION_SOURCE[candidate.source]}</span>}
                detail={<div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-2">
                  {/* 每条建议两个按钮会变成一列按钮墙：确认是行内唯一决定，
                      跳过降为文字动作。 */}
                  <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={() => review(candidate, "accept")}>确认并保存</Button>
                  <Button variant="link" size="sm" type="button" disabled={busy} onClick={() => review(candidate, "dismiss")}>暂不采纳</Button>
                  {candidate.source === "task_answer" ? (
                    <Link className="text-12 font-(--weight-control) text-action-text underline-offset-3 hover:text-action-hover hover:underline" href={`/research/${candidate.task_id}`} prefetch={false}>查看这次准备</Link>
                  ) : null}
                </div>}
              />
            ))}
          </div>}
      </div>}
    </Surface>
  );

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
      <PageHeader
        title="我的经历"
        note="这里保存准备时反复使用的经历；完整履历仍在个人背景里维护。"
        actions={<Button type="button" onClick={() => { reset(); setEditorOpen(true); }}>添加一条经历</Button>}
      />

      {error && !disabled ? <Callout tone="warning" title="操作没有完成">{error} 输入已保留；重试不会重复创建。若提示冲突，请刷新后再试。</Callout> : null}
      {notice ? <p className="m-0 rounded-control bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary" role="status">{notice}</p> : null}

      {disabled ? (
        <Panel>
          <EmptyState level={2} title="经历与建议暂不可用" actions={<Button asChild><Link href="/profile">去个人背景补充</Link></Button>}>
            当前服务没有提供经历与建议。你可以在个人背景里维护经历，报告仍会引用那里的内容。
          </EmptyState>
        </Panel>
      ) : null}

      {!disabled ? (
        <>
          <div className="flex min-w-0 flex-1 flex-col gap-8">
          {suggestionsPanel}
          <section className="flex min-w-0 flex-col gap-6">
          <Surface labelledBy="memory-facts-heading">
            <SurfaceHead id="memory-facts-heading" title="已保存" action={
              <Button variant="quiet" size="sm" type="button" disabled={busy} onClick={() => void perform(() => load(page))}>刷新</Button>
            } />
            <div className="pt-1">
              {!loaded && !loadFailed ? <LoadingRegion label="正在读取经历…" /> : null}
              {!loaded && loadFailed && !disabled ? (
                <ErrorNotice actions={
                  <Button variant="secondary" size="sm" type="button" disabled={busy}
                    onClick={() => void perform(() => load(page))}>重试</Button>
                }>暂时无法读取已保存的经历。</ErrorNotice>
              ) : null}
              {loaded && !facts.length && !busy ? (
                <div className="grid gap-3 py-3">
                  <p className="m-0 text-13 leading-[1.6] text-ink-secondary">
                    <span className="text-ink">还没有保存的经历。</span> 这里保存准备时反复用到的经历，一条写一件事；完整履历仍在「我的背景」里维护。
                  </p>
                  {hasSuggestions ? (
                    <p className="m-0 text-13 leading-[1.6] text-ink-secondary">上方待审核建议里的每一条，确认后都会出现在这里。</p>
                  ) : (
                    /* 没有待审核建议时，页面也不会有「待审核建议」这个区块：
                       这时不能把用户指向一个不存在的区域，而要给出真正能走的下一步。 */
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                      {/* 页头已经有同一个「添加一条经历」主按钮，做的是同一件事（打开同一个抽屉）。
                          同一页出现两个同名实心按钮，用户分不清两者区别。空状态里降为次级样式。 */}
                      <Button variant="secondary" type="button" onClick={() => { reset(); setEditorOpen(true); }}>添加一条经历</Button>
                      <Button variant="secondary" asChild><Link href="/profile">从个人背景整理</Link></Button>
                      <span className="text-13 leading-[1.6] text-ink-secondary">个人背景写好后，系统会把里面的要点整理成建议送到这里。</span>
                    </div>
                  )}
                </div>
              ) : null}
              <div className="m-0 flex min-w-0 flex-col gap-5 p-0" role="list">
                {[...FACT_GROUPS, TARGET_GROUP].map((group) => {
                  const rows = facts.filter((item) => item.provenance_kind === group.kind);
                  if (!rows.length) return null;
                  return <div key={group.kind} className="min-w-0">
                    {/* 分组名原来比它标注的条目标题还弱（13px 灰 vs 16px 深色），读起来像一条附注而不是分组。
                        提到 16px/600，靠字重和灰度与条目标题区分，不再靠更小的字号。 */}
                    <h3 className="m-0 pb-1 text-14 font-(--weight-section) text-ink-secondary">{group.label}</h3>
                    {group.note ? <p className="m-0 pb-1 text-12 leading-[1.6] text-ink-muted">{group.note}</p> : null}
                    {rows.map((item) => {
                  const state = factState(item);
                  return (
                    <ListRow
                      key={item.id}
                      className="items-start [&>div:last-child]:self-start"
                      title={displayStatement(item)}
                      meta={<>
                        <StatusLabel label={state}
                          tone={state === "有效" ? "green" : state === "已过期" ? "amber" : "gray"} />
                      </>}
                      detail={<>
                        {item.excerpt ? <blockquote className="m-0 border-l-2 border-line-strong pl-3 text-12 leading-[1.6] text-ink-secondary"><p className="m-0 [overflow-wrap:anywhere]">{item.excerpt}</p></blockquote> : null}
                        <p className="m-0 mt-1 text-12 leading-[1.6] text-ink-muted">
                          {item.last_used_at
                            ? <>最近用于一次面试准备 · {shortDate(item.last_used_at)}</>
                            : "尚未用于面试准备"}
                          {item.expires_at ? ` · 到期 ${shortDate(item.expires_at)}` : ""}
                        </p>
                        {decision?.fact.id === item.id ? (
                          <div className="mt-2 rounded-card border border-danger/35 bg-danger-tint p-3 text-12 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]" role="group" aria-label="确认资料变更">
                            <p className="m-0">{decision.action === "delete"
                              ? "这将永久删除这条经历的内容与原文片段。已有任务中的资料、报告和备份仍保留。"
                              : "停用后，新任务不能再选用这条经历。已确认的任务仍保留原资料。"}</p>
                            <div className="mt-2 flex flex-wrap items-center gap-2">
                              <Button type="button" variant={decision.action === "delete" ? "destructive" : "default"} size="sm" disabled={busy} onClick={() => void decide()}>
                                {decision.action === "delete" ? "确认删除" : "确认停用"}
                              </Button>
                              <Button ref={cancelRef} variant="quiet" size="sm" type="button" disabled={busy}
                                onClick={(event) => {
                                  setDecision(null);
                                  /* 确认区随即卸载，焦点要有处可去：还给同一行的「管理」开关。 */
                                  const row = event.currentTarget.closest("[role=group]")?.parentElement?.parentElement?.parentElement;
                                  (row?.querySelector("summary") as HTMLElement | null)?.focus();
                                }}>取消</Button>
                            </div>
                          </div>
                        ) : null}
                      </>}
                      /* 菜单原来向下展开，正文有三四行时正好盖住前半句，用户看着像内容被吃掉。
                         改成向上展开：正文在下方，上方是分组标题，不会被遮住。 */
                      actions={<details className="group relative">
                        <summary className="flex min-h-8 cursor-pointer list-none items-center rounded-control bg-surface-muted px-3 text-12 font-(--weight-control) text-ink hover:bg-surface-row [&::-webkit-details-marker]:hidden">管理</summary>
                        <div className="absolute right-0 bottom-full z-10 mb-1 flex min-w-32 flex-col rounded-control border border-line bg-paper p-1 shadow-(--shadow-float)">
                          <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); edit(item); }}>编辑内容</button>
                          <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50" disabled={busy || item.status === "invalidated"} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); setDecision({ fact: item, action: "invalidate" }); }}>停用这条经历</button>
                          <button type="button" className="cursor-pointer rounded-control px-3 py-2 text-left text-12 text-danger hover:bg-danger-tint disabled:opacity-50" disabled={busy} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); setDecision({ fact: item, action: "delete" }); }}>删除</button>
                        </div>
                      </details>}
                    />
                  );
                    })}
                  </div>;
                })}
              </div>
              {page > 0 || facts.length >= 20 ? (
                <nav className="mt-4 flex flex-wrap items-center gap-2" aria-label="经历分页">
                  <Button variant="secondary" size="sm" type="button" disabled={busy || page === 0} onClick={() => void perform(() => load(page - 1))}>上一页</Button>
                  <Button variant="secondary" size="sm" type="button" disabled={busy || facts.length < 20} onClick={() => void perform(() => load(page + 1))}>下一页</Button>
                </nav>
              ) : null}
            </div>
          </Surface>
          <Surface labelledBy="memory-reuse-heading">
            <SurfaceHead id="memory-reuse-heading" title="准备时自动带入" />
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <Switch label="自动带上已保存的经历" checked={reuse?.enabled ?? false}
                disabled={busy || !reuse} onChange={changeReuse} />
              <span className="min-w-0 text-13 leading-[1.6] text-ink-secondary">
                {reuse?.enabled
                  ? "已开启：新建面试准备时会自动带上已保存的经历。"
                  : "已关闭：新建面试准备时需要手动选择要带上的经历。"}
              </span>
            </div>
          </Surface>
          {reuseError ? <ErrorNotice actions={
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => void perform(loadReuse)} type="button">重新读取设置</Button>
          }>{reuseError}</ErrorNotice> : null}
          </section>
          </div>
        </>
      ) : null}
      <SideDrawer open={editorOpen} title={editing ? "编辑这条经历" : "添加一条经历"} caption="保存的内容按你的自述记录，系统不会替你核验" onClose={() => setEditorOpen(false)} labelledBy="memory-editor-heading">
        {editor}
      </SideDrawer>
    </div>
  );
}
