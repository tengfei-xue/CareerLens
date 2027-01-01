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
import { diagnosticConclusion, diagnosticOutcomeLabel, evidenceAnchorHref, groupActions, groupAssessments, preparationHref,
  remainingTransitions, requirementMetaLabel, requirementsWithoutAction, reviewChanges, reviewCounts, uniqueUnknowns } from "../../../lib/diagnostic-advance";
import { readableError } from "../../../lib/readable-error";

/* 同一类行动在页面上只有一个名字，不逐条重复要求原文。 */
const ACTION_GROUP_LABEL: Record<string, string> = {
  clarify_requirement: "先向招聘方确认要求",
  practice_targeted_skill: "补一个可展示的实践",
  collect_personal_evidence: "补充相关经历",
};
/* 链接文字只保留前 18 字，完整内容在跳转后的目标处。 */
function shortLabel(text: string, limit = 18) {
  return text.length > limit ? text.slice(0, limit) + "…" : text;
}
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
  user_reworded_requirement_scope_needs_clarification: "你修改了这条要求的文字，它的范围需要重新确认",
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
/* 折叠开关本身用全局的 .disclosure（强调色 + 右侧箭头 + 28px 点击区）；这里只管展开后与下方内容的间距。 */
const DISCLOSURE = "disclosure open:[&>summary]:mb-3";
const NOTICE = "block my-4 py-3 px-4 rounded-control bg-surface-row text-ink-secondary text-13 leading-normal";
const PLAN_TEXT = "m-0 p-3 max-h-[320px] overflow-auto border border-line-quiet rounded-control bg-surface-row text-ink-secondary font-ui text-12 leading-[1.65] whitespace-pre-wrap";

/* 这段经历在页面上没有对应位置时就不能做成链接：蓝色在本产品里只表示「可以点」，
   一个点了不动的蓝字比不显示链接更糟。
   行动下方这排链接原先只有一行文字的高度（实测 16px），点起来容易落空；
   撑到 24px 的点击区，行高不变。 */
const REF_LINK = "inline-flex min-h-6 items-center text-action-text no-underline hover:underline";
function EvidenceRef({ href, label }: { href: string | null; label: string }) {
  return href
    ? <a className={REF_LINK} href={href}>{label}</a>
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
  async function perform(action: () => Promise<DiagnosticSession>, runningStep: () => string) {
    if (!session || busy) return; setBusy(true); setError(""); setProgress("");
    try { setSession(await action()); setEdits({}); setStale(false); }
    catch (reason) {
      /* 「开始分析」是后端同步执行：超过前端 8 秒的等待上限时浏览器会放弃等待，
         但后端往往已经算完并保存。放弃后立刻重读一次，已完成的直接出结果，
         用户不必因为自己等得久一点就看到一句「操作未完成」。 */
      const timedOut = reason instanceof Error && (reason.name === "TimeoutError" || /timed?\s*out/i.test(reason.message));
      if (timedOut && runningStep() === "execute") {
        try {
          const current = await fetchDiagnostic(id);
          if (current.state === "executed") {
            setSession(current); setProgress(""); setResult(await fetchDiagnosticResult(id)); return;
          }
        } catch { /* 重读也失败时落回下面的通用提示。 */ }
      }
      setError(reason instanceof DiagnosticApiError && reason.status === 409 ? "审阅版本已变化，已停止当前操作。请重新加载后检查最新要求。" : readableError(reason, "操作未完成，请稍后重试。"));
      if (reason instanceof DiagnosticApiError && reason.status === 409) setStale(true);
    }
    finally { setBusy(false); }
  }
  async function saveEdits() {
    if (!session) return;
    await perform(() => reviseDiagnostic(id, session.review_digest, reviewChanges(edits)), () => "");
  }
  /* 审阅、确认、执行之间页面内容完全一样，用户不该为同一份内容点三次。
     一次点击把剩下的状态迁移按顺序做完，中间任何一步失败都停在失败的那一步，
     已完成的迁移保留在后端，用户点「继续分析」即可从断点接着走。 */
  async function advance() {
    if (!session) return;
    const pending = remainingTransitions(session.state);
    if (!pending.length) return;
    let runningStep = "";
    await perform(async () => {
      let digest = session.review_digest;
      let updated = session;
      for (const action of pending) {
        runningStep = action;
        setProgress(progressLabel[action]);
        updated = await transitionDiagnostic(id, action, digest);
        digest = updated.review_digest;
      }
      setProgress("");
      setResult(await fetchDiagnosticResult(id));
      return updated;
    }, () => runningStep);
  }
  if (!session) return <div className="flex min-w-0 flex-1 flex-col gap-5 *:min-w-0"><PageHeader title="岗位匹配" />
    {error ? <ErrorNotice title="这条记录打不开" actions={<Button variant="secondary" type="button" onClick={() => { setError(""); void reload().catch(() => setError("这条分析记录没有打开，可能已被删除。")); }}>重新读取</Button>}>{error}</ErrorNotice> : <LoadingRegion label="正在读取分析记录…" />}</div>;
  const editable = session.state === "draft";
  const dirty = Object.keys(edits).length > 0;
  const counts = reviewCounts(session.review.requirements);
  const running = busy && progress === progressLabel.execute;
  const forwardAction = !result && session.state !== "executed" && session.review.requirements.length > 0
    ? <>
      {dirty && !busy ? <span className="text-13 leading-[1.5] text-ink-muted" role="status">有未保存的修改，先保存再开始分析</span> : null}
      <Button type="button" disabled={busy || stale || dirty} onClick={() => void advance()}>
        {busy ? (progress || "正在分析…") : session.state === "draft" ? "确认要求并开始分析" : "继续分析"}
      </Button>
    </>
    : null;
  /* 拿到分析结果后，页面此前没有任何下一步。现在给出这条路：按这份差距去准备，
     或者先把缺失的经历补上。 */
  const resultActions = result ? <>
    {/* 这次分析是从哪个已保存岗位发起的，去准备时直接带上，用户不必再选一次岗位。 */}
    <Button asChild><Link href={preparationHref(diagnosticRoleId)}>按这份分析开始准备</Link></Button>
    <Button variant="secondary" asChild><Link href={{ pathname: "/profile", query: { tab: "memory", returnTo: `/diagnostics/${encodeURIComponent(id)}` } }}>补充我的经历</Link></Button>
  </> : null;
  const facts = new Map((result?.snapshot.request.facts ?? []).map(f => [f.fact_id, f]));
  const evidence = new Map((result?.personal_evidence ?? []).map(e => [e.evidence_id, e.fact_id]));
  /* 后端按判定类别生成文案，同类要求的解释完全相同：按类别归组，一句话只说一次，
     组里再列出涉及的要求。先看需要用户处理的（冲突、待确认），已有实践支持的垫底。 */
  const assessmentGroups = result ? groupAssessments(result.assessments) : [];
  const pendingUnknowns = result ? uniqueUnknowns(result.assessments) : [];
  const byRelation: Record<string, number> = {};
  for (const group of assessmentGroups) byRelation[group.relation] = group.items.length;
  const conclusion = result ? diagnosticConclusion({ assessed: result.coverage.assessed, unassessed: result.coverage.unassessed, byRelation }) : "";
  const actionGroups = result ? groupActions(result.actions) : [];
  const uncovered = result ? requirementsWithoutAction(result.review.requirements.filter(r => r.decision === "accepted").map(r => r.requirement_id), result.actions) : [];
  const uncoveredItems = uncovered.map(rid => result?.review.requirements.find(r => r.requirement_id === rid)).filter((r): r is Requirement => Boolean(r));
  return <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
    <PageHeader
      title={session.snapshot.request.job.title}
      stats={result
        ? [{ label: "已评估", value: result.coverage.assessed, hint: "/ " + result.coverage.accepted + " 项要求" },
          { label: "对照经历", value: result.snapshot.request.facts.length, hint: "条" }]
        : [{ label: editable ? "将参与分析" : "已确认", value: counts.accepted, hint: "项要求" },
          ...(counts.excluded ? [{ label: "已排除", value: counts.excluded, hint: "项" }] : [])]}
      actions={<>
        <StatusLabel label={stateLabels[session.state].label} tone={stateLabels[session.state].tone} />
        {busy && progress ? <span className="text-13 leading-[1.5] text-ink-muted" role="status">{progress}</span> : null}
        {stale ? <Button variant="secondary" type="button" disabled={busy} onClick={() => { setError(""); void reload(); }}>重新加载当前版本</Button> : null}
        {forwardAction}
        {resultActions}
      </>} />
    {error ? <ErrorNotice title="操作未完成">{error}</ErrorNotice> : null}
    {running ? <section className="rounded-card bg-paper p-6" aria-live="polite">
      <p className="m-0 text-15 font-(--weight-control) text-ink">正在逐条对照你的经历与岗位要求</p>
      <p className="m-0 mt-1.5 max-w-[72ch] text-13 leading-(--line-prose) text-ink-secondary">通常需要十几秒，完成后会自动显示结果，不需要刷新页面。</p>
      <LoadingRegion label="正在分析差距…" rows={2} />
    </section> : null}
    {!result && <Panel title={editable ? "确认岗位要求" : "岗位要求"} caption={editable ? "系统已从岗位描述中拆出这些要求。改错、排除无关项后开始分析；排除的项不参与对照。" : undefined} bodyFull>
      {session.review.requirements.map((req) => { const value = { ...req, ...edits[req.requirement_id] };
        const excluded = value.decision === "excluded";
        return <article className={ITEM + (excluded ? " opacity-60" : "")} id={req.requirement_id} key={req.requirement_id}>
          <div className={ITEM_HEAD}>
            <span className="m-0 text-14 font-normal leading-[1.65] text-ink [overflow-wrap:anywhere]">{value.normalized_text}</span>
            <span className="flex flex-wrap items-center gap-2">
              {excluded ? <StatusLabel label="已排除，不参与分析" tone="gray" /> : null}
              {req.extraction_status !== "extracted" ? <StatusLabel label={req.extraction_status === "ambiguous" ? "含义不明确" : "待分类"} tone="amber" /> : null}
            </span>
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
      {editable && dirty && <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
        <Button variant="quiet" type="button" disabled={busy || stale} onClick={() => setEdits({})}>放弃修改</Button>
        <Button variant="secondary" disabled={busy || stale} onClick={() => void saveEdits()}>保存审阅修改</Button>
      </div>}
    </Panel>}
    {result && <>
      <section className="rounded-card bg-paper p-6">
        {/* 页头已有「分析完成」状态和「已评估 8 / 8 项要求」，这里不再重复同一组信息；
            这块只承担一句话结论。结果不完整时状态标签才需要在这里说明原因。 */}
        {result.outcome !== "complete" ? <StatusLabel label={diagnosticOutcomeLabel(result.outcome, result.coverage.unassessed)} tone={result.outcome === "partial" ? "amber" : "red"} /> : null}
        <p className="m-0 max-w-[76ch] text-17 font-(--weight-section) leading-[1.5] text-ink [overflow-wrap:anywhere]">{conclusion}</p>
        {result.limitations.length ? <div className="mt-4">
          <p className="m-0 text-12 font-(--weight-control) text-ink">限制与不确定</p>
          <div className="mt-2 overflow-hidden rounded-control bg-warning-tint">{result.limitations.map((item, i) => <p className="m-0 px-4 py-2.5 text-13 leading-[1.65] text-(--color-notice-warning-ink)" key={i}>{plainText(item)}</p>)}</div>
        </div> : null}
      </section>
      <Panel title="逐项核对" caption="同类判定归在一起，解释只写一次；下面列出涉及的要求和用到的经历。" bodyFull>
        {assessmentGroups.map(group => { const view = positionView[group.relation] ?? { label: positions[group.relation] ?? group.relation, tone: "gray" as StatusTone };
          const first = group.items[0]!;
          /* 同一段经历会被组里多条要求同时引用：按经历去重后在组内只列一次，
             原来每条要求下面各贴一遍，读起来像有好几段不同的经历。 */
          const groupFactIds = [...new Set(group.items.flatMap(item => item.personal_evidence_ids.map(eid => evidence.get(eid) ?? "").filter(Boolean)))];
          return <section className="border-t border-line-quiet py-5 first:border-t-0 first:pt-0 last:pb-0" key={group.relation}>
            <div className="flex flex-wrap items-center gap-3">
              <StatusLabel label={view.label} tone={view.tone} />
              <span className="text-13 text-ink-secondary">{relations[group.relation] ?? group.relation}</span>
              <span className="text-12 text-ink-muted">{group.items.length} 项</span>
            </div>
            <p className={PROSE + " mt-2"}>{plainText(first.explanation)}</p>
            <ul className="m-0 mt-3 grid list-none gap-2 p-0">
              {group.items.map(item => { const req = result.review.requirements.find(r => r.requirement_id === item.requirement_id);
                return <li className="min-w-0" id={req?.requirement_id} key={item.requirement_id}>
                  <span className="block text-14 leading-[1.6] text-ink [overflow-wrap:anywhere]">{req?.normalized_text ?? item.requirement_id}</span>
                </li>; })}
            </ul>
            {groupFactIds.length ? <div className="mt-3">
              <p className="m-0 text-12 font-(--weight-control) text-ink-muted">用到的经历</p>
              <ul className="m-0 mt-1 flex list-disc flex-col gap-0.5 pl-5 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">{groupFactIds.map(fid => { const fact = facts.get(fid); return <li key={fid}>{fact?.statement ?? "个人经历无法读取"}</li>; })}</ul>
            </div> : null}
          </section>; })}
        {pendingUnknowns.length ? <div className="mt-5 border-t border-line-quiet pt-4">
          <p className="m-0 text-12 font-(--weight-control) text-ink">还需要你确认</p>
          <ul className="m-0 mt-1.5 grid list-disc gap-1 pl-5 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">{pendingUnknowns.map((u, i) => <li key={i}>{unknownLabels[u] ?? plainText(u)}</li>)}</ul>
        </div> : null}
      </Panel>
      <Panel title="建议的下一步" caption={result.actions.length ? "按先后顺序做，每一步都写明做完的标志。" : undefined} bodyFull>
        {actionGroups.length ? <ol className="m-0 grid list-none gap-0 p-0">{actionGroups.map((group, gi) => <li className={ITEM} key={group.type}>
          <div className="flex flex-wrap items-baseline gap-3">
            <span className="font-mono text-12 text-ink-muted">{String(gi + 1).padStart(2, "0")}</span>
            <span className="text-15 font-(--weight-section) leading-[1.5] text-ink">{ACTION_GROUP_LABEL[group.type] ?? group.type}</span>
          </div>
          {group.steps.map((step, si) => <div className={"grid gap-2 " + (si === 0 ? "mt-3" : "mt-4 border-t border-line-quiet pt-4")} key={step.instruction + si}>
            <p className={PROSE}>{step.instruction}</p>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-12 text-ink-muted">
              <span className="flex flex-wrap items-center">涉及要求：{step.items.map((item, i) => { const target = result.review.requirements.find((r) => r.requirement_id === item.target_requirement_ids[0]); const label = target ? shortLabel(target.normalized_text) : item.target_requirement_ids[0]; return <span key={item.action_id}>{i > 0 && "、"}<a className={REF_LINK} href={"#" + item.target_requirement_ids[0]}>{label}</a></span>; })}</span>
              {(() => {
                /* 一步行动涉及的多条要求常引用同一段经历；按经历去重，只给一个入口。 */
                const refs = new Map<string, { fact: NonNullable<ReturnType<typeof facts.get>>; href: string | null }>();
                for (const item of step.items) for (const eid of item.basis_evidence_ids) {
                  const fact = facts.get(evidence.get(eid) ?? "");
                  if (fact && !refs.has(fact.fact_id)) refs.set(fact.fact_id, { fact, href: evidenceAnchorHref(item.target_requirement_ids, eid, result.assessments) });
                }
                return refs.size ? <span className="flex flex-wrap items-center">参考经历：{[...refs.values()].map((ref, i) => <span key={ref.fact.fact_id}>{i > 0 && "、"}<EvidenceRef href={ref.href} label={shortLabel(ref.fact.statement)} /></span>)}</span> : null;
              })()}
            </div>
          </div>)}
          <p className="m-0 mt-3 text-12 leading-[1.6] text-ink-muted">完成标志：{plainText(group.completions[0] ?? "")}</p>
        </li>)}</ol> : <p className={"m-0 " + NOTICE}>本次分析没有需要新增的行动。{result.no_actions_reason}</p>}
        {result.actions.length && uncoveredItems.length ? <div className="mt-5 border-t border-line-quiet pt-4">
          <p className="m-0 text-13 leading-(--line-prose) text-ink-secondary">本次列出了 {result.actions.length} 条行动（一次最多 5 条）。以下 {uncoveredItems.length} 项要求这次没有对应的行动，可以补完上面的经历后重新分析：</p>
          <ul className="m-0 mt-2 grid list-disc gap-1 pl-5 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{uncoveredItems.map(r => <li key={r.requirement_id}><a className={REF_LINK} href={"#" + r.requirement_id}>{r.normalized_text}</a></li>)}</ul>
        </div> : null}
      </Panel>
      <Panel title="本次使用的材料" caption="分析只依据这里的经历和岗位描述，补充经历后需要重新分析才会生效。" bodyFull>
        <h3 className="m-0 text-14 font-(--weight-control) text-ink">个人经历与技能</h3>
        <ul className="m-0 mt-2 grid list-disc gap-1.5 pl-5 text-13 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]">{result.snapshot.request.facts.map(f => <li key={f.fact_id}>{f.statement}</li>)}</ul>
        <h3 className="m-0 mt-6 text-14 font-(--weight-control) text-ink">岗位描述</h3>
        <pre className={PLAN_TEXT}>{result.snapshot.request.job.text}</pre>
      </Panel>
    </>}
  </div>;
}
