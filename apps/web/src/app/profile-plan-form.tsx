"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import MemorySelector from "./memory-selector";
import { appendMemoryProfile } from "../lib/memory-profile";
import {
  clearSessionProfilePlanId, readSessionProfilePlanId, saveSessionProfilePlanId, saveSessionTaskId,
} from "../lib/task-session";
import {
  ApiError, createProfilePlan, decideProfilePlan, fetchProfilePlan, resolvePlanIdentity, reviseProfilePlan,
  type PlanContent, type PlanBudget, type ProfileFact, type ProfileInput, type ProfilePlan, type PlanRequestIdentity,
} from "../lib/research-api";

const initialBudget: PlanBudget = { max_rounds: 1, max_results: 10, timeout_seconds: 1200 };
const fact = (): ProfileFact => ({ statement: "", evidence_status: "self_reported", excerpt: null });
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

export default function ProfilePlanForm({ onTrack, onCreated, initialTaskId, reviewOnly = false, resume = true }: {
  onTrack: (taskId: string) => void;
  onCreated?: (taskId: string) => void;
  initialTaskId?: string;
  reviewOnly?: boolean;
  resume?: boolean;
}) {
  const [goal, setGoal] = useState("");
  const [facts, setFacts] = useState<ProfileFact[]>([fact()]);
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
  const pending = plan?.snapshot.plan.status === "pending_confirmation";
  const dirty = !!plan && JSON.stringify(content) !== JSON.stringify(plan.snapshot.plan.content);

  const adopt = useCallback((value: ProfilePlan) => {
    const original = value.snapshot.request;
    setGoal(original.goal); setFacts(original.profile); setTitle(original.job.title);
    setJd(original.job.text); setSources(original.source_urls.join("\n")); setLimits(original.budget);
    setPlan(value);
    setContent(value.snapshot.plan.content);
    setLookup(value.task_id);
    setStale(false);
    if (value.snapshot.plan.status === "confirmed") {
      clearSessionProfilePlanId();
      saveSessionTaskId(value.task_id);
      onTrack(value.task_id);
    } else if (value.snapshot.plan.status === "pending_confirmation") {
      saveSessionProfilePlanId(value.task_id);
    } else {
      clearSessionProfilePlanId();
    }
  }, [onTrack]);
  async function perform(action: () => Promise<ProfilePlan>): Promise<ProfilePlan | null> {
    if (busy) return null;
    setBusy(true); setError(null);
    try {
      const value = await action();
      adopt(value);
      return value;
    }
    catch (reason) {
      setError(errorMessage(reason));
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      return null;
    } finally { setBusy(false); }
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (memoryBusyRef.current) return;
    const input: ProfileInput = { goal: goal.trim(), profile: facts.map((f) => ({ ...f, statement: f.statement.trim(), excerpt: f.excerpt?.trim() || null })),
      job: { title: title.trim(), text: jd.trim(), origin: "user_pasted_text" }, source_urls: lines(sources), budget: limits };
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
    await perform(() => decideProfilePlan(plan.task_id, plan.snapshot.plan.revision, plan.digest, decision));
  }
  function updateFact(index: number, patch: Partial<ProfileFact>) {
    setFacts((values) => values.map((item, i) => i === index ? { ...item, ...patch } : item));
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

  const request = plan?.snapshot.request;
  const atLimit = !!plan && plan.snapshot.plan.revision >= 20;
  const hasDraft = !plan && (goal.trim() || facts.some((f) => f.statement.trim() || f.excerpt?.trim()) || title.trim() || jd.trim() || sources.trim());
  const lookupForm = <form className="plan-lookup" onSubmit={(e) => { e.preventDefault(); if (!memoryBusyRef.current) void perform(() => fetchProfilePlan(lookup.trim())); }}>
    <label htmlFor="plan-task-id">任务 ID</label>
    <div className="inline-field">
      <input id="plan-task-id" className="mono" value={lookup} onChange={(e) => setLookup(e.target.value)} required disabled={busy || memoryBusy}
        pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}" />
      <button className="secondary" disabled={busy || memoryBusy || !lookup.trim()}>{dirty ? "重新加载并放弃未保存修改" : hasDraft ? "加载计划并替换当前未保存资料" : "加载最新计划"}</button>
    </div>
  </form>;

  return <section className="profile-plan" aria-labelledby="profile-heading">
    {!reviewOnly && !plan && <form className="plan-create" onSubmit={submit}>
      <h2 id="profile-heading" className="visually-hidden">背景、岗位与来源</h2>
      <fieldset className="plan-fields" disabled={busy || memoryBusy}>
        <div className="form-section">
          <div className="form-section-head"><h3>研究目标</h3><p>你想通过这次研究弄清楚什么。</p></div>
          <div className="form-section-body">
            <label htmlFor="profile-goal" className="visually-hidden">研究目标</label>
            <textarea id="profile-goal" maxLength={4000} value={goal} onChange={(e) => setGoal(e.target.value)} required
              placeholder="例如：我和这个岗位之间还差哪些能力，应该先补什么" />
          </div>
        </div>

        <div className="form-section">
          <div className="form-section-head"><h3>我的背景</h3><p>与岗位相关的经历，每条一件事，1–12 条。只写你能说清楚的；没有写到的部分，报告会标为未知。</p></div>
          <div className="form-section-body">
            <MemorySelector onCopy={(copied) => setFacts(appendMemoryProfile(facts, copied))}
              onBusyChange={(value) => { memoryBusyRef.current = value; setMemoryBusy(value); }} />
            <ol className="fact-list">
              {facts.map((f, i) => <li className="fact-row" key={i}>
                <label htmlFor={`fact-${i}`}>经历 {i + 1}</label>
                <textarea id={`fact-${i}`} maxLength={500} value={f.statement} onChange={(e) => updateFact(i, { statement: e.target.value })} required />
                <div className="fact-row-meta">
                  <label htmlFor={`evidence-${i}`} className="visually-hidden">经历 {i + 1} 的证据状态</label>
                  <select id={`evidence-${i}`} value={f.evidence_status} onChange={(e) => updateFact(i, { evidence_status: e.target.value as ProfileFact["evidence_status"] })}>
                    <option value="self_reported">个人自述</option><option value="insufficient">证据不足</option>
                  </select>
                  {facts.length > 1 && <button type="button" className="text-button danger-text" onClick={() => setFacts((v) => v.filter((_, n) => n !== i))}>移除事实 {i + 1}</button>}
                </div>
                <details className="fact-excerpt" open={!!f.excerpt}>
                  <summary>附原文片段（可选）</summary>
                  <label htmlFor={`excerpt-${i}`} className="visually-hidden">经历 {i + 1} 的原文片段</label>
                  <p className="hint">从简历等材料中粘贴原文，片段必须包含上面的完整陈述。</p>
                  <textarea id={`excerpt-${i}`} maxLength={1000} value={f.excerpt ?? ""} onChange={(e) => updateFact(i, { excerpt: e.target.value || null })} />
                </details>
              </li>)}
            </ol>
            {facts.length < 12 && <button type="button" className="secondary" onClick={() => setFacts((v) => [...v, fact()])}>添加事实</button>}
          </div>
        </div>

        <div className="form-section">
          <div className="form-section-head"><h3>目标岗位</h3><p>粘贴一份完整的岗位描述，原文只作为研究材料。</p></div>
          <div className="form-section-body">
            <div className="field"><label htmlFor="job-title">岗位名称</label>
              <input id="job-title" maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} required /></div>
            <div className="field"><label htmlFor="job-text">岗位原文</label>
              <textarea id="job-text" className="tall" maxLength={12000} value={jd} onChange={(e) => setJd(e.target.value)} required /></div>
          </div>
        </div>

        <div className="form-section">
          <div className="form-section-head"><h3>资料来源</h3><p>研究会从这些公开文档里寻找证据。</p></div>
          <div className="form-section-body">
            <SourceInput id="profile-sources" value={sources} onChange={setSources} />
            <details className="disclosure"><summary>研究限制</summary><BudgetInput value={limits} onChange={setLimits} prefix="initial" /></details>
          </div>
        </div>

        <div className="form-submit">
          <button type="submit">{busy ? "保存中…" : identity.current ? "提交资料（相同输入重试原任务）" : "生成并保存待确认计划"}</button>
          <p className="muted">先生成研究计划，你确认后才开始研究。请只填写虚构的经历和岗位，不要填写真实简历、联系方式或密钥。</p>
        </div>
      </fieldset>
    </form>}

    {reviewOnly && !plan && busy && <p className="muted" role="status">正在读取研究计划…</p>}
    {error && <p className="notice" role="alert">{error}</p>}
    {!plan && error && <button className="secondary" type="button" disabled={busy} onClick={() => { identity.current = null; clearSessionProfilePlanId(); setLookup(""); setError(null); setStale(false); }}>用新任务 ID 重新提交</button>}
    {plan && content && request && <div className="plan-doc">
      <header className="page-head">
        <p className={`state state-${plan.snapshot.plan.status}`}>{statusText(plan.snapshot.plan.status)}</p>
        <h1 id="profile-heading">{request.goal}</h1>
        <p className="lede">{pending ? "这是根据你的背景和目标岗位生成的研究计划。可以直接修改下面的问题，确认后才会开始研究。"
          : plan.snapshot.plan.status === "rejected" ? "这个计划已被拒绝，没有执行。" : "这个计划已确认，研究已进入执行。"}</p>
      </header>

      <fieldset className="plan-fields" disabled={busy || !pending || stale}>
        <div className="plan-block">
          <QuestionInput id="research-questions" title="要回答的问题" hint="每行一个问题，1–8 个。" values={content.research_questions}
            onChange={(v) => setContent({ ...content, research_questions: v })} />
        </div>
        <div className="plan-block">
          <QuestionInput id="gap-questions" title="需要补充证据的地方" hint="你的背景与岗位要求之间尚不确定的部分，每行一个，1–8 个。" values={content.gap_questions}
            onChange={(v) => setContent({ ...content, gap_questions: v })} />
        </div>
        <details className="disclosure plan-block">
          <summary>来源与研究限制 · {content.source_urls.filter((u) => u.trim()).length} 个来源，最多 {content.budget.max_results} 条结果</summary>
          <SourceInput id="plan-sources" value={content.source_urls.join("\n")} onChange={(v) => setContent({ ...content, source_urls: v.split("\n") })} />
          <BudgetInput value={content.budget} onChange={(v) => setContent({ ...content, budget: v })} prefix="plan" />
        </details>

        {pending && <div className="decision-bar" role="group" aria-label="计划决定">
          <p className="decision-note">{stale ? "计划已在别处变化，请展开“技术信息”重新加载后再决定。"
            : dirty ? "你修改了计划。保存为新版本后才能确认。"
            : `当前是第 ${plan.snapshot.plan.revision} 版。确认后按这一版开始研究；拒绝则不会执行。`}</p>
          <div className="actions">
            {dirty && <button type="button" disabled={atLimit} onClick={() => void save()}>保存为下一版本</button>}
            <button type="button" className={dirty ? "secondary" : undefined} disabled={dirty} onClick={() => void decide("confirmed")}>确认此版本并执行</button>
            <button className="text-button danger-text" type="button" disabled={dirty} onClick={() => void decide("rejected")}>拒绝此计划</button>
          </div>
        </div>}
      </fieldset>
      {atLimit && pending && <p className="notice">已达 20 个版本；如需继续修改，请创建新任务。</p>}

      <details className="disclosure">
        <summary>你提交的背景与岗位</summary>
        <div className="plan-source">
          <h3>背景</h3>
          <ul>{request.profile.map((f, i) => <li key={i}>{f.statement} <span className="muted">· {f.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</span>
            {f.excerpt && <blockquote><p>{f.excerpt}</p></blockquote>}</li>)}</ul>
          <h3>{request.job.title}</h3>
          <pre className="plan-text">{request.job.text}</pre>
        </div>
      </details>
      <details className="disclosure">
        <summary>版本记录</summary>
        {plan.history ? <ol className="plan-history">{plan.history.map((item, i) => <li key={i}>
          <strong>第 {item.revision} 版 · {statusText(item.status)}</strong>
          <p>{item.content.research_questions.join(" / ")}</p>
        </li>)}</ol> : <p className="muted">重新加载计划后可查看版本记录。</p>}
      </details>
      <details className="disclosure">
        <summary>技术信息</summary>
        <dl className="meta-grid"><dt>任务 ID</dt><dd>{plan.task_id}</dd><dt>版本</dt><dd>{plan.snapshot.plan.revision}</dd><dt>审阅摘要</dt><dd>{plan.digest}</dd></dl>
        {lookupForm}
      </details>
      {!reviewOnly && <button type="button" className="text-button" disabled={busy} onClick={() => { identity.current = null; clearSessionProfilePlanId(); setPlan(null); setContent(null); setLookup(""); setStale(false); setError(null); }}>以当前资料创建新任务</button>}
    </div>}

    {!plan && <details className="disclosure">
      <summary>{reviewOnly ? "按任务 ID 重新加载计划" : "已经生成过计划？按任务 ID 打开"}</summary>
      {lookupForm}
    </details>}
  </section>;
}

function statusText(status: string) {
  return ({ pending_confirmation: "等待你确认", confirmed: "已确认", rejected: "已拒绝" } as Record<string, string>)[status] ?? "状态无法识别";
}
function SourceInput({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  return <div className="field"><label htmlFor={id}>来源地址</label>
    <p className="hint">每行一个，1–3 个。目前只支持 langchain-ai/langgraph 仓库固定 commit 的 Markdown（.md）文件地址。</p>
    <textarea id={id} className="mono" value={value} maxLength={6150} onChange={(e) => onChange(e.target.value)} required
      placeholder="https://raw.githubusercontent.com/langchain-ai/langgraph/{commit}/README.md" /></div>;
}
function QuestionInput({ id, title, hint, values, onChange }: { id: string; title: string; hint: string; values: string[]; onChange: (value: string[]) => void }) {
  return <><label htmlFor={id}>{title}</label><p className="hint">{hint}</p>
    <textarea id={id} value={values.join("\n")} maxLength={4007} rows={Math.max(3, values.length + 1)}
      onChange={(e) => onChange(e.target.value.split("\n"))} required /></>;
}
function BudgetInput({ value, onChange, prefix }: { value: PlanBudget; onChange: (value: PlanBudget) => void; prefix: string }) {
  return <div className="budget-fields">
    <div className="field-row">
      <div className="field"><label htmlFor={`${prefix}-results`}>最多结果数（1–10）</label><input id={`${prefix}-results`} type="number" min={1} max={10} step={1} required value={value.max_results}
        onChange={(e) => onChange({ ...value, max_results: e.target.valueAsNumber })} /></div>
      <div className="field"><label htmlFor={`${prefix}-timeout`}>超时秒数（1–1200）</label><input id={`${prefix}-timeout`} type="number" min={1} max={1200} step={1} required value={value.timeout_seconds}
        onChange={(e) => onChange({ ...value, timeout_seconds: e.target.valueAsNumber })} /></div>
    </div>
    <p className="hint">检索固定为 1 轮。</p>
  </div>;
}
