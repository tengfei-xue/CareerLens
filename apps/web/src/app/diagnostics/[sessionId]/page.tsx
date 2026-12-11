"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { Button } from "../../../components/ui/shadcn/button";
import { SelectField, TextAreaField } from "../../../components/ui/form";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import StatusLabel, { type StatusTone } from "../../../components/ui/status";
import { DiagnosticApiError, fetchDiagnostic, fetchDiagnosticResult, reviseDiagnostic, transitionDiagnostic,
  type DiagnosticResult, type DiagnosticSession, type Requirement } from "../../../lib/diagnostic-api";

const positions: Record<string, string> = {
  relevant_practice_claim: "相关实践自述", related_practice_claim: "相关经验自述", learning_only: "仅有学习或接触记录",
  evidence_gap: "材料不足，暂无法判断", requirement_ambiguous: "要求语义不明确", conflicting_evidence: "材料存在冲突",
};
const positionView: Record<string, { label: string; tone: StatusTone }> = {
  relevant_practice_claim: { label: "实践匹配", tone: "green" },
  related_practice_claim: { label: "实践相关", tone: "green" },
  direct_practice_claim: { label: "实践匹配", tone: "green" },
  learning_only: { label: "仅有学习记录", tone: "amber" },
  learning_or_exposure_only: { label: "仅有学习记录", tone: "amber" },
  evidence_gap: { label: "暂无证据", tone: "red" },
  no_relevant_fact: { label: "暂无证据", tone: "red" },
  requirement_ambiguous: { label: "要求不明确", tone: "gray" },
  unclear_user_claim: { label: "需要你确认", tone: "amber" },
  conflicting_evidence: { label: "材料冲突", tone: "red" },
  conflicting_facts: { label: "材料冲突", tone: "red" },
};
const relations: Record<string, string> = {
  direct_practice_claim: "明确的实践经历", related_practice_claim: "相关实践经历", learning_or_exposure_only: "学习或接触，不代表实践",
  unclear_user_claim: "实践深度不明确", no_relevant_fact: "没有找到相关个人经历", conflicting_facts: "个人经历材料存在冲突",
};
const supportLabels: Record<string, string> = {
  absent: "无材料",
  insufficient: "材料不足",
  self_reported: "本人自述",
  conflicting: "材料冲突",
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
  executed: { label: "分析完成", tone: "green" },
} as const;
const priorityLabels: Record<string, string> = {
  required: "必需",
  preferred: "优先考虑",
  responsibility: "职责要求",
  constraint: "岗位条件",
  unspecified: "未说明",
};
const unknownLabels: Record<string, string> = {
  category_and_scope_unclear: "无法判断属于哪类要求，适用范围也不明确",
  requirement_text_exceeds_display_bound_read_original_quote: "要求原文过长，已截断显示，请对照下方原文核对",
  requirement_ambiguous: "这条要求的含义不够明确，需要你确认具体范围",
};
function unknownText(code: string) {
  return unknownLabels[code] ?? "需要你判断这条要求的含义";
}
function plainText(text: string) {
  return text
    .replace(/(req|jd|pf|pe|ev|fact)-\d+「([^」]*)」/g, "「$2」")
    .replace(/(req|jd|pf|pe|ev|fact)-\d+/g, "")
    .replace(/Personal Facts?/gi, "个人经历")
    .replace(/Requirements?/g, "岗位要求")
    .replace(/Unknown/g, "待确认")
    .replace(/requirement_ambiguous/g, "含义待确认")
    .replace(/category_and_scope_unclear/g, "类别与范围不明确")
    .replace(/unclear_user_claim/g, "实践深度不明确")
    .replace(/no_relevant_fact/g, "没有找到相关个人经历")
    .replace(/conflicting_facts/g, "个人经历材料存在冲突")
    .replace(/evidence_gap/g, "材料不足")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/([\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])[ \t]+([\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])/g, "$1$2")
    .trim();
}
const ITEM = "min-w-0 border-t border-line-quiet py-4 first:border-t-0 first:pt-4";
const ITEM_HEAD = "flex flex-wrap items-start justify-between gap-x-4 gap-y-2";
const QUOTE = "my-3 border-l-2 border-l-line-strong pl-4 text-13 leading-[1.7] text-ink-secondary [overflow-wrap:anywhere]";
const TRACE = "m-0 max-w-[72ch] text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]";
const PROSE = "m-0 max-w-[72ch] text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const UNKNOWN = "m-0 border-l-2 border-l-ink-muted pl-3 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const EVIDENCE_LIST = "m-0 mt-2 list-disc pl-5 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const EDIT = "m-0 grid min-w-0 gap-3 border-0 p-0 pt-3";
const CHECK = "flex w-fit cursor-pointer items-center gap-2 text-13 [&>input]:m-0 [&>input]:size-[18px] [&>input]:accent-action";
const DISCLOSURE = "[&>summary]:w-fit [&>summary]:text-ink-muted [&>summary]:text-12 [&>summary]:cursor-pointer [&>summary:hover]:text-ink open:[&>summary]:mb-3 max-md:[&>summary]:min-h-(--touch-min) max-md:[&>summary]:inline-flex max-md:[&>summary]:items-center";
const NOTICE = "block my-4 py-3 px-4 rounded-control bg-surface-row text-ink-secondary text-13 leading-normal";
const PLAN_TEXT = "m-0 p-3 max-h-[320px] overflow-auto border border-line-quiet rounded-control bg-surface-row text-ink-secondary font-ui text-12 leading-[1.65] whitespace-pre-wrap";

export default function DiagnosticSessionPage() {
  const params = useParams<{ sessionId: string }>(); const id = params.sessionId;
  const [session, setSession] = useState<DiagnosticSession | null>(null); const [result, setResult] = useState<DiagnosticResult | null>(null);
  const [edits, setEdits] = useState<Record<string, Partial<Requirement>>>({}); const [busy, setBusy] = useState(false);
  const [error, setError] = useState(""); const [stale, setStale] = useState(false);
  const reload = useCallback(async () => {
    const current = await fetchDiagnostic(id); setSession(current); setEdits({}); setStale(false);
    if (current.state === "executed") setResult(await fetchDiagnosticResult(id)); else setResult(null);
  }, [id]);
  useEffect(() => { void reload().catch(() => setError("这条分析记录没有打开，可能已被删除。")); }, [reload]);
  async function perform(action: () => Promise<DiagnosticSession>) {
    if (!session || busy) return; setBusy(true); setError("");
    try { setSession(await action()); setEdits({}); setStale(false); }
    catch (reason) { setError(reason instanceof DiagnosticApiError && reason.status === 409 ? "审阅版本已变化，已停止当前操作。请重新加载后检查最新要求。" : "操作未完成，请检查岗位分析服务后重试。"); if (reason instanceof DiagnosticApiError && reason.status === 409) setStale(true); }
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
  if (!session) return <div className="flex min-w-0 flex-1 flex-col gap-5 *:min-w-0"><PageHeader title="岗位分析" />
    {error ? <ErrorNotice title="这条记录打不开" actions={<Button variant="secondary" type="button" onClick={() => { setError(""); void reload().catch(() => setError("这条分析记录没有打开，可能已被删除。")); }}>重新读取</Button>}>{error}</ErrorNotice> : <LoadingRegion label="正在读取分析记录…" />}</div>;
  const editable = session.state === "draft";
  const dirty = Object.keys(edits).length > 0;
  const forwardAction = !result && editable && session.state === "draft" ? <Button type="button" disabled={busy || stale || dirty || session.review.requirements.length === 0} onClick={() => void transition("reviewed")}>完成审阅</Button>
    : !result && session.state === "reviewed" ? <Button type="button" disabled={busy || stale} onClick={() => void transition("confirmed")}>确认岗位要求</Button>
    : !result && session.state === "confirmed" ? <Button type="button" disabled={busy || stale} onClick={() => void transition("execute")}>开始分析</Button> : null;
  const facts = new Map((result?.snapshot.request.facts ?? []).map(f => [f.fact_id, f]));
  const evidence = new Map((result?.personal_evidence ?? []).map(e => [e.evidence_id, e.fact_id]));
  return <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
    <PageHeader
      eyebrow={<Link className="text-ink-muted no-underline hover:text-action" href="/diagnostics">返回岗位分析</Link>}
      title={session.snapshot.request.job.title}
      stats={[{ label: "抽取情况", value: `已识别 ${session.review.requirements.length} 条岗位要求，逐条可核对原文位置` }]}
      actions={<>
        <StatusLabel label={stateLabels[session.state].label} tone={stateLabels[session.state].tone} />
        {stale ? <Button variant="secondary" type="button" disabled={busy} onClick={() => { setError(""); void reload(); }}>重新加载当前版本</Button> : null}
        {forwardAction}
      </>} />
    {error ? <ErrorNotice title="操作未完成">{error}</ErrorNotice> : null}
    {!result && <Panel title="岗位要求" caption="逐项核对岗位原文、类别和优先级。可修正或排除不相关项，确认后生成分析。" bodyFull>
      {session.review.requirements.map((req) => { const value = { ...req, ...edits[req.requirement_id] };
        return <article className={ITEM} id={req.requirement_id} key={req.requirement_id}>
          <div className={ITEM_HEAD}>
            <h3 className="m-0 text-14 font-normal leading-[1.65] text-ink [overflow-wrap:anywhere]">{value.normalized_text}</h3>
            {req.extraction_status !== "extracted" ? <StatusLabel label={req.extraction_status === "ambiguous" ? "含义不明确" : "待分类"} tone="amber" /> : null}
          </div>
          {req.job_evidence.quote.trim() !== value.normalized_text.trim() ? <blockquote className={QUOTE}>{req.job_evidence.quote}</blockquote> : null}
          <details className={"mt-4 " + DISCLOSURE}>
            <summary>定位信息</summary>
            <p className={TRACE}>来自岗位原文第 {req.job_evidence.line_start} 行 · 条目编号 <span className="font-mono">{req.requirement_id}</span></p>
          </details>
          <details className={"mt-2 " + DISCLOSURE}>
            <summary>修改此项</summary>
          <fieldset disabled={!editable || busy || stale} className={EDIT}>
            <TextAreaField id={req.requirement_id + "-text"} label="审阅后的要求" maxLength={500} value={value.normalized_text} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], normalized_text: e.target.value } }))} />
            <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1"><SelectField id={req.requirement_id + "-category"} label="类别" value={value.category} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], category: e.target.value } }))}>{categories.map(x => <option key={x} value={x}>{categoryLabels[x]}</option>)}</SelectField>
              <SelectField id={req.requirement_id + "-priority"} label="优先级" value={value.priority} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], priority: e.target.value } }))}>{priorities.map(x => <option key={x} value={x}>{priorityLabels[x]}</option>)}</SelectField></div>
            <label className={CHECK}><input type="checkbox" checked={value.decision === "excluded"} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], decision: e.target.checked ? "excluded" : "accepted", exclusion_reason: e.target.checked ? "用户审阅后排除该项" : null } }))} />排除该要求</label>
            {value.extraction_status !== "extracted" && <p className={NOTICE}>此项保留语义不确定性：{req.unknowns.map(unknownText).join("；")}</p>}
          </fieldset>
          </details>
        </article>;
      })}
      {session.review.requirements.length === 0 && <p className={NOTICE}>没有抽取到可审阅要求，本次尚不能进入分析执行。</p>}
      {editable && dirty && <div className="mt-5 flex flex-wrap justify-end gap-2"><Button variant="secondary" disabled={busy || stale} onClick={() => void saveEdits()}>保存审阅修改</Button></div>}
    </Panel>}
    {result && <>
      <div className="min-w-0">
        <StatusLabel label={result.outcome === "complete" ? "覆盖完整" : result.outcome === "partial" ? "部分覆盖" : "无法安全完成分析"} tone={result.outcome === "complete" ? "green" : result.outcome === "partial" ? "amber" : "red"} />
        <p className="m-0 mt-2 max-w-[70ch] text-17 font-(--weight-section) leading-[1.5] text-ink [overflow-wrap:anywhere]">{plainText(result.headline)}</p>
        <p className="m-0 mt-1.5 text-12 leading-[1.6] text-ink-muted">已评估 {result.coverage.assessed} / {result.coverage.accepted} 项已接受要求</p>
        {result.limitations.length ? <div className="mt-4">
          <p className="m-0 text-12 font-(--weight-control) text-ink">限制与不确定</p>
          <div className="mt-2 overflow-hidden rounded-control bg-warning-tint">{result.limitations.map((item, i) => <p className="m-0 px-4 py-2.5 text-13 leading-[1.65] text-(--color-notice-warning-ink)" key={i}>{plainText(item)}</p>)}</div>
        </div> : null}
      </div>
      <Panel title="逐项核对" caption="按已接受的岗位要求逐项给出判断与依据。" bodyFull>
        {result.review.requirements.filter(r => r.decision === "accepted").map(req => {
          const assessment = result.assessments.find(a => a.requirement_id === req.requirement_id);
          const finding = result.findings.find(f => f.requirement_id === req.requirement_id);
          const position = positionView[assessment?.relation ?? ""] ?? positionView[finding?.position ?? ""] ?? { label: positions[finding?.position ?? ""] ?? finding?.position ?? "待确认", tone: "gray" as StatusTone };
          return <article className={ITEM} id={req.requirement_id} key={req.requirement_id}>
            <div className={ITEM_HEAD}>
              <h3 className="m-0 text-15 font-(--weight-section) leading-[1.5] text-ink [overflow-wrap:anywhere]">{req.normalized_text}</h3>
              <StatusLabel label={position.label} tone={position.tone} />
            </div>
            {req.job_evidence.quote.trim() !== req.normalized_text.trim() ? <blockquote className="m-0 mt-3 border-l-2 border-l-line-strong pl-3 text-12 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]" id={req.job_evidence.evidence_id}>{req.job_evidence.quote}</blockquote> : <span className="hidden" id={req.job_evidence.evidence_id} />}
            <details className={"mt-4 " + DISCLOSURE}>
              <summary>定位信息</summary>
              <p className={TRACE}>来自岗位原文第 {req.job_evidence.line_start} 行 · 条目编号 <span className="font-mono">{req.requirement_id}</span></p>
            </details>
            {assessment ? <div className="mt-3 grid gap-1.5">
              <p className="m-0 flex flex-wrap items-baseline gap-x-3 text-13 text-ink">
                <strong className="font-(--weight-control)">{relations[assessment.relation] ?? assessment.relation}</strong>
                <span className="text-12 text-ink-muted">支持程度 {supportLabels[assessment.support_level] ?? assessment.support_level}</span>
              </p>
              <p className={PROSE}>{plainText(assessment.explanation)}</p>
              {assessment.personal_evidence_ids.length ? <ul className={EVIDENCE_LIST}>{assessment.personal_evidence_ids.map(eid => { const fact = facts.get(evidence.get(eid) ?? ""); return <li id={eid} key={eid}>{fact?.statement ?? "个人经历无法读取"}{fact?.evidence_status === "insufficient" && "（自述信息不足）"}</li>; })}</ul> : null}
              {assessment.unknowns.length ? <details className={"mt-1 " + DISCLOSURE}>
                <summary>待确认的 {assessment.unknowns.length} 处</summary>
                <ul className="m-0 mt-2 grid list-disc gap-1 pl-5 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">
                  {assessment.unknowns.map((u, i) => <li key={i}>{unknownLabels[u] ?? plainText(u)}</li>)}
                </ul>
              </details> : null}
            </div> : <p className={UNKNOWN}>该岗位要求尚未完成评估。</p>}
            {req.extraction_status !== "extracted" && req.unknowns.length ? <p className="m-0 mt-2 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">要求含义待确认：{req.unknowns.map(unknownText).join("；")}</p> : null}
          </article>;
        })}
      </Panel>
      <Panel title="后续行动" caption="按当前结论给出的下一步，确认后再执行。" bodyFull>
        {result.actions.length ? <ol className="m-0 grid list-none gap-0 p-0">{result.actions.map((action, index) => <li className={ITEM} key={action.action_id}>
          <h3 className="m-0 flex items-baseline gap-2 text-15 font-(--weight-section) [overflow-wrap:anywhere]"><span className="font-mono text-12 text-ink-muted">{String(index + 1).padStart(2, "0")}</span>{(() => { const title = plainText(action.title); if (!/^澄清.{0,4}的要求范围$/.test(title)) return title; const target = result.review.requirements.find((item) => item.requirement_id === action.target_requirement_ids[0]); return target ? `澄清「${target.normalized_text}」的要求范围` : title; })()}</h3>
          <p className={PROSE}>{plainText(action.action)}</p>
          <p className="m-0 max-w-[76ch] text-13 leading-(--line-prose) text-ink-muted">{plainText(action.why_now)}</p>
          <p className="m-0 mt-3 flex flex-wrap gap-x-4 gap-y-1 text-12 text-ink-muted"><span>关联要求：{action.target_requirement_ids.map((rid, i) => { const target = result.review.requirements.find((item) => item.requirement_id === rid); const label = target ? (target.normalized_text.length > 18 ? target.normalized_text.slice(0, 18) + "…" : target.normalized_text) : rid; return <span key={rid}>{i > 0 && "、"}<a className="text-action no-underline hover:underline" href={"#" + rid}>{label}</a></span>; })}</span>{action.basis_evidence_ids.some(eid => facts.get(evidence.get(eid) ?? "")) ? <span>参考经历：{action.basis_evidence_ids.map(eid => ({ eid, fact: facts.get(evidence.get(eid) ?? "") })).filter((item): item is { eid: string; fact: NonNullable<typeof item.fact> } => Boolean(item.fact)).map((item, i) => { const label = item.fact.statement.length > 18 ? item.fact.statement.slice(0, 18) + "…" : item.fact.statement; return <span key={item.eid}>{i > 0 && "、"}<a className="text-action no-underline hover:underline" href={"#" + item.eid}>{label}</a></span>; })}</span> : null}</p>
          <p className="m-0 text-12 leading-[1.6] text-ink-muted">完成标志：{plainText(action.completion_evidence)}</p>
        </li>)}</ol> : <p className={"m-0 " + NOTICE}>本次分析没有需要新增的行动。{result.no_actions_reason}</p>}
      </Panel>
      <details className={"mt-4 " + DISCLOSURE}>
        <summary>查看本次使用的材料、版本与摘要</summary>
        <h3>版本与摘要</h3>
        <dl className="m-0 grid gap-x-8 gap-y-2 text-12">
          <div className="flex flex-wrap items-baseline gap-x-2"><dt className="font-(--weight-control) text-ink">修订版本</dt><dd className="m-0 tabular-nums text-ink-muted">第 {session.revision} 版</dd></div>
          <div className="flex flex-wrap items-baseline gap-x-2"><dt className="font-(--weight-control) text-ink">快照摘要</dt><dd className="m-0 font-mono text-ink-muted [overflow-wrap:anywhere]">{session.snapshot.snapshot_digest}</dd></div>
          <div className="flex flex-wrap items-baseline gap-x-2"><dt className="font-(--weight-control) text-ink">审阅摘要</dt><dd className="m-0 font-mono text-ink-muted [overflow-wrap:anywhere]">{session.review_digest}</dd></div>
        </dl>
        <h3>个人经历与技能</h3>
        <ul>{result.snapshot.request.facts.map(f => <li key={f.fact_id}>{f.statement}</li>)}</ul>
        <h3>岗位描述</h3>
        <pre className={PLAN_TEXT}>{result.snapshot.request.job.text}</pre>
      </details>
    </>}
  </div>;
}
