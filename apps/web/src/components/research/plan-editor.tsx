"use client";

import { usePendingPlanNav } from "../shell/pending-plan-nav";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import Link from "./task-history-link";
import MemoryPicker from "./memory-picker";
import { BudgetFields, QuestionsField, SourceField } from "./plan-inputs";
import Icon from "../ui/icon";
import { readProfileDrafts } from "../../lib/profile-draft";
import { takeStagedRole } from "../../lib/roles";
import PageHeader, { Panel } from "../ui/page-header";
import StatusLabel from "../ui/status";
import { Button } from "../ui/shadcn";
import { SelectField, TextAreaField, TextField } from "../ui/form";
import { ErrorNotice } from "../ui/states";
import { appendMemoryProfile } from "../../lib/memory-profile";
import {
  clearSessionProfilePlanId, readSessionProfilePlanId, saveSessionProfilePlanId, saveSessionTaskId,
} from "../../lib/task-session";
import {
  ApiError, createProfilePlan, decideProfilePlan, fetchProfilePlan, resolvePlanIdentity, reviseProfilePlan,
  type PlanContent, type PlanBudget, type ProfileFact, type ProfileInput, type ProfilePlan, type PlanRequestIdentity,
} from "../../lib/research-api";

const initialBudget: PlanBudget = { max_rounds: 1, max_results: 10, timeout_seconds: 1200 };
const LINK_ACTION = "border-0 bg-none px-0 py-1 min-h-0 text-action-text text-12 font-semibold cursor-pointer hover:text-action-hover hover:underline hover:underline-offset-3 disabled:opacity-52 max-md:min-h-(--touch-min) max-md:inline-flex max-md:items-center";
const FIELD_HINT = "m-0 text-ink-muted text-12 leading-[1.55]";
const FORM_GRID = "grid grid-cols-2 gap-4 [&>*]:min-w-0 max-md:grid-cols-1";
/* 折叠开关是可点控件，用强调色；旁边的说明文字才用灰色。 */
const DISCLOSURE_SUMMARY = "[&>summary]:w-fit [&>summary]:text-action-text [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:cursor-pointer [&>summary:hover]:text-action-hover open:[&>summary]:mb-3 max-md:[&>summary]:min-h-(--touch-min) max-md:[&>summary]:inline-flex max-md:[&>summary]:items-center";
const TAG = "inline-flex items-center gap-1 py-1 px-2 rounded-tag text-12 leading-snug whitespace-nowrap";
const SPINNER = "w-3 h-3 rounded-full border-2 border-current border-r-transparent animate-spin";
const LOADING_REGION = "flex items-start gap-3 py-5 text-ink-muted text-13 [&_p]:m-0 before:content-[''] before:w-3 before:h-3 before:flex-none before:mt-1 before:rounded-full before:border-2 before:border-current before:border-r-transparent before:animate-spin";
const META_GRID = "grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-1 items-baseline [&>div]:contents [&_dt]:text-ink-muted [&_dt]:text-12 [&_dt]:whitespace-nowrap [&_dd]:m-0 [&_dd]:text-ink-secondary [&_dd]:font-mono [&_dd]:text-12 [&_dd]:[overflow-wrap:anywhere]";
const newFact = (): ProfileFact => ({ statement: "", evidence_status: "self_reported", excerpt: null });
const lines = (text: string) => text.split("\n").map((line) => line.trim()).filter(Boolean);

function errorMessage(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 409) return "计划版本或状态已变化，请重新加载并审阅当前计划。";
    if (error.status === 422) return "输入无效：请检查字数、原文片段、固定 commit 来源和预算。";
    if (error.status === 404) return "找不到当前身份可访问的计划。";
    if (error.status === 403) return "请从受控本地工作台访问，并检查服务端身份配置。";
  }
  return "服务或网络暂不可用；可重试同一请求或按任务 ID 重新加载。";
}

export default function PlanEditor({ onTrack, onCreated, initialTaskId, reviewOnly = false, resume = true }: {
  onTrack: (taskId: string) => void;
  onCreated?: (taskId: string) => void;
  initialTaskId?: string;
  reviewOnly?: boolean;
  resume?: boolean;
}) {
  const [goal, setGoal] = useState("");
  const [facts, setFacts] = useState<ProfileFact[]>([newFact()]);
  const [title, setTitle] = useState("");
  const [jd, setJd] = useState("");
  const [sources, setSources] = useState("");
  const [limits, setLimits] = useState(initialBudget);
  const [plan, setPlan] = useState<ProfilePlan | null>(null);
  const [content, setContent] = useState<PlanContent | null>(null);
  const [lookup, setLookup] = useState(initialTaskId ?? "");
  const [busy, setBusy] = useState(false);
  const [memoryBusy, setMemoryBusy] = useState(false);
  const memoryBusyRef = useRef(false);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const identity = useRef<PlanRequestIdentity | null>(null);
  const initialRecovery = useRef(false);
  const prefill = useRef(false);
  const [draftsCount, setDraftsCount] = useState(0);

  // A saved role is handed over once through session storage; the draft never becomes server state
  // until the form is submitted.
  useEffect(() => {
    if (prefill.current || reviewOnly || initialTaskId) return;
    prefill.current = true;
    const staged = takeStagedRole();
    if (staged) {
      setTitle(staged.title);
      setJd(staged.text);
    }
    setDraftsCount(readProfileDrafts().length);
  }, [initialTaskId, reviewOnly]);

  function importDrafts() {
    const drafts = readProfileDrafts();
    if (!drafts.length) return;
    setFacts((values) => {
      const kept = values.filter((fact) => fact.statement.trim() || fact.excerpt?.trim());
      const existing = new Set(kept.map((fact) => fact.statement.trim().toLowerCase()).filter(Boolean));
      const added = drafts
        .filter((draft) => !existing.has(draft.statement.toLowerCase()))
        .map((draft) => ({ ...newFact(), statement: draft.statement, evidence_status: draft.evidence }));
      return [...kept, ...added].slice(0, 12);
    });
  }

  const pending = plan?.snapshot.plan.status === "pending_confirmation";
  usePendingPlanNav(initialTaskId, reviewOnly && plan?.task_id === initialTaskId && pending);
  const dirty = !!plan && JSON.stringify(content) !== JSON.stringify(plan.snapshot.plan.content);
  const request = plan?.snapshot.request;
  const atLimit = !!plan && plan.snapshot.plan.revision >= 20;
  const hasDraft = !plan && Boolean(goal.trim() || facts.some((f) => f.statement.trim() || f.excerpt?.trim()) || title.trim() || jd.trim() || sources.trim());

  const adopt = useCallback((value: ProfilePlan) => {
    const original = value.snapshot.request;
    setGoal(original.goal);
    setFacts(original.profile);
    setTitle(original.job.title);
    setJd(original.job.text);
    setSources(original.source_urls.join("\n"));
    setLimits(original.budget);
    setPlan(value);
    setContent(value.snapshot.plan.content);
    setLookup(value.task_id);
    setStale(false);
    if (value.snapshot.plan.status === "confirmed") {
      clearSessionProfilePlanId();
      saveSessionTaskId(value.task_id);
      if (!reviewOnly) onTrack(value.task_id);
    } else if (value.snapshot.plan.status === "pending_confirmation") {
      saveSessionProfilePlanId(value.task_id);
    } else {
      clearSessionProfilePlanId();
    }
  }, [onTrack, reviewOnly]);

  async function perform(action: () => Promise<ProfilePlan>): Promise<ProfilePlan | null> {
    if (busy) return null;
    setBusy(true);
    setError(null);
    try {
      const value = await action();
      adopt(value);
      return value;
    } catch (reason) {
      setError(errorMessage(reason));
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (memoryBusyRef.current) return;
    const input: ProfileInput = {
      goal: goal.trim(),
      profile: facts.map((fact) => ({ ...fact, statement: fact.statement.trim(), excerpt: fact.excerpt?.trim() || null })),
      job: { title: title.trim(), text: jd.trim(), origin: "user_pasted_text" },
      source_urls: lines(sources),
      budget: limits,
    };
    if (input.source_urls.length === 0) {
      setError("请至少填一个来源地址。研究只从这些公开文档里找证据，没有来源就无法生成计划。");
      return;
    }
    identity.current = resolvePlanIdentity(identity.current, input);
    const id = identity.current.taskId;
    setLookup(id);
    saveSessionProfilePlanId(id);
    const created = await perform(() => createProfilePlan(id, input));
    if (created?.snapshot.plan.status === "pending_confirmation" && onCreated) onCreated(created.task_id);
  }

  async function save() {
    if (!plan || !content) return;
    await perform(() => reviseProfilePlan(plan.task_id, plan.snapshot.plan.revision, content));
  }

  async function decide(decision: "confirmed" | "rejected") {
    if (!plan || dirty || stale) return;
    const taskId = plan.task_id;
    const revision = plan.snapshot.plan.revision;
    const digest = plan.digest;
    setBusy(true);
    setError(null);
    try {
      await decideProfilePlan(taskId, revision, digest, decision);
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      // 服务端是唯一事实来源：写入响应慢或超时后，回读一次计划并按真实状态渲染。
      const latest = await fetchProfilePlan(taskId).catch(() => null);
      if (latest) {
        adopt(latest);
        if (latest.snapshot.plan.status === decision) {
          setError(null);
          if (decision === "confirmed" && reviewOnly) onTrack(latest.task_id);
        }
      }
      setBusy(false);
    }
  }

  function updateFact(index: number, patch: Partial<ProfileFact>) {
    setFacts((values) => values.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  }

  useEffect(() => {
    if (initialRecovery.current) return;
    initialRecovery.current = true;
    if (!initialTaskId && !resume) return;
    const id = initialTaskId ?? readSessionProfilePlanId();
    if (!id) return;
    setLookup(id);
    setBusy(true);
    void fetchProfilePlan(id).then(adopt).catch((reason: unknown) => {
      setError(errorMessage(reason));
      if (reason instanceof ApiError && reason.status === 404) clearSessionProfilePlanId();
    }).finally(() => setBusy(false));
  }, [adopt, initialTaskId, resume]);

  const lookupForm = (
    <form
      className="flex flex-col gap-3 mt-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (!memoryBusyRef.current) void perform(() => fetchProfilePlan(lookup.trim()));
      }}
    >
      <TextField
        id="plan-task-id"
        label="任务 ID"
        value={lookup}
        onChange={(event) => setLookup(event.target.value)}
        required
        disabled={busy || memoryBusy}
        pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
        className="font-mono text-12"
      />
      <Button variant="secondary" disabled={busy || memoryBusy || !lookup.trim()}>
        {dirty ? "重新加载并放弃未保存修改" : hasDraft ? "加载计划并替换当前未保存资料" : "加载最新计划"}
      </Button>
    </form>
  );

  /* ---------------- creation (S05) ---------------- */
  if (!reviewOnly && !plan) {
    return (
      <div className="grid gap-5 items-start min-w-0 grid-cols-[minmax(0,3fr)_minmax(0,2fr)] max-lg:grid-cols-1">
        <form onSubmit={submit} aria-labelledby="create-heading">
          <h2 className="sr-only text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]" id="create-heading">背景、岗位与来源</h2>
          <fieldset className="flex flex-col gap-4 m-0 p-0 border-0 min-w-0" disabled={busy || memoryBusy}>
            <Panel title="研究目标">
              <TextAreaField
                id="profile-goal"
                label="目标描述"
                hint="最多 4000 字。"
                maxLength={4000}
                value={goal}
                required
                onChange={(event) => setGoal(event.target.value)}
                placeholder="例如：我和这个岗位之间还差哪些能力，应该先补什么"
              />
            </Panel>

            <Panel title="我的背景">
              <MemoryPicker
                onCopy={(copied) => setFacts(appendMemoryProfile(facts, copied))}
                onBusyChange={(value) => { memoryBusyRef.current = value; setMemoryBusy(value); }}
              />
              <ol className="flex flex-col gap-4 my-4 p-0 list-none">
                {facts.map((fact, index) => (
                  <li className="p-4 border border-line rounded-control bg-surface-row" key={index}>
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-ink-secondary text-12 font-semibold">经历 {index + 1}</span>
                      {facts.length > 1 ? (
                        <button
                          className={LINK_ACTION + " text-danger hover:text-danger"}
                          type="button"
                          onClick={() => setFacts((values) => values.filter((_, i) => i !== index))}
                        >
                          移除
                        </button>
                      ) : null}
                    </div>
                    <TextAreaField
                      id={`fact-${index}`}
                      label="事实陈述"
                      hint="每条一件事，最多 500 字。"
                      maxLength={500}
                      value={fact.statement}
                      required
                      onChange={(event) => updateFact(index, { statement: event.target.value })}
                    />
                    <SelectField
                      id={`evidence-${index}`}
                      label="证据状态"
                      value={fact.evidence_status}
                      onChange={(event) => updateFact(index, { evidence_status: event.target.value as ProfileFact["evidence_status"] })}
                    >
                      <option value="self_reported">个人自述</option>
                      <option value="insufficient">证据不足</option>
                    </SelectField>
                    <details className={"mt-4 " + DISCLOSURE_SUMMARY} open={Boolean(fact.excerpt)}>
                      <summary>附原文片段（可选）</summary>
                      <TextAreaField
                        id={`excerpt-${index}`}
                        label="原文片段"
                        hint="从材料中粘贴原文；片段必须包含上面的完整陈述。"
                        maxLength={1000}
                        value={fact.excerpt ?? ""}
                        onChange={(event) => updateFact(index, { excerpt: event.target.value || null })}
                      />
                    </details>
                  </li>
                ))}
              </ol>
              {facts.length < 12 ? (
                <Button variant="secondary" size="sm" type="button" onClick={() => setFacts((values) => [...values, newFact()])}>
                  <Icon name="plus" size={13} />添加一条经历
                </Button>
              ) : null}
              {draftsCount > 0 && facts.length < 12 ? (
                <Button variant="quiet" size="sm" type="button" onClick={importDrafts}>
                  带入本机背景（{draftsCount}）
                </Button>
              ) : null}
            </Panel>

            <Panel title="目标岗位">
              <div className={FORM_GRID}>
                <TextField
                  id="job-title"
                  label="岗位名称"
                  maxLength={120}
                  value={title}
                  required
                  onChange={(event) => setTitle(event.target.value)}
                />
              </div>
              <TextAreaField
                id="job-text"
                label="岗位原文"
                hint="最多 12000 字。"
                maxLength={12000}
                value={jd}
                required
                rows={8}
                onChange={(event) => setJd(event.target.value)}
              />
            </Panel>

            <Panel title="资料来源">
              <SourceField id="profile-sources" value={sources} onChange={setSources} />
              <details className={"mt-4 " + DISCLOSURE_SUMMARY}>
                <summary>研究限制</summary>
                <BudgetFields value={limits} onChange={setLimits} prefix="initial" />
              </details>
            </Panel>

            <div className="flex items-center justify-between gap-5 p-4 px-5 border border-line rounded-control bg-paper max-md:flex-col max-md:items-stretch">
              <div className="[&_strong]:block [&_strong]:text-13 [&_strong]:font-semibold [&_span]:block [&_span]:mt-1 [&_span]:max-w-[60ch] [&_span]:text-ink-muted [&_span]:text-12 [&_span]:leading-[1.55]">
                <strong>{busy ? "正在提交…" : "提交后先生成待确认计划"}</strong>
                <span>只填写虚构的经历与岗位，不要填写真实简历或密钥。</span>
              </div>
              <Button type="submit" disabled={busy}>
                {busy ? <><span className={SPINNER} aria-hidden="true" />提交中…</> : identity.current ? "提交资料（输入未变，沿用原任务）" : "生成并保存待确认计划"}
              </Button>
            </div>
          </fieldset>
          {error ? <ErrorNotice title="提交没有完成">{error}</ErrorNotice> : null}
        </form>

        <aside className="sticky top-[calc(var(--topbar-height)+var(--space-4))] flex flex-col gap-4 max-lg:static">
          <Panel title="提交后会发生什么">
            <ul className="m-0 p-0 list-none [&_li]:flex [&_li]:items-start [&_li]:gap-2 [&_li]:py-2 [&_li]:text-ink-secondary [&_li]:text-12 [&_li]:leading-[1.6] [&_li]:border-b [&_li]:border-line-quiet [&_li]:last:border-0 [&_li>span:first-child]:flex-none [&_li>span:first-child]:mt-1">
              {/* 这四个小标签只是步骤名，点不动：蓝色在本产品里只表示可点，
                  所以用中性灰底，不占强调色。 */}
              <li><span className={TAG + " bg-surface-muted text-ink-secondary"}>计划</span>先保存一版研究计划，状态为等待你确认。</li>
              <li><span className={TAG + " bg-surface-muted text-ink-secondary"}>确认</span>你确认具体版本后才排队执行。</li>
              <li><span className={TAG + " bg-surface-muted text-ink-secondary"}>修改</span>计划每改一次就生成新版本，旧版本保留。</li>
              <li><span className={TAG + " bg-surface-muted text-ink-secondary"}>证据</span>报告结论只能引用来源原文，不能编造。</li>
            </ul>
          </Panel>
          <Panel title="已经生成过计划？" caption="按任务 ID 打开">
            {lookupForm}
          </Panel>
        </aside>
      </div>
    );
  }

  /* ---------------- review (S06) ---------------- */
  if (reviewOnly && !plan) {
    return (
      <>
        {busy ? <p className={LOADING_REGION} role="status">正在读取研究计划…</p> : null}
        {error ? <ErrorNotice title="读取计划没有完成">{error}</ErrorNotice> : null}
        <Panel title="按任务 ID 重新加载计划">{lookupForm}</Panel>
      </>
    );
  }

  if (!plan || !content || !request) {
    return error ? <ErrorNotice title="读取计划没有完成">{error}</ErrorNotice> : <p className={LOADING_REGION}>正在读取研究计划…</p>;
  }

  const status = plan.snapshot.plan.status;
  const sourceCount = content.source_urls.filter((url) => url.trim()).length;

  return (
      <div>
      <PageHeader
        eyebrow="研究计划"
        title={request.goal}
        stats={[{ label: "状态", value: pending ? "待确认" : status === "rejected" ? "已拒绝" : "已确认" }]}
        actions={
          <>
            <StatusLabel value={status} />
            <Button variant="secondary" asChild><Link href={`/research/${plan.task_id}`}>研究进展</Link></Button>
          </>
        }
      />

      {stale ? (
        <div className="block my-4 py-3 px-4 rounded-control bg-warning-tint text-(--color-notice-warning-ink) text-13 leading-normal [&_strong]:block [&_strong]:mb-1 [&_strong]:font-semibold">
          <strong>计划已在别处变化</strong>
          <p>请用右侧的“重新加载当前计划”读取最新版本，再决定确认或拒绝。</p>
        </div>
      ) : null}
      {error ? <ErrorNotice title="这次操作没有完成">{error}</ErrorNotice> : null}

      <div className="grid gap-5 items-start min-w-0 grid-cols-[minmax(0,3fr)_minmax(0,2fr)] max-lg:grid-cols-1">
        <div>
          <fieldset className="flex flex-col gap-4 m-0 p-0 border-0 min-w-0" disabled={busy || !pending || stale}>
            <Panel title="要回答的问题" caption="每行一个问题，1–8 个。报告的章节会按这些问题组织。">
              <QuestionsField
                id="research-questions"
                label="研究问题"
                hint="直接写你希望报告回答的问题。"
                values={content.research_questions}
                onChange={(value) => setContent({ ...content, research_questions: value })}
                disabled={busy || !pending || stale}
              />
            </Panel>

            <Panel title="需要补充证据的地方" caption="你的背景与岗位要求之间尚不确定的部分，每行一个，1–8 个。">
              <QuestionsField
                id="gap-questions"
                label="差距问题"
                hint="报告会据此标出“证据不足”与“已确认差距”。"
                values={content.gap_questions}
                onChange={(value) => setContent({ ...content, gap_questions: value })}
                disabled={busy || !pending || stale}
              />
            </Panel>

            <Panel
              title="来源与研究限制"
              caption={`${sourceCount} 个来源，最多找 ${content.budget.max_results} 条资料`}
            >
              <SourceField
                id="plan-sources"
                value={content.source_urls.join("\n")}
                onChange={(value) => setContent({ ...content, source_urls: value.split("\n") })}
                disabled={busy || !pending || stale}
              />
              <details className={"mt-4 " + DISCLOSURE_SUMMARY}>
                <summary>研究限制</summary>
                <BudgetFields
                  value={content.budget}
                  onChange={(value) => setContent({ ...content, budget: value })}
                  prefix="plan"
                  disabled={busy || !pending || stale}
                />
              </details>
            </Panel>
          </fieldset>

          {pending ? (
            <section className="flex flex-col gap-3 mt-4 p-4 px-5 rounded-card bg-paper" aria-label="计划决定">
              <p className="text-ink-secondary text-12 leading-[1.55]">
                {stale
                  ? "计划已在别处变化，请先重新加载最新版本。"
                  : dirty
                    ? "你修改了计划。保存为新版本后才能确认。"
                    : `当前是第 ${plan.snapshot.plan.revision} 版。确认后按这一版开始研究；拒绝则不会执行。`}
              </p>
              <div className="flex gap-2 flex-wrap max-md:flex-col max-md:[&>button]:w-full">
                {dirty ? (
                  <Button variant="secondary" type="button" disabled={busy || atLimit} onClick={() => void save()}>
                    保存为下一版本
                  </Button>
                ) : null}
                <Button type="button" disabled={busy || dirty || stale} onClick={() => void decide("confirmed")}>
                  确认此版本并执行
                </Button>
                <Button variant="destructive" type="button" disabled={busy || dirty || stale} onClick={() => void decide("rejected")}>
                  拒绝此计划
                </Button>
              </div>
              {atLimit ? <p className={FIELD_HINT}>已达 20 个版本；如需继续修改，请创建新任务。</p> : null}
            </section>
          ) : null}

          <details className={"mt-4 " + DISCLOSURE_SUMMARY}>
            <summary>你提交的背景与岗位</summary>
            <div className="grid gap-2 min-w-0">
              <h3 className="my-4 mb-2 font-semibold first:mt-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">背景事实</h3>
              <ul className="flex flex-col gap-2 m-0 p-0 list-none [&_li]:p-3 [&_li]:bg-surface-row [&_li]:rounded-control [&_li]:text-ink [&_li]:text-13 [&_li]:leading-[1.6] [&_li>span+span]:ml-2 [&_blockquote]:my-2 [&_blockquote]:pl-3 [&_blockquote]:border-l [&_blockquote]:border-l-2 [&_blockquote]:border-l-line-strong [&_blockquote]:text-ink-muted [&_blockquote]:text-12">
                {request.profile.map((fact, index) => (
                  <li key={index}>
                    <span>{fact.statement}</span>
                    <span className={TAG + " bg-transparent border border-line text-ink-muted"}>{fact.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
                    {fact.excerpt ? <blockquote><p>{fact.excerpt}</p></blockquote> : null}
                  </li>
                ))}
              </ul>
              <h3 className="my-4 mb-2 font-semibold first:mt-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">{request.job.title}</h3>
              <pre className="m-0 p-3 max-h-[320px] overflow-auto rounded-control bg-surface-row text-ink-secondary font-ui text-12 leading-[1.65] whitespace-pre-wrap">{request.job.text}</pre>
            </div>
          </details>

          <details className={"mt-4 " + DISCLOSURE_SUMMARY}>
            <summary>版本记录</summary>
            {plan.history ? (
              <ol className="flex flex-col gap-2 m-0 p-0 list-none [&_li]:p-3 [&_li]:border [&_li]:border-line-quiet [&_li]:rounded-control [&_strong]:flex [&_strong]:items-center [&_strong]:gap-2 [&_strong]:text-12 [&_strong]:font-semibold [&_p]:mt-1 [&_p]:text-ink-muted [&_p]:text-12 [&_p]:leading-[1.55]">
                {plan.history.map((item, index) => (
                  <li key={index}>
                    <strong>第 {item.revision} 版 · <StatusLabel value={item.status} /></strong>
                    <p>{item.content.research_questions.join(" / ")}</p>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="py-2 text-ink-muted text-12 leading-[1.6]">重新加载计划后可查看版本记录。</p>
            )}
          </details>

          <details className={"mt-4 " + DISCLOSURE_SUMMARY}>
            <summary>技术信息</summary>
            <dl className={META_GRID}>
              <div><dt>任务 ID</dt><dd>{plan.task_id}</dd></div>
              <div><dt>版本</dt><dd>{plan.snapshot.plan.revision}</dd></div>
              <div><dt>审阅摘要</dt><dd>{plan.digest}</dd></div>
            </dl>
            {lookupForm}
          </details>

          {!reviewOnly ? (
            <button
              className={LINK_ACTION}
              type="button"
              disabled={busy}
              onClick={() => {
                identity.current = null;
                clearSessionProfilePlanId();
                setPlan(null);
                setContent(null);
                setLookup("");
                setStale(false);
                setError(null);
              }}
            >
              以当前资料创建新任务
            </button>
          ) : null}
        </div>

        <aside className="sticky top-[calc(var(--topbar-height)+var(--space-4))] flex flex-col gap-4 max-lg:static">
          <Panel title="计划摘要">
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>状态</span><strong><StatusLabel value={status} /></strong></div>
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>版本</span><strong>{plan.snapshot.plan.revision} / 20</strong></div>
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>研究问题</span><strong>{content.research_questions.filter((q) => q.trim()).length} 个</strong></div>
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>差距问题</span><strong>{content.gap_questions.filter((q) => q.trim()).length} 个</strong></div>
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>来源</span><strong>{sourceCount} / 3</strong></div>
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>资料条数</span><strong>{content.budget.max_results}</strong></div>
            <div className="flex justify-between items-baseline gap-3 py-2 border-b border-line-quiet text-12 text-ink last:border-0 [&_span]:text-ink-muted [&_strong]:text-right [&_strong]:font-semibold [&_strong]:min-w-0 [&_strong]:[overflow-wrap:anywhere] [&_strong]:break-all"><span>等待上限</span><strong>{content.budget.timeout_seconds} 秒</strong></div>
          </Panel>
        </aside>
      </div>
    </div>
  );
}
