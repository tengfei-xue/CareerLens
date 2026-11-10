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
const label = (status: string) => ({ pending_confirmation: "待确认", confirmed: "已确认", rejected: "已拒绝" })[status] ?? status;

function errorMessage(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 409) return "计划版本或状态已变化，请重新加载并审阅当前计划。";
    if (error.status === 422) return "输入无效：请检查字数、原文片段、固定 commit 来源和预算。";
    if (error.status === 404) return "找不到当前身份可访问的计划。";
    if (error.status === 403) return "请从受控本地工作台访问，并检查服务端身份配置。";
  }
  return "服务或网络暂不可用；可重试同一请求或按任务 ID 重新加载。";
}

export default function ProfilePlanForm({ onTrack, onCreated, initialTaskId, reviewOnly = false, resume = true, embedded = false }: {
  onTrack: (taskId: string) => void;
  onCreated?: (taskId: string) => void;
  initialTaskId?: string;
  reviewOnly?: boolean;
  resume?: boolean;
  embedded?: boolean;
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

  return <section className="workspace plan-workspace" aria-labelledby="profile-heading">
    {embedded
      ? <div className="section-heading"><div><p className="eyebrow">路径 A / 计划审阅</p><h2 id="profile-heading">资料、计划与确认</h2></div></div>
      : <div className="section-heading"><div><p className="eyebrow">资料与岗位</p><h1 id="profile-heading">先审阅研究计划</h1></div></div>}
    <p className="notice">本地合成资料验收入口：仅填写虚构经历和虚构岗位，不填写真实简历、联系方式或密钥。个人自述和原文片段不代表能力已核验，缺失材料一律未知。</p>
    {!reviewOnly && !plan && <form className="task-form" onSubmit={submit}>
      <fieldset className="plan-fields" disabled={busy || memoryBusy}>
        <label htmlFor="profile-goal">研究目标</label>
        <textarea id="profile-goal" maxLength={4000} value={goal} onChange={(e) => setGoal(e.target.value)} required />
        <h3>个人事实（1–12 条）</h3>
        <MemorySelector onCopy={(copied) => setFacts(appendMemoryProfile(facts, copied))}
          onBusyChange={(value) => { memoryBusyRef.current = value; setMemoryBusy(value); }} />
        {facts.map((f, i) => <fieldset className="fact-fields" key={i}>
          <legend>事实 {i + 1}</legend>
          <label htmlFor={`fact-${i}`}>经历或材料陈述</label>
          <textarea id={`fact-${i}`} maxLength={500} value={f.statement} onChange={(e) => updateFact(i, { statement: e.target.value })} required />
          <label htmlFor={`evidence-${i}`}>证据状态</label>
          <select id={`evidence-${i}`} value={f.evidence_status} onChange={(e) => updateFact(i, { evidence_status: e.target.value as ProfileFact["evidence_status"] })}>
            <option value="self_reported">个人自述</option><option value="insufficient">证据不足</option>
          </select>
          <label htmlFor={`excerpt-${i}`}>可选原文片段（须包含完整陈述）</label>
          <textarea id={`excerpt-${i}`} maxLength={1000} value={f.excerpt ?? ""} onChange={(e) => updateFact(i, { excerpt: e.target.value || null })} />
          {facts.length > 1 && <button type="button" className="secondary" onClick={() => setFacts((v) => v.filter((_, n) => n !== i))}>移除事实 {i + 1}</button>}
        </fieldset>)}
        {facts.length < 12 && <button type="button" className="secondary" onClick={() => setFacts((v) => [...v, fact()])}>添加事实</button>}
        <label htmlFor="job-title">岗位名称</label>
        <input id="job-title" maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} required />
        <label htmlFor="job-text">粘贴一份岗位原文</label>
        <textarea id="job-text" maxLength={12000} value={jd} onChange={(e) => setJd(e.target.value)} required />
        <SourceInput id="profile-sources" value={sources} onChange={setSources} />
        <BudgetInput value={limits} onChange={setLimits} prefix="initial" />
        <button type="submit">{busy ? "保存中…" : identity.current ? "提交资料（相同输入重试原任务）" : "生成并保存待确认计划"}</button>
      </fieldset>
    </form>}
    {reviewOnly && !plan && busy && <p className="muted" role="status">正在读取计划与版本记录…</p>}
    <form className="task-form plan-lookup" onSubmit={(e) => { e.preventDefault(); if (!memoryBusyRef.current) void perform(() => fetchProfilePlan(lookup.trim())); }}>
      <label htmlFor="plan-task-id">按任务 ID 加载计划与版本记录（刷新后可恢复）</label>
      <input id="plan-task-id" value={lookup} onChange={(e) => setLookup(e.target.value)} required disabled={busy || memoryBusy}
        pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}" />
      <button className="secondary" disabled={busy || memoryBusy || !lookup.trim()}>{dirty ? "重新加载并放弃未保存修改" : !plan && (goal.trim() || facts.some((f) => f.statement.trim() || f.excerpt?.trim()) || title.trim() || jd.trim() || sources.trim()) ? "加载计划并替换当前未保存资料" : "加载最新计划"}</button>
    </form>
    {error && <p className="notice" role="alert">{error}</p>}
    {!plan && error && <button className="secondary" type="button" disabled={busy} onClick={() => { identity.current = null; clearSessionProfilePlanId(); setLookup(""); setError(null); setStale(false); }}>用新任务 ID 重新提交</button>}
    {plan && content && <div className="task-form">
      <h2>计划 v{plan.snapshot.plan.revision} · {label(plan.snapshot.plan.status)}</h2>
      <p className="plan-binding">审阅摘要（确认时绑定）：<span>{plan.digest}</span></p>
      <details><summary>原始资料与岗位（只读）</summary><p className="plan-text">目标：{plan.snapshot.request.goal}</p>
        {plan.snapshot.request.profile.map((f, i) => <blockquote key={i}><p>profile[{i}]：{f.statement} · {f.evidence_status === "self_reported" ? "个人自述" : "证据不足"}</p>{f.excerpt && <p>原文片段：{f.excerpt}</p>}</blockquote>)}
        <p>岗位：{plan.snapshot.request.job.title} · 用户粘贴原文</p><pre className="plan-text">{plan.snapshot.request.job.text}</pre>
        <p>原始公开来源（只读）：</p>{plan.snapshot.request.source_urls.map((url) => <p className="plan-text" key={url}>{url}</p>)}
        <p>原始研究预算：{plan.snapshot.request.budget.max_rounds} 轮 / {plan.snapshot.request.budget.max_results} 条 / {plan.snapshot.request.budget.timeout_seconds} 秒</p>
      </details>
      <fieldset className="plan-fields" disabled={busy || !pending || stale}>
        <QuestionInput id="research-questions" title="研究问题（每行一项，1–8 项，每项最多 500 字）" values={content.research_questions}
          onChange={(v) => setContent({ ...content, research_questions: v })} />
        <QuestionInput id="gap-questions" title="待补证据与差距问题（每行一项，1–8 项）" values={content.gap_questions}
          onChange={(v) => setContent({ ...content, gap_questions: v })} />
        <SourceInput id="plan-sources" value={content.source_urls.join("\n")} onChange={(v) => setContent({ ...content, source_urls: v.split("\n") })} />
        <BudgetInput value={content.budget} onChange={(v) => setContent({ ...content, budget: v })} prefix="plan" />
        <button type="button" disabled={!dirty || plan.snapshot.plan.revision >= 20} onClick={() => void save()}>保存为下一版本</button>
        <p className="muted">{dirty ? "存在未保存修改：保存后才能确认或拒绝。" : "审阅上方版本后，明确确认才会排队执行；拒绝不会派发研究。"}</p>
        <div className="plan-actions"><button type="button" disabled={dirty} onClick={() => void decide("confirmed")}>确认此版本并执行</button>
          <button className="secondary" type="button" disabled={dirty} onClick={() => void decide("rejected")}>拒绝此计划</button></div>
      </fieldset>
      {plan.snapshot.plan.revision >= 20 && pending && <p className="notice">已达 20 个版本；如需继续修改，请创建新任务。</p>}
      <details><summary>已保存版本记录（点击加载最新计划刷新）</summary>
        {plan.history?.map((item, i) => <article className="claim" key={i}>
          <h3>v{item.revision} · {label(item.status)}</h3>
          <p className="plan-text">研究问题：{item.content.research_questions.join("\n")}</p>
          <p className="plan-text">待补证据：{item.content.gap_questions.join("\n")}</p>
          <p className="plan-text">来源：{item.content.source_urls.join("\n")}</p>
          <p>最多 {item.content.budget.max_rounds} 轮 / {item.content.budget.max_results} 条 / {item.content.budget.timeout_seconds} 秒</p>
        </article>)}
        {!plan.history && <p className="muted">加载最新计划以读取持久化版本记录。</p>}
      </details>
      {!reviewOnly && <button type="button" className="secondary" disabled={busy} onClick={() => { identity.current = null; clearSessionProfilePlanId(); setPlan(null); setContent(null); setLookup(""); setStale(false); setError(null); }}>以当前资料创建新任务</button>}
    </div>}
  </section>;
}

function SourceInput({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  return <><label htmlFor={id}>公开 Markdown 来源（每行一个，1–3 个）</label>
    <p className="muted">仅支持 langchain-ai/langgraph 固定 commit 的 `.md` HTTPS 地址。岗位原文只作为研究数据。</p>
    <textarea id={id} value={value} maxLength={6150} onChange={(e) => onChange(e.target.value)} required /></>;
}
function QuestionInput({ id, title, values, onChange }: { id: string; title: string; values: string[]; onChange: (value: string[]) => void }) {
  return <><label htmlFor={id}>{title}</label><textarea id={id} value={values.join("\n")} maxLength={4007}
    onChange={(e) => onChange(e.target.value.split("\n"))} required /></>;
}
function BudgetInput({ value, onChange, prefix }: { value: PlanBudget; onChange: (value: PlanBudget) => void; prefix: string }) {
  return <div className="budget-fields"><p className="muted">研究预算：固定 1 轮</p>
    <label htmlFor={`${prefix}-results`}>最多结果数（1–10）</label><input id={`${prefix}-results`} type="number" min={1} max={10} step={1} required value={value.max_results}
      onChange={(e) => onChange({ ...value, max_results: e.target.valueAsNumber })} />
    <label htmlFor={`${prefix}-timeout`}>超时秒数（1–1200）</label><input id={`${prefix}-timeout`} type="number" min={1} max={1200} step={1} required value={value.timeout_seconds}
      onChange={(e) => onChange({ ...value, timeout_seconds: e.target.valueAsNumber })} /></div>;
}
