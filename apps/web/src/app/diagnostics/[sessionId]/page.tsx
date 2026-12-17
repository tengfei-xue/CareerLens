"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { Button } from "../../../components/ui/shadcn/button";
import { SelectField, TextAreaField } from "../../../components/ui/form";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import StatusLabel, { type StatusTone } from "../../../components/ui/status";
import { DiagnosticApiError, fetchDiagnostic, fetchDiagnosticResult, reviseDiagnostic, transitionDiagnostic,
  type DiagnosticResult, type DiagnosticSession, type Requirement } from "../../../lib/diagnostic-api";
import { diagnosticOutcomeLabel, evidenceAnchorHref, preparationHref, remainingTransitions, requirementMetaLabel, reviewChanges } from "../../../lib/diagnostic-advance";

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
  /* 「暂无证据」说的是材料没写到，不是用户不满足；正文也明确写了不能据此判断能力。
     红色在本产品里只留给失败和冲突，这里用中性色，否则和文案自相矛盾。 */
  evidence_gap: { label: "暂无证据", tone: "gray" },
  no_relevant_fact: { label: "暂无证据", tone: "gray" },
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
  draft: { label: "正在整理", tone: "amber" },
  reviewed: { label: "已整理，待你确认", tone: "amber" },
  /* 蓝色只表示"可以点"；这个状态标签点不动，用灰色。 */
  confirmed: { label: "已确认，可以开始", tone: "gray" },
  executed: { label: "分析完成", tone: "green" },
} as const;
const progressLabel = {
  reviewed: "正在提交审阅…",
  confirmed: "正在确认要求…",
  execute: "正在分析差距…",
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
/* 岗位原文常带「1. 」「2、」这类列表编号，而审阅后的要求不带。
   只按逐字比较时两者永远不相等，于是同一句话会在标题下再排一遍。 */
function sameRequirement(quote: string, normalized: string) {
  const strip = (value: string) => value.replace(/^\s*\d+\s*[.、)）]\s*/, "").replace(/\s+/g, "");
  return strip(quote) === strip(normalized);
}
const ITEM = "min-w-0 border-t border-line-quiet py-4 first:border-t-0 first:pt-4";
const ITEM_HEAD = "flex flex-wrap items-start justify-between gap-x-4 gap-y-2";
const QUOTE = "my-3 border-l-2 border-l-line-strong pl-4 text-13 leading-[1.7] text-ink-secondary [overflow-wrap:anywhere]";
const PROSE = "m-0 max-w-[72ch] text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const UNKNOWN = "m-0 border-l-2 border-l-ink-muted pl-3 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const EVIDENCE_LIST = "m-0 mt-2 list-disc pl-5 text-13 leading-(--line-prose) text-ink-secondary [overflow-wrap:anywhere]";
const EDIT = "m-0 grid min-w-0 gap-3 border-0 p-0 pt-3";
const CHECK = "flex w-fit cursor-pointer items-center gap-2 text-13 [&>input]:m-0 [&>input]:size-[18px] [&>input]:accent-action";
/* 折叠开关是可点控件，用强调色；旁边的说明文字才用灰色。
   点击区不能只有一行文字的高度（实测 20px）：桌面端也要有 28px。 */
const DISCLOSURE = "[&>summary]:inline-flex [&>summary]:min-h-7 [&>summary]:w-fit [&>summary]:items-center [&>summary]:text-action-text [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:cursor-pointer [&>summary:hover]:text-action-hover open:[&>summary]:mb-3 max-md:[&>summary]:min-h-(--touch-min)";
const NOTICE = "block my-4 py-3 px-4 rounded-control bg-surface-row text-ink-secondary text-13 leading-normal";
const PLAN_TEXT = "m-0 p-3 max-h-[320px] overflow-auto border border-line-quiet rounded-control bg-surface-row text-ink-secondary font-ui text-12 leading-[1.65] whitespace-pre-wrap";

/* 这段经历在页面上没有对应位置时就不能做成链接：蓝色在本产品里只表示「可以点」，
   一个点了不动的蓝字比不显示链接更糟。 */
function EvidenceRef({ href, label }: { href: string | null; label: string }) {
  return href
    ? <a className="text-action-text no-underline hover:underline" href={href}>{label}</a>
    : <span className="text-ink-secondary">{label}</span>;
}

export default function DiagnosticSessionPage() {
  const params = useParams<{ sessionId: string }>(); const id = params.sessionId;
  const [session, setSession] = useState<DiagnosticSession | null>(null); const [result, setResult] = useState<DiagnosticResult | null>(null);
  const [edits, setEdits] = useState<Record<string, Partial<Requirement>>>({}); const [busy, setBusy] = useState(false);
  const [error, setError] = useState(""); const [stale, setStale] = useState(false);
  const [progress, setProgress] = useState("");
  // 发起这次分析的已保存岗位；老记录没有这个来源，去准备时回到岗位选择。
  const [diagnosticRoleId, setDiagnosticRoleId] = useState<string | null>(null);
  useEffect(() => {
    try { setDiagnosticRoleId(window.sessionStorage.getItem("careerlens:diagnostic-role:" + id)); } catch { setDiagnosticRoleId(null); }
  }, [id]);
  const reload = useCallback(async () => {
    const current = await fetchDiagnostic(id); setSession(current); setEdits({}); setStale(false);
    if (current.state === "executed") setResult(await fetchDiagnosticResult(id)); else setResult(null);
  }, [id]);
  useEffect(() => { void reload().catch(() => setError("这条分析记录没有打开，可能已被删除。")); }, [reload]);
  async function perform(action: () => Promise<DiagnosticSession>) {
    if (!session || busy) return; setBusy(true); setError(""); setProgress("");
    try { setSession(await action()); setEdits({}); setStale(false); }
    catch (reason) { setError(reason instanceof DiagnosticApiError && reason.status === 409 ? "审阅版本已变化，已停止当前操作。请重新加载后检查最新要求。" : "操作未完成，请检查岗位分析服务后重试。"); if (reason instanceof DiagnosticApiError && reason.status === 409) setStale(true); }
    finally { setBusy(false); }
  }
  async function saveEdits() {
    if (!session) return;
    await perform(() => reviseDiagnostic(id, session.review_digest, reviewChanges(edits)));
  }
  /* 审阅、确认、执行之间页面内容完全一样，用户不该为同一份内容点三次。
     一次点击把剩下的状态迁移按顺序做完，中间任何一步失败都停在失败的那一步，
     已完成的迁移保留在后端，用户点「继续分析」即可从断点接着走。 */
  async function advance() {
    if (!session) return;
    const pending = remainingTransitions(session.state);
    if (!pending.length) return;
    await perform(async () => {
      let digest = session.review_digest;
      let updated = session;
      for (const action of pending) {
        setProgress(progressLabel[action]);
        updated = await transitionDiagnostic(id, action, digest);
        digest = updated.review_digest;
      }
      setProgress("");
      setResult(await fetchDiagnosticResult(id));
      return updated;
    });
  }
  if (!session) return <div className="flex min-w-0 flex-1 flex-col gap-5 *:min-w-0"><PageHeader title="岗位分析" />
    {error ? <ErrorNotice title="这条记录打不开" actions={<Button variant="secondary" type="button" onClick={() => { setError(""); void reload().catch(() => setError("这条分析记录没有打开，可能已被删除。")); }}>重新读取</Button>}>{error}</ErrorNotice> : <LoadingRegion label="正在读取分析记录…" />}</div>;
  const editable = session.state === "draft";
  const dirty = Object.keys(edits).length > 0;
  const forwardAction = !result && session.state !== "executed" && session.review.requirements.length > 0
    ? <Button type="button" disabled={busy || stale || dirty} onClick={() => void advance()}>
        {busy ? (progress || "正在分析…") : session.state === "draft" ? "确认要求并开始分析" : "继续分析"}
      </Button>
    : null;
  /* 拿到分析结果后，页面此前没有任何下一步。现在给出这条路：按这份差距去准备，
     或者先把缺失的经历补上。 */
  const resultActions = result ? <>
    {/* 这次分析是从哪个已保存岗位发起的，去准备时直接带上，用户不必再选一次岗位。 */}
    <Button asChild><Link href={preparationHref(diagnosticRoleId)}>按这份分析开始准备</Link></Button>
    <Button variant="secondary" asChild><Link href="/memory">补充我的经历</Link></Button>
  </> : null;
  const facts = new Map((result?.snapshot.request.facts ?? []).map(f => [f.fact_id, f]));
  const evidence = new Map((result?.personal_evidence ?? []).map(e => [e.evidence_id, e.fact_id]));
  return <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
    <PageHeader
      title={session.snapshot.request.job.title}
      stats={result
        ? [{ label: "已评估", value: result.coverage.assessed, hint: `/ ${result.coverage.accepted} 项要求` }]
        : [{ label: editable ? "待确认" : "已确认", value: session.review.requirements.length, hint: "项要求" }]}
      actions={<>
        <StatusLabel label={busy && progress ? progress : stateLabels[session.state].label}
          tone={busy && progress ? "blue" : stateLabels[session.state].tone} />
        {stale ? <Button variant="secondary" type="button" disabled={busy} onClick={() => { setError(""); void reload(); }}>重新加载当前版本</Button> : null}
        {forwardAction}
        {resultActions}
      </>} />
    {error ? <ErrorNotice title="操作未完成">{error}</ErrorNotice> : null}
    {!result && <Panel title="岗位要求" bodyFull>
      {session.review.requirements.map((req) => { const value = { ...req, ...edits[req.requirement_id] };
        return <article className={ITEM} id={req.requirement_id} key={req.requirement_id}>
          <div className={ITEM_HEAD}>
            <span className="m-0 text-14 font-normal leading-[1.65] text-ink [overflow-wrap:anywhere]">{value.normalized_text}</span>
            {req.extraction_status !== "extracted" ? <StatusLabel label={req.extraction_status === "ambiguous" ? "含义不明确" : "待分类"} tone="amber" /> : null}
          </div>
          {sameRequirement(req.job_evidence.quote, value.normalized_text) ? null : <blockquote className={QUOTE}>{req.job_evidence.quote}</blockquote>}
          {/* 已确认的记录不能再改：原来这里仍留着一个蓝色可点的「修改此项」，
              展开后全是禁用控件，也没有任何说明。不可改时直接换成只读的分类信息，
              不给一个点了没用的入口。 */}
          {editable ? <details className={"mt-3 " + DISCLOSURE}>
            <summary>修改此项</summary>
          <fieldset disabled={busy || stale} className={EDIT}>
            <TextAreaField id={req.requirement_id + "-text"} label="审阅后的要求" maxLength={500} value={value.normalized_text} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], normalized_text: e.target.value } }))} />
            <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1"><SelectField id={req.requirement_id + "-category"} label="类别" value={value.category} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], category: e.target.value } }))}>{categories.map(x => <option key={x} value={x}>{categoryLabels[x]}</option>)}</SelectField>
              <SelectField id={req.requirement_id + "-priority"} label="优先级" value={value.priority} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], priority: e.target.value } }))}>{priorities.map(x => <option key={x} value={x}>{priorityLabels[x]}</option>)}</SelectField></div>
            <label className={CHECK}><input type="checkbox" checked={value.decision === "excluded"} onChange={e => setEdits(v => ({ ...v, [req.requirement_id]: { ...v[req.requirement_id], decision: e.target.checked ? "excluded" : "accepted", exclusion_reason: e.target.checked ? "用户审阅后排除该项" : null } }))} />排除该要求</label>
            {value.extraction_status !== "extracted" && <p className={NOTICE}>这条要求的含义尚未完全明确，确认后仍会保留此标记。{req.unknowns.map(unknownText).join("；")}</p>}
          </fieldset>
          </details> : (() => {
            const meta = value.decision === "excluded" ? "已排除，不参与分析" : requirementMetaLabel(value.category, value.priority);
            return meta ? <p className="m-0 mt-2 text-12 leading-[1.5] text-ink-muted">{meta}</p> : null;
          })()}
        </article>;
      })}
      {session.review.requirements.length === 0 && <p className={NOTICE}>没有抽取到可审阅要求，本次尚不能进入分析执行。</p>}
      {editable && dirty && <div className="mt-5 flex flex-wrap justify-end gap-2"><Button variant="secondary" disabled={busy || stale} onClick={() => void saveEdits()}>保存审阅修改</Button></div>}
    </Panel>}
    {result && <>
      <div className="min-w-0">
        <StatusLabel label={diagnosticOutcomeLabel(result.outcome, result.coverage.unassessed)} tone={result.outcome === "complete" ? "green" : result.outcome === "partial" ? "amber" : "red"} />
        <p className="m-0 mt-2 max-w-[70ch] text-17 font-(--weight-section) leading-[1.5] text-ink [overflow-wrap:anywhere]">{plainText(result.headline)}</p>
        {/* 页头 stats 已给出同一组「已评估 8 / 8 项要求」，这里再写一遍只是把
            结论下方的数字重复成第二行；结论由上面的粗体句承担，这行去掉。 */}
        {result.limitations.length ? <div className="mt-4">
          <p className="m-0 text-12 font-(--weight-control) text-ink">限制与不确定</p>
          <div className="mt-2 overflow-hidden rounded-control bg-warning-tint">{result.limitations.map((item, i) => <p className="m-0 px-4 py-2.5 text-13 leading-[1.65] text-(--color-notice-warning-ink)" key={i}>{plainText(item)}</p>)}</div>
        </div> : null}
      </div>
      <Panel title="逐项核对" bodyFull>
        {result.review.requirements.filter(r => r.decision === "accepted").map(req => {
          const assessment = result.assessments.find(a => a.requirement_id === req.requirement_id);
          const finding = result.findings.find(f => f.requirement_id === req.requirement_id);
          const position = positionView[assessment?.relation ?? ""] ?? positionView[finding?.position ?? ""] ?? { label: positions[finding?.position ?? ""] ?? finding?.position ?? "待确认", tone: "gray" as StatusTone };
          return <article className={ITEM} id={req.requirement_id} key={req.requirement_id}>
            <div className={ITEM_HEAD}>
              <span className="m-0 text-15 font-(--weight-section) leading-[1.5] text-ink [overflow-wrap:anywhere]">{req.normalized_text}</span>
              <StatusLabel label={position.label} tone={position.tone} />
            </div>
            {sameRequirement(req.job_evidence.quote, req.normalized_text) ? <span className="hidden" id={req.job_evidence.evidence_id} /> : <blockquote className="m-0 mt-3 border-l-2 border-l-line-strong pl-3 text-12 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]" id={req.job_evidence.evidence_id}>{req.job_evidence.quote}</blockquote>}
            {assessment ? <div className="mt-3 grid gap-1.5">
              <p className="m-0 flex flex-wrap items-baseline gap-x-3 text-13 text-ink">
                <strong className="font-(--weight-control)">{relations[assessment.relation] ?? assessment.relation}</strong>
                {/* 「材料不足」「无材料」是现有材料能支持到什么程度，不是用户的能力水平，
                    原先写作「支持程度 材料不足」读起来像在说人不够。 */}
                <span className="text-12 text-ink-muted">现有材料 {supportLabels[assessment.support_level] ?? assessment.support_level}</span>
              </p>
              <p className={PROSE}>{plainText(assessment.explanation)}</p>
              {assessment.personal_evidence_ids.length ? <ul className={EVIDENCE_LIST}>{assessment.personal_evidence_ids.map(eid => { const fact = facts.get(evidence.get(eid) ?? ""); return <li key={eid}>{fact?.statement ?? "个人经历无法读取"}{fact?.evidence_status === "insufficient" && "（自述信息不足）"}</li>; })}</ul> : null}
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
      <Panel title="后续行动" bodyFull>
        {result.actions.length ? <ol className="m-0 grid list-none gap-0 p-0">{result.actions.map((action, index) => <li className={ITEM} key={action.action_id}>
          <span className="m-0 flex items-baseline gap-2 text-15 font-(--weight-section) [overflow-wrap:anywhere]"><span className="font-mono text-12 text-ink-muted">{String(index + 1).padStart(2, "0")}</span>{(() => { const title = plainText(action.title); if (!/^澄清.{0,4}的要求范围$/.test(title)) return title; const target = result.review.requirements.find((item) => item.requirement_id === action.target_requirement_ids[0]); return target ? `澄清「${target.normalized_text}」的要求范围` : title; })()}</span>
          <p className={PROSE}>{plainText(action.action)}</p>
          <p className="m-0 max-w-[76ch] text-13 leading-(--line-prose) text-ink-muted">{plainText(action.why_now)}</p>
          <p className="m-0 mt-3 flex flex-wrap gap-x-4 gap-y-1 text-12 text-ink-muted"><span>关联要求：{action.target_requirement_ids.map((rid, i) => { const target = result.review.requirements.find((item) => item.requirement_id === rid); const label = target ? (target.normalized_text.length > 18 ? target.normalized_text.slice(0, 18) + "…" : target.normalized_text) : rid; return <span key={rid}>{i > 0 && "、"}<a className="text-action-text no-underline hover:underline" href={"#" + rid}>{label}</a></span>; })}</span>{action.basis_evidence_ids.some(eid => facts.get(evidence.get(eid) ?? "")) ? <span>参考经历：{action.basis_evidence_ids.map(eid => ({ eid, fact: facts.get(evidence.get(eid) ?? ""), href: evidenceAnchorHref(action.target_requirement_ids, eid, result.assessments) })).filter((item): item is { eid: string; fact: NonNullable<typeof item.fact>; href: string | null } => Boolean(item.fact)).map((item, i) => { const label = item.fact.statement.length > 18 ? item.fact.statement.slice(0, 18) + "…" : item.fact.statement; return <span key={item.eid}>{i > 0 && "、"}<EvidenceRef href={item.href} label={label} /></span>; })}</span> : null}</p>
          <p className="m-0 text-12 leading-[1.6] text-ink-muted">完成标志：{plainText(action.completion_evidence)}</p>
        </li>)}</ol> : <p className={"m-0 " + NOTICE}>本次分析没有需要新增的行动。{result.no_actions_reason}</p>}
      </Panel>
      {/* 这段展开后原先直接摊在灰色画布上：没有区域边界，和上面的白面板不是一层；
          两个小标题与正文粘在一起，经历列表也没有列表样式。 */}
      <details className={"mt-4 " + DISCLOSURE}>
        <summary>查看本次使用的材料</summary>
        <div className="mt-3 rounded-card bg-paper p-6 max-md:p-5 [&>*]:min-w-0">
          <h3 className="m-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">个人经历与技能</h3>
          <ul className="m-0 mt-2 grid list-disc gap-1.5 pl-5 text-13 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]">{result.snapshot.request.facts.map(f => <li key={f.fact_id}>{f.statement}</li>)}</ul>
          <h3 className="m-0 mt-6 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">岗位描述</h3>
          <pre className={PLAN_TEXT}>{result.snapshot.request.job.text}</pre>
        </div>
      </details>
    </>}
  </div>;
}
