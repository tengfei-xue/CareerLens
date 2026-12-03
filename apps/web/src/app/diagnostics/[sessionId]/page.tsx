"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { Button } from "../../../components/ui/shadcn/button";
import PageHeader from "../../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import StatusLabel from "../../../components/ui/status";
import { DiagnosticApiError, fetchDiagnostic, fetchDiagnosticResult, reviseDiagnostic, transitionDiagnostic,
  type DiagnosticResult, type DiagnosticSession, type Requirement } from "../../../lib/diagnostic-api";

const positions: Record<string, string> = {
  relevant_practice_claim: "相关实践自述", related_practice_claim: "相关经验自述", learning_only: "仅有学习或接触记录",
  evidence_gap: "材料不足，暂无法判断", requirement_ambiguous: "要求语义不明确", conflicting_evidence: "材料存在冲突",
};
const relations: Record<string, string> = {
  direct_practice_claim: "明确的实践经历", related_practice_claim: "相关实践经历", learning_or_exposure_only: "学习或接触，不代表实践",
  unclear_user_claim: "实践深度不明确", no_relevant_fact: "没有找到相关个人经历", conflicting_facts: "个人经历材料存在冲突",
};
const categories = ["skill", "responsibility", "experience", "domain_knowledge", "constraint", "other"];
const categoryLabels: Record<string, string> = {
  skill: "技能",
  responsibility: "工作职责",
  experience: "经验",
  domain_knowledge: "领域知识",
  constraint: "岗位条件",
  other: "其他",
};
const priorities = ["required", "preferred", "responsibility", "constraint", "unspecified"];
const stateLabels = {
  draft: { label: "待审阅", tone: "amber" },
  reviewed: { label: "已审阅，待确认", tone: "amber" },
  confirmed: { label: "已确认，待执行", tone: "blue" },
  executed: { label: "诊断完成", tone: "green" },
} as const;
const priorityLabels: Record<string, string> = {
  required: "必需",
  preferred: "优先考虑",
  responsibility: "职责要求",
  constraint: "岗位条件",
  unspecified: "未说明",
};

const SECTION = "py-5 border-t border-line [&>h2]:mb-3 [&>h2]:text-16 [&>h2]:font-(--weight-section)";
const SECTION_INTRO = "max-w-[62ch] mb-4 text-13 leading-(--line-prose) text-ink-secondary";
const REQ_META = "flex flex-wrap items-baseline gap-x-4 gap-y-2 text-12 text-ink-muted max-md:gap-x-3 max-md:gap-y-1 [&>strong]:font-mono [&>strong]:text-ink";
const EDIT = "m-0 mt-4 grid min-w-0 gap-3 border-0 p-0";
const CHECK = "flex w-fit cursor-pointer items-center gap-2 text-13 [&>input]:m-0 [&>input]:size-[18px] [&>input]:accent-action";
const UNKNOWN = "border-l-2 border-l-ink-muted pl-3 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const PROSE = "mt-2 max-w-[72ch] text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere] [&:first-child]:mt-0";
const FINDING_BODY = "mt-2 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere] [&:first-child]:mt-0 [&_ul]:mt-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ul]:text-13 [&_ul]:leading-(--line-prose) [&_ul]:text-ink-secondary [&_li_strong]:font-mono [&_li_strong]:font-(--weight-section) [&_li_strong]:text-ink";
const EVIDENCE_LIST = "mt-2 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere] [&:first-child]:mt-0 list-disc pl-5 [&_li_strong]:font-mono [&_li_strong]:font-(--weight-section) [&_li_strong]:text-ink";

export default function DiagnosticSessionPage() {
  const params = useParams<{ sessionId: string }>(); const id = params.sessionId;
  const [session, setSession] = useState<DiagnosticSession | null>(null); const [result, setResult] = useState<DiagnosticResult | null>(null);
  const [edits, setEdits] = useState<Record<string, Partial<Requirement>>>({}); const [busy, setBusy] = useState(false);
  const [error, setError] = useState(""); const [stale, setStale] = useState(false);
  const reload = useCallback(async () => {
    const current = await fetchDiagnostic(id); setSession(current); setEdits({}); setStale(false);
    if (current.state === "executed") setResult(await fetchDiagnosticResult(id)); else setResult(null);
  }, [id]);
  useEffect(() => { void reload().catch(() => setError("无法读取此诊断会话。")); }, [reload]);
  async function perform(action: () => Promise<DiagnosticSession>) {
    if (!session || busy) return; setBusy(true); setError("");
    try { setSession(await action()); setEdits({}); setStale(false); }
    catch (reason) { setError(reason instanceof DiagnosticApiError && reason.status === 409 ? "审阅版本已变化，已停止当前操作。请重新加载后检查最新要求。" : "操作未完成，请检查诊断服务后重试。"); if (reason instanceof DiagnosticApiError && reason.status === 409) setStale(true); }
    finally { setBusy(false); }
  }
  async function saveEdits() {
    if (!session) return;
    const changes: Record<string, object> = {};
    for (const [key, patch] of Object.entries(edits)) {
      const clean: Record<string, unknown> = {};
      if (patch.normalized_text !== undefined) clean.normalized_text = patch.normalized_text;
      if (patch.category !== undefined) clean.category = patch.category;
      if (patch.priority !== undefined) clean.priority = patch.priority;
      if (patch.decision !== undefined) {
        clean.decision = patch.decision;
        if (patch.decision === "excluded") clean.exclusion_reason = patch.exclusion_reason || "用户审阅后排除该项";
        else clean.exclusion_reason = null;
      }
      changes[key] = clean;
    }
    await perform(() => reviseDiagnostic(id, session.review_digest, changes));
  }
  async function transition(action: "reviewed" | "confirmed" | "execute") {
    if (!session) return;
    await perform(async () => {
      const updated = await transitionDiagnostic(id, action, session.review_digest);
      if (action === "execute") setResult(await fetchDiagnosticResult(id));
      return updated;
    });
  }
  if (!session) return <div className="min-w-0 *:min-w-0">{error ? <ErrorNotice title="无法读取此诊断会话" actions={<Button variant="secondary" type="button" onClick={() => { setError(""); void reload().catch(() => setError("无法读取此诊断会话。")); }}>重试</Button>}>请检查诊断服务后重试。</ErrorNotice> : <LoadingRegion label="正在读取诊断会话…" />}</div>;
  const editable = session.state === "draft";
  const dirty = Object.keys(edits).length > 0;
  const forwardAction = !result && editable && session.state === "draft" ? <Button type="button" disabled={busy || stale || dirty || session.review.requirements.length === 0} onClick={() => void transition("reviewed")}>完成审阅</Button>
    : !result && session.state === "reviewed" ? <Button type="button" disabled={busy || stale} onClick={() => void transition("confirmed")}>确认岗位要求</Button>
    : !result && session.state === "confirmed" ? <Button type="button" disabled={busy || stale} onClick={() => void transition("execute")}>执行诊断</Button> : null;
  return <div className="grid min-w-0 max-w-[1080px] gap-6">
    <PageHeader
      eyebrow={<Link className="text-ink-muted no-underline hover:text-action" href="/diagnostics">返回岗位诊断</Link>}
      title={session.snapshot.request.job.title}
      subtitle={`第 ${session.revision} 版 · ${session.review.coverage_note}`}
      actions={<>
        <StatusLabel label={stateLabels[session.state].label} tone={stateLabels[session.state].tone} />
        {stale ? <Button variant="secondary" type="button" disabled={busy} onClick={() => { setError(""); void reload(); }}>重新加载当前版本</Button> : null}
        {forwardAction}
      </>}
    />
    {error ? <p className="m-0 border-l-3 border-l-danger bg-danger-tint px-4 py-3 text-13 text-(--color-notice-danger-ink)" role="alert">{error}</p> : null}
    {!result && <section className={SECTION} aria-labelledby="requirements-heading"><h2 id="requirements-heading">岗位要求</h2>
      <p className={SECTION_INTRO}>逐项核对岗位原文、类别和优先级。你可以修正或排除不相关项，确认后再生成匹配分析。</p>
      {session.review.requirements.map((req) => { const value = { ...req, ...edits[req.requirement_id] };
        return <article className="border-t border-line-quiet py-4" key={req.requirement_id}>
          <div className={REQ_META}><strong>{req.requirement_id}</strong><span>{req.job_evidence.evidence_id} · JD 第 {req.job_evidence.line_start} 行</span><span>{req.extraction_status === "ambiguous" ? "要求含义不明确" : req.extraction_status === "unclassified" ? "未分类" : "已抽取"}</span></div>
          <blockquote className="my-3 border-l-2 border-l-line-strong pl-4 text-13 leading-[1.7] text-ink-secondary [overflow-wrap:anywhere]">{req.job_evidence.quote}</blockquote>
          <fieldset disabled={!editable || busy || stale} className={EDIT}>
            <div className="field"><label htmlFor={req.requirement_id + "-text"}>审阅后的要求</label><textarea id={req.requirement_id + "-text"} maxLength={500} value={value.normalized_text} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], normalized_text: e.target.value } }))} /></div>
            <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1"><div className="field"><label htmlFor={req.requirement_id + "-category"}>类别</label><select id={req.requirement_id + "-category"} value={value.category} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], category: e.target.value } }))}>{categories.map(x => <option key={x} value={x}>{categoryLabels[x]}</option>)}</select></div>
              <div className="field"><label htmlFor={req.requirement_id + "-priority"}>优先级</label><select id={req.requirement_id + "-priority"} value={value.priority} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], priority: e.target.value } }))}>{priorities.map(x => <option key={x} value={x}>{priorityLabels[x]}</option>)}</select></div></div>
            <label className={CHECK}><input type="checkbox" checked={value.decision === "excluded"} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], decision: e.target.checked ? "excluded" : "accepted", exclusion_reason: e.target.checked ? "用户审阅后排除该项" : null } }))} />排除该要求</label>
            {value.extraction_status !== "extracted" && <p className="notice">此项保留语义不确定性：{req.unknowns.join("；")}</p>}
          </fieldset>
        </article>;
      })}
      {session.review.requirements.length === 0 && <p className="notice">没有抽取到可审阅要求，本次尚不能进入诊断执行。</p>}
      {editable && dirty && <div className="mt-4 flex flex-wrap justify-end gap-2"><Button variant="secondary" disabled={busy || stale} onClick={() => void saveEdits()}>保存审阅修改</Button></div>}
    </section>}
    {result && <>
      <section className="border-t border-line pt-6" aria-labelledby="diagnostic-result-heading">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
          <h2 className="m-0 text-16 font-(--weight-section)" id="diagnostic-result-heading">诊断结果</h2>
          <span className="text-12 text-ink-muted">已评估 {result.coverage.assessed} / {result.coverage.accepted} 项已接受要求</span>
        </div>
        <div className="mt-3 grid gap-2 rounded-card border border-line bg-paper px-5 py-4">
          <span className="text-12 font-semibold text-ink-muted">{result.outcome === "complete" ? "覆盖完整" : result.outcome === "partial" ? "部分覆盖" : "无法安全产出诊断"}</span>
          <p className="m-0 max-w-[70ch] text-17 font-(--weight-section) leading-[1.5] text-ink">{result.headline}</p>
        </div>
        {result.limitations.map((item, i) => <p className="m-0 mt-3 max-w-[76ch] border-l-3 border-l-warning bg-warning-tint px-4 py-2.5 text-13 leading-[1.65] text-(--color-notice-warning-ink)" key={i}>{item}</p>)}
        {result.review.requirements.filter(r => r.decision === "accepted").map(req => {
          const assessment = result.assessments.find(a => a.requirement_id === req.requirement_id);
          const finding = result.findings.find(f => f.requirement_id === req.requirement_id);
          const facts = new Map(result.snapshot.request.facts.map(f => [f.fact_id, f]));
          const evidence = new Map(result.personal_evidence.map(e => [e.evidence_id, e.fact_id]));
          return <article className="mt-5 grid gap-3 rounded-card border border-line bg-paper px-5 py-4" id={req.requirement_id} key={req.requirement_id}>
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
              <span className="text-12 text-ink-muted">{req.requirement_id} · {req.job_evidence.evidence_id}</span>
              <span className="rounded-tag bg-neutral-tint px-2 py-1 text-12 font-semibold text-neutral">{positions[finding?.position ?? ""] ?? finding?.position ?? "待确认"}</span>
            </div>
            <h3 className="m-0 text-15 font-(--weight-section) leading-[1.55] text-ink [overflow-wrap:anywhere]">{req.normalized_text}</h3>
            {req.job_evidence.quote.trim() !== req.normalized_text.trim() ? <blockquote className="m-0 border-l-2 border-l-line-strong pl-3 text-12 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]" id={req.job_evidence.evidence_id}>{req.job_evidence.quote}</blockquote> : <span className="hidden" id={req.job_evidence.evidence_id} />}
            {assessment ? <div className="grid gap-2 border-t border-line-quiet pt-3">
              <p className="m-0 text-13 font-(--weight-control) text-ink"><strong>{relations[assessment.relation] ?? assessment.relation}</strong> <span className="ml-1 font-normal text-ink-muted">支持程度 {assessment.support_level}</span></p>
              <p className={PROSE}>{assessment.explanation}</p>
              {assessment.personal_evidence_ids.length ? <ul className={EVIDENCE_LIST}>{assessment.personal_evidence_ids.map(eid => { const fact = facts.get(evidence.get(eid) ?? ""); return <li id={eid} key={eid}><strong>{eid}</strong> · {fact?.statement ?? "个人经历无法读取"}{fact?.evidence_status === "insufficient" && "（自述信息不足）"}</li>; })}</ul> : <p className={UNKNOWN}>暂未找到相关个人经历，这不代表你不具备该能力。</p>}
              {assessment.unknowns.map((u, i) => <p className={UNKNOWN} key={i}>暂无法判断：{u}</p>)}
            </div> : <p className={UNKNOWN}>该岗位要求尚未完成评估。</p>}
            {req.extraction_status !== "extracted" && <p className={UNKNOWN}>要求含义待确认：{req.unknowns.join("；")}</p>}
          </article>;
        })}
      </section>
      <section className={SECTION}><h2>后续行动</h2>{result.actions.length ? <ol className="m-0 grid list-none gap-3 p-0">{result.actions.map((action, index) => <li className="grid gap-2 rounded-card border border-line bg-paper px-5 py-4" key={action.action_id}><h3 className="m-0 flex items-baseline gap-2 text-15 font-(--weight-section) [overflow-wrap:anywhere]"><span className="font-mono text-12 text-ink-muted">{String(index + 1).padStart(2, "0")}</span>{action.title}</h3><p className={PROSE}>{action.action}</p><p className="m-0 max-w-[76ch] text-13 leading-(--line-prose) text-ink-muted">{action.why_now}</p><p className="m-0 flex flex-wrap gap-x-4 gap-y-1 border-t border-line-quiet pt-2 text-12 text-ink-muted"><span>关联要求：{action.target_requirement_ids.map((rid, i) => <span key={rid}>{i > 0 && "、"}<a className="text-action no-underline hover:underline" href={"#" + rid}>{rid}</a></span>)}</span><span>参考经历：{action.basis_evidence_ids.map((eid, i) => <span key={eid}>{i > 0 && "、"}<a className="text-action no-underline hover:underline" href={"#" + eid}>{eid}</a></span>)}</span></p><p className="m-0 text-12 leading-[1.6] text-ink-muted">完成标志：{action.completion_evidence}</p></li>)}</ol> : <p className="m-0 border-l-3 border-l-line-strong bg-surface-row px-4 py-3 text-13 text-ink-secondary">本次分析没有需要新增的行动。{result.no_actions_reason}</p>}</section>
      <details className="disclosure"><summary>查看本次使用的材料</summary><h3>个人经历与技能</h3><ul>{result.snapshot.request.facts.map(f => <li key={f.fact_id}>{f.fact_id} · {f.statement}</li>)}</ul><h3>岗位描述</h3><pre className="plan-text">{result.snapshot.request.job.text}</pre></details>
    </>}
  </div>;
}
