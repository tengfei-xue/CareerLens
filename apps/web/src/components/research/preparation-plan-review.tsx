"use client";

import { useEffect, useRef, useState } from "react";
import Link from "./task-history-link";
import { usePendingPlanNav } from "../shell/pending-plan-nav";
import TaskQuestions from "./task-questions";
import { answerLabels, type TaskInteraction } from "../../lib/task-interaction";
import Icon from "../ui/icon";
import { ErrorNotice, LoadingRegion } from "../ui/states";
import { Button } from "../ui/shadcn";
import { ConfirmDialog } from "../ui/overlays";
import PageHeader, { Surface, SurfaceHead } from "../ui/page-header";
import { assertPreparationDraft, clearSetupDraft, confirmationStillUnknown, PREPARATION_OUTPUTS, saveSetupDraft, type ConfirmationAttempt, type PreparationExecutionPlan } from "../../lib/preparation-setup";
import { ApiError, decideModelPlan, decideProfilePlan, fetchModelPlan, fetchProfilePlan, rebindModelPlan } from "../../lib/research-api";
import { preparationPlanErrorMessage } from "../../lib/preparation-plan-error";
import { answeredLines, backgroundNote, focusCovered, supplementedLines } from "../../lib/preparation-plan-focus";
import { fetchPreparationPlan, preparationMemoryReferences, type PreparationPlanReceipt } from "../../lib/roles-api";
import { providerLabel } from "../../lib/model-providers";

/* 折叠开关是可点控件，点击区不能只有一行文字的高度（实测 20px）。 */
/* 开关本身用全局的 .disclosure（强调色 + 右侧箭头 + 28px 点击区）；这里只管展开后的正文排版。 */
const SOURCE_DETAILS = "disclosure mt-0 text-12 text-ink-secondary open:[&>summary]:mb-2 [&_ul]:mt-2 [&_ul]:pl-4 [&_ol]:mt-2 [&_ol]:pl-4 [&_li]:mt-1.5 [&_li]:[overflow-wrap:anywhere] [&_p]:mt-1.5 [&_p]:mb-0 [&_p]:leading-[1.6]";
/* 嵌在外层里的开关是第二层：左缩进一格，颜色与正文同级，
   免得和上一层长得一模一样、分不出谁套着谁。 */
const NESTED_SOURCE_DETAILS = "disclosure mt-1.5 pl-4 text-12 text-ink-secondary open:[&>summary]:mb-2 [&_ol]:mt-2 [&_ol]:pl-4 [&_li]:mt-1.5 [&_li]:[overflow-wrap:anywhere]";
const REBINDABLE_CODES = new Set(["PLAN_AUTHORIZATION_DENIED", "MODEL_QUOTA_EXCEEDED", "MODEL_CONSENT_INVALID"]);

export default function PreparationPlanReview({ initialPlan, onTrack, onAnswersSaved }: {
  initialPlan: PreparationExecutionPlan; onTrack: (id: string) => void; onAnswersSaved: () => void;
}) {
  const [plan, setPlan] = useState(initialPlan);
  const [draft, setDraft] = useState<PreparationPlanReceipt | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [consent, setConsent] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [rebindable, setRebindable] = useState(false);
  const [disclosure, setDisclosure] = useState(false);
  const [abandoning, setAbandoning] = useState(false);
  const [interaction, setInteraction] = useState<TaskInteraction | null>(null);
  const busyRef = useRef(false);
  const alive = useRef(true);
  const readEpoch = useRef(0);
  const uncertainAttempt = useRef<ConfirmationAttempt | null>(null);
  const dialog = useRef<HTMLDialogElement | null>(null);
  const binding = plan.snapshot.preparation!;
  const modelConsent = plan.snapshot.schema_version === "profile-plan-v2" ? plan.snapshot.plan.model_consent : null;
  const answerRound = plan.snapshot.schema_version === "profile-plan-v2" ? plan.snapshot.answer_round : undefined;
  const answerBatches = plan.snapshot.schema_version === "profile-plan-v2" ? plan.snapshot.answer_batches : undefined;
  const pending = plan.snapshot.plan.status === "pending_confirmation";
  usePendingPlanNav(plan.task_id, pending);
  const adapterVersion = modelConsent?.processing.adapter_version;
  const providerName = modelConsent ? providerLabel(modelConsent.processing.provider) : "";
  const checkQuestions = pending && ((adapterVersion === "deepseek-strict-preparation-report-v4" && !answerRound) ||
    (adapterVersion === "deepseek-strict-preparation-report-v5" && !answerBatches));
  const needsQuestions = checkQuestions && interaction?.available !== false;
  const supplementalAnswerCount = answerRound?.answers.length ??
    answerBatches?.reduce((total, batch) => total + batch.answers.length, 0) ?? 0;
  const hasSupplementalAnswers = supplementalAnswerCount > 0;
  const experienceFollowupCount = draft?.snapshot.followup_answers?.length ?? 0;
  const confirmed = plan.snapshot.plan.status === "confirmed";
  const consentKey = `${plan.snapshot.plan.revision}:${plan.digest}`;
  const editHref = `/research/new?roleId=${encodeURIComponent(binding.role_id)}&new=1`;
  const selectedNames = binding.deliverables.map((id) => PREPARATION_OUTPUTS.find((item) => item.id === id)!.title);
  const memory = draft?.snapshot.memory_selection ?? [];
  const background = plan.snapshot.request.profile.slice(0, plan.snapshot.request.profile.length - memory.length);
  const backgroundTotal = (binding.background_fragments_total ?? plan.snapshot.request.profile.length) - memory.length;

  useEffect(() => {
    alive.current = true;
    const epoch = ++readEpoch.current;
    void fetchPreparationPlan(initialPlan.snapshot.preparation!.draft_id).then((value) => {
      assertPreparationDraft(initialPlan, value);
      if (alive.current && readEpoch.current === epoch) {
        setDraft(value);
        if (initialPlan.snapshot.plan.status === "pending_confirmation") saveSetupDraft({
          roleId: value.snapshot.role.id, selected: value.snapshot.deliverables, duration: value.snapshot.time_budget_seconds,
          identity: null, draftId: value.id,
          memoryReferences: preparationMemoryReferences(value.snapshot.memory_selection),
        });
      }
    }).catch(() => { if (alive.current && readEpoch.current === epoch) setError("未能核对原始准备设置，请重新读取后再确认。"); })
      .finally(() => { if (alive.current && readEpoch.current === epoch) setLoading(false); });
    return () => { alive.current = false; readEpoch.current++; };
  }, [initialPlan]);
  useEffect(() => {
    const node = dialog.current;
    if (disclosure && node && !node.open) node.showModal();
    if (!disclosure && node?.open) node.close();
  }, [disclosure]);

  async function readCurrent(trackConfirmed = false) {
    const epoch = ++readEpoch.current;
    const current = await (modelConsent ? fetchModelPlan(plan.task_id) : fetchProfilePlan(plan.task_id));
    if (current.task_id !== plan.task_id || !current.snapshot.preparation) throw new Error("方案身份不一致");
    const saved = await fetchPreparationPlan(current.snapshot.preparation.draft_id);
    assertPreparationDraft(current, saved);
    if (!alive.current || readEpoch.current !== epoch) return;
    const unresolved = confirmationStillUnknown(uncertainAttempt.current, current);
    if (!unresolved) uncertainAttempt.current = null;
    setPlan(current); setDraft(saved); setUnknown(unresolved); setConsent(null); setInteraction(null);
    if (unresolved) setError("确认请求尚未有最终结果，当前仍显示待确认。请稍后重新读取状态；核实前不能再次确认。");
    if (trackConfirmed && current.snapshot.plan.status === "confirmed") { clearSetupDraft(); onTrack(current.task_id); }
    return current;
  }
  async function reload() {
    if (busyRef.current) return;
    busyRef.current = true; setLoading(true); setError(null); setConsent(null);
    try { await readCurrent(unknown); }
    catch (cause) { if (alive.current) { setError(preparationPlanErrorMessage(cause)); setUnknown(true); } }
    finally { busyRef.current = false; if (alive.current) setLoading(false); }
  }
  async function rebind() {
    if (busyRef.current || !pending || !modelConsent) return;
    busyRef.current = true; setBusy(true); setError(null); setRebindable(false);
    try {
      const result = await rebindModelPlan(plan.task_id, plan.snapshot.plan.revision, plan.snapshot.plan.content);
      if (draft) assertPreparationDraft(result, draft);
      if (!alive.current) return;
      setPlan(result); setConsent(null); setUnknown(false);
    } catch (cause) {
      if (alive.current) {
        setError(preparationPlanErrorMessage(cause));
        setRebindable(cause instanceof ApiError && REBINDABLE_CODES.has(cause.code ?? ""));
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }
  async function confirm() {
    if (busyRef.current || !pending || !draft || needsQuestions || consent !== consentKey || unknown || loading) return;
    busyRef.current = true; setBusy(true); setError(null);
    try {
      const decide = modelConsent ? decideModelPlan : decideProfilePlan;
      const result = await decide(plan.task_id, plan.snapshot.plan.revision, plan.digest, "confirmed");
      assertPreparationDraft(result, draft);
      if (result.task_id !== plan.task_id || result.snapshot.plan.revision !== plan.snapshot.plan.revision ||
          result.digest !== plan.digest || result.snapshot.plan.status !== "confirmed") throw new Error("确认结果不一致");
      if (!alive.current) return;
      setPlan(result); clearSetupDraft(); onTrack(result.task_id);
    } catch (cause) {
      if (!alive.current) return;
      uncertainAttempt.current = cause instanceof ApiError && cause.status >= 400 && cause.status < 500 ? null :
        { revision: plan.snapshot.plan.revision, digest: plan.digest };
      setConsent(null); setUnknown(true);
      // The decision may have committed even when its response was lost. Read before allowing another write.
      try {
        const latest = await readCurrent(true);
        if (latest && latest.snapshot.plan.status !== "confirmed" && alive.current &&
            !confirmationStillUnknown(uncertainAttempt.current, latest)) {
          setError(preparationPlanErrorMessage(cause));
          setRebindable(cause instanceof ApiError && REBINDABLE_CODES.has(cause.code ?? ""));
        }
      } catch {
        if (alive.current) setError("确认结果暂时无法核实。请先重新读取当前状态，再决定下一步，避免重复提交。");
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }

  async function abandon() {
    if (busyRef.current || !pending || unknown) return;
    busyRef.current = true; setBusy(true); setError(null);
    try {
      const decide = modelConsent ? decideModelPlan : decideProfilePlan;
      const result = await decide(plan.task_id, plan.snapshot.plan.revision, plan.digest, "rejected");
      if (!alive.current) return;
      if (draft) assertPreparationDraft(result, draft);
      setPlan(result); setConsent(null); setAbandoning(false); clearSetupDraft();
    } catch (cause) {
      if (!alive.current) return;
      setAbandoning(false);
      try {
        const latest = await readCurrent();
        if (latest && latest.snapshot.plan.status !== "rejected" && alive.current) {
          setError(preparationPlanErrorMessage(cause));
        }
      } catch {
        if (alive.current) setError("放弃结果暂时无法核实。请先重新读取当前状态，再决定下一步。");
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }

  const focus = draft?.snapshot.preparation_focus ?? [];
  const supplemented = supplementedLines(draft?.snapshot.followup_answers);
  /* 补充回答保存在方案上（answer_round / answer_batches），草案快照里没有；
     只读草案会把用户刚答过的要求写成「还没有相关经历记录」，和下方
     「查看已补充的回答」自相矛盾。 */
  const answered = answeredLines([...(answerRound ? [answerRound] : []), ...(answerBatches ?? [])]);
  const coverage = plan.source_coverage;
  /* 重新读取属于页面的次要操作，放进页头操作区，避免单独占一行。 */
  const reloadAction = !confirmed && !error && !needsQuestions
    ? <Button variant="quiet" onClick={() => void reload()} disabled={busy || loading}><Icon name="refresh" size={14} />重新读取</Button>
    : null;
  return <div className="flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0">
    <PageHeader
      eyebrow={<span className="tabular-nums">{plan.snapshot.request.job.title}{draft?.snapshot.role.company ? ` · ${draft.snapshot.role.company}` : ""}</span>}
      title={needsQuestions ? "补充经历" : pending ? "确认准备方案" : confirmed ? "准备方案" : "已取消的准备"}
      stats={[
        { label: "状态", value: pending ? "待确认" : confirmed ? "已确认" : "已取消" },
        { label: "岗位要求", value: focus.length, hint: "项" },
        { label: "本次时长上限", value: binding.time_budget_seconds / 60, hint: "分钟" },
      ]}
      actions={pending ? <>{reloadAction}<Button variant="secondary" asChild><Link href={editHref}>修改设置</Link></Button></>
        : confirmed ? <Button onClick={() => onTrack(plan.task_id)}>查看进度</Button> : reloadAction}
    />
    {loading ? <LoadingRegion label="正在核对岗位与准备设置…" /> : null}
    {error ? <ErrorNotice title={unknown ? "请先核对当前状态" : rebindable ? "这版方案需要重新授权" : "方案读取未完成"}
      actions={<>
        {rebindable ? <Button disabled={busy || loading} onClick={() => void rebind()}>{busy ? "正在重建…" : "改用当前授权重建方案"}</Button> : null}
        <Button variant="secondary" disabled={busy || loading} onClick={() => void reload()}>重新读取当前状态</Button>
      </>}>{error}</ErrorNotice> : null}
    {!loading && memory.length > 0 ? <details className={SOURCE_DETAILS}>
      <summary>本次选用的经历（{memory.length} 条）</summary>
      <ol>{memory.map((fact) => <li key={fact.id}>
        {fact.statement}{fact.excerpt && fact.excerpt !== fact.statement ? <blockquote>{fact.excerpt}</blockquote> : null}
      </li>)}</ol>
    </details> : null}
    {!loading && draft && needsQuestions ? <div className="grid min-w-0 gap-x-10 gap-y-6 lg:grid-cols-[minmax(0,1fr)_280px] lg:items-start">
      <TaskQuestions key={`${plan.run_id}:${plan.digest}`} taskId={plan.task_id}
        runId={plan.run_id} review onLoaded={setInteraction} onContinued={onAnswersSaved} />
      <aside className="flex min-w-0 flex-col gap-4 rounded-card bg-paper p-5" aria-label="本版方案范围">
        <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">本版方案范围</h2>
        <ul className="m-0 list-none p-0">
          {selectedNames.map((name) => <li key={name} className="border-b border-line-quiet py-2 text-13 leading-[1.5] text-ink last:border-b-0">{name}</li>)}
        </ul>
        <dl className="m-0 grid gap-2.5">
          <div className="flex items-baseline justify-between gap-3">
            <dt className="text-11 text-ink-muted">岗位要求</dt>
            <dd className="m-0 text-13 text-ink tabular-nums">{focus.length} 项</dd>
          </div>
          <div className="flex items-baseline justify-between gap-3">
            <dt className="text-11 text-ink-muted">已发布资料</dt>
            <dd className="m-0 text-13 text-ink tabular-nums">{binding.source_version_ids.length} 份</dd>
          </div>
          <div className="flex items-baseline justify-between gap-3">
            <dt className="text-11 text-ink-muted">参考背景</dt>
            <dd className="m-0 text-13 text-ink tabular-nums">{background.length} 段</dd>
          </div>
        </dl>
        <p className="m-0 text-11 leading-[1.6] text-ink-muted">补充回答只用于本版方案；确认后才会把方案与回答发送给方案中列出的模型服务。</p>
      </aside>
    </div> : null}
    {!loading && draft && !needsQuestions ? <section className="flex min-w-0 flex-1 flex-col gap-5" aria-label="本次方案">
      <Surface className="flex flex-1 flex-col">
        {/* 逐条标红只在它能区分的时候才有意义：8 项里 7 项没覆盖时，同一句话重复
            7 遍只会变成噪声，而方案已确认时底部那段警告又不渲染，用户就只剩这 7 个
            红字。多数未覆盖时改由这句说明承担，逐条标签留给少数未覆盖的情况。 */}
        <SurfaceHead title="要准备的内容" note={coverage && coverage.total > 0 && coverage.uncovered_lines.length * 2 >= coverage.total
          ? coverage.uncovered_lines.length >= coverage.total
            ? "本次选的资料没有覆盖任何一项岗位要求，报告里不会有引用。"
            : `本次选的资料没有覆盖 ${coverage.uncovered_lines.length} 项岗位要求（共 ${coverage.total} 项），报告里这几项不会有引用。`
          : undefined} />
        <ul className="m-0 mt-1 list-none p-0">
          {focus.map((item) => (
            <li key={item.line} className="grid min-w-0 grid-cols-[1.75rem_minmax(0,1fr)] items-baseline gap-x-3 border-b border-line-quiet py-2.5 last:border-b-0">
              {/* 编号与岗位详情页、报告页同源：同一批要求在三处用同一个编号，用户才能对照。 */}
              <span className="text-12 tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
              <div className="min-w-0">
                <p className="m-0 text-14 leading-[1.55] text-ink [overflow-wrap:anywhere]">{item.role_requirement}
                  {coverage && coverage.total > 0 && coverage.uncovered_lines.length * 2 < coverage.total && coverage.uncovered_lines.includes(item.line) ? (
                    <span className="ml-2 whitespace-nowrap text-11 font-(--weight-section) text-danger">资料未覆盖</span>
                  ) : null}
                </p>
                {/* 状态点与文字必须同源：点说「有底」，字就说有底；两者各算各的会出现绿点配「暂未提及」。 */}
                <p className="m-0 mt-0.5 flex items-start gap-2 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">
                  <span className={`mt-1.5 size-1.5 flex-none rounded-full ${focusCovered(item, supplemented, answered) ? "bg-success" : "bg-warning"}`} aria-hidden="true" />
                  <span>{backgroundNote(item, supplemented, answered)}</span>
                </p>
              </div>
            </li>
          ))}
        </ul>
      </Surface>
      {pending ? <Surface className="border-action/30 bg-action-tint/40">
        {/* 按钮组原先贴在这一块的顶部，而勾选框在它下面 160px：用户读完提示、勾完框，
            抬头要找主操作时它已经不在视野里。整块改为竖排，按钮紧跟勾选框。 */}
        <div className="flex flex-col gap-4">
          <div className="min-w-0 flex-1">
            <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">确认后开始执行</h2>
            <p className="m-0 mt-1 max-w-[70ch] text-13 leading-[1.6] text-ink-secondary">
              {unknown ? "确认结果待核实，请先重新读取。" : consent !== consentKey ? "阅读并勾选数据使用说明后，即可确认本版方案。" : "确认后才会将这项任务加入执行队列。"}
            </p>
            {/* 上方「要准备的内容」已经写明没有覆盖几项，这里不再重复数字，
                只说这一块独有的信息：现在开始会得到什么。
                「先补资料能让这几项也带上出处」和下一行的链接是同一件事，
                说了两遍；只留链接和它后面的操作说明。 */}
            {plan.source_coverage && plan.source_coverage.uncovered_lines.length > 0 ? (
              <p className="m-0 mt-2 max-w-[70ch] rounded-control bg-warning-tint px-3 py-2 text-13 leading-[1.6] text-warning">
                {plan.source_coverage.covered > 0
                  ? "现在开始执行，这些要求在报告里不会有引用出处。"
                  : "现在开始会得到一份完全没有引用的报告，结论无从核对。"}
              </p>
            ) : null}
            {plan.source_coverage && plan.source_coverage.uncovered_lines.length > 0 ? (
              <p className="m-0 mt-2 max-w-[70ch] text-13 leading-[1.6] text-ink-secondary">
                <Link className="font-(--weight-control) text-action-text no-underline hover:underline" href="/sources">补充更贴合岗位要求的资料 →</Link>
                <span className="ml-2">补完回来重新准备；确实不需要出处，也可以直接确认。</span>
              </p>
            ) : null}
            {/* 置灰的按钮必须说明原因：这一屏唯一的实心按钮在勾选前不可点，
                不解释的话用户只会看到「确认并开始任务」按不动。 */}
            <div className="mt-3 flex flex-col gap-2 text-12">
              <label className="flex items-start gap-2 text-ink">
                <input type="checkbox" className="mt-0.5 size-4 flex-none accent-action" checked={consent === consentKey}
                  onChange={(event) => setConsent(event.target.checked ? consentKey : null)} disabled={busy || unknown} />
                <span>我已阅读并同意本次任务的数据使用说明</span>
              </label>
              <p className="m-0 pl-6 leading-[1.6] text-ink-muted">
                <button className="cursor-pointer text-12 font-semibold text-action-text hover:underline" type="button" onClick={() => setDisclosure(true)}>查看数据使用说明</button>
                <span className="ml-2">勾选上一项后，「确认并开始任务」才可点击。</span>
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="secondary" asChild><Link href={editHref}>返回修改</Link></Button>
            <Button type="button" disabled={consent !== consentKey || busy || unknown} onClick={() => void confirm()}>
              {busy ? "正在确认…" : "确认并开始任务"}
            </Button>
          </div>
        </div>
        <div className="mt-3 border-t border-line-quiet pt-3">
          <Button variant="quiet" size="sm" type="button" disabled={busy || unknown} onClick={() => setAbandoning(true)}>
            放弃此方案
          </Button>
          <span className="ml-2 text-12 text-ink-muted">不执行，也不产生模型费用；记录会保留。</span>
        </div>
      </Surface> : null}
      <Surface>
        <SurfaceHead title="方案细节" />
        <div className="mt-3 grid gap-3">
      {modelConsent ? <details className={SOURCE_DETAILS}><summary>本次模型与费用</summary>
        <p>{providerName} · {modelConsent.processing.model}</p>
        <p>最多调用模型 {modelConsent.limits.request_limit} 次 · 费用上限 ¥{(modelConsent.quota.cost_limit_micro / 1_000_000).toFixed(6).replace(/0+$/, "").replace(/\.$/, "")}</p>
        <p>本方案按确认时的岗位要求与个人背景版本生成</p></details> : null}
      {answerRound ? <details className={SOURCE_DETAILS}><summary>查看已补充的回答（{answerRound.answers.length} 项）</summary>
        <p>确认本版方案后，下列回答会随本次请求发送给 {providerName}。</p>
        <ol>{answerRound.questions.map((q, index) => {
          const answer = answerRound.answers[index];
          return <li key={q.id}><strong>{q.requirement}</strong><p>{answerLabels[answer.status]}{answer.detail ? `：${answer.detail}` : ""}</p></li>;
        })}</ol></details> : null}
      {answerBatches ? <details className={SOURCE_DETAILS}><summary>查看已补充的回答（{supplementalAnswerCount} 项）</summary>
        <p>确认本版方案后，下列回答会随本次请求发送给 {providerName}。</p>
        {answerBatches.map((batch) => <section key={batch.round_id}>
          <h3 className="m-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">第 {batch.batch_no} 批</h3>
          <ol>{batch.questions.map((q, index) => {
            const answer = batch.answers[index];
            return <li key={q.id}><strong>{q.requirement}</strong><p>{answerLabels[answer.status]}{answer.detail ? `：${answer.detail}` : ""}</p></li>;
          })}</ol>
        </section>)}</details> : null}
      {experienceFollowupCount ? <details className={SOURCE_DETAILS}><summary>查看从报告补充的回答（{experienceFollowupCount} 项）</summary>
        <p>这些回答来自你在报告页的补充，只用于本版方案；确认后才会随请求发送给 {providerName}。</p>
        <ol>{(draft?.snapshot.followup_answers ?? []).map((entry) => <li key={entry.line}>
          <strong>{focus.find((item) => item.line === entry.line)?.role_requirement ?? `岗位要求第 ${entry.line} 行`}</strong>
          <p>{entry.answer}</p>
        </li>)}</ol>
      </details> : null}
      <details className={SOURCE_DETAILS}><summary>查看本次参考的资料与背景片段</summary>
        <p>{backgroundTotal > background.length
          ? `已保存的完整个人背景参与岗位对照。本次提问从 ${backgroundTotal} 段内容中，按岗位关键词选取 ${background.length} 段；未选片段仍保留在个人背景。`
          : `本次提问参考 ${background.length} 段已保存的个人背景。`}</p>
        <details className={NESTED_SOURCE_DETAILS}><summary>查看本次提问参考的个人背景片段</summary><ol>{background.map((fact, index) => <li key={index}>{fact.statement}</li>)}</ol></details>
        <p>系统已选择 {binding.source_version_ids.length} 份已发布资料，执行时按选定版本读取，不会改动原文。</p>
        <ul>{plan.snapshot.request.source_urls.map((url, index) => <li key={url}><a href={url} target="_blank" rel="noreferrer">{url}</a>
        </li>)}</ul>
        <p>仅在现有公开资料范围内匹配关键词，不代表资料覆盖了岗位的全部要求。</p></details>
        </div>
        {pending ? null : <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-13 text-ink-secondary">
          {confirmed ? null : <span>此方案已取消，没有安排执行。</span>}
          <Button variant={confirmed ? "secondary" : "default"} size="sm" asChild><Link href={editHref}>{confirmed ? "基于此岗位新建准备" : "创建新准备"}</Link></Button>
        </div>}
      </Surface>
    </section> : null}
    <dialog className="w-[min(560px,calc(100%-32px))] max-h-[calc(100dvh-48px)] m-auto p-6 border border-line rounded-card bg-paper text-ink shadow-float overflow-y-auto backdrop:bg-[rgba(22,34,29,0.38)] max-md:p-4 [&_h2]:m-0 [&_h2]:text-20 [&_h2]:font-(--weight-section) [&_h2]:leading-[1.3] [&_h2]:tracking-[-0.015em] [&_p]:text-ink-secondary [&_p]:text-13 [&_p]:leading-[1.65] [&_dd]:text-ink-secondary [&_dd]:text-13 [&_dd]:leading-[1.65] [&_dl]:my-5 [&_dt]:mt-3 [&_dt]:text-ink [&_dt]:text-13 [&_dt]:font-(--weight-section) [&_dd]:mt-1 [&_dd]:mb-0" ref={dialog} aria-labelledby="preparation-data-title" onClose={() => setDisclosure(false)}
      onCancel={() => setDisclosure(false)} onClick={(event) => { if (event.target === event.currentTarget) setDisclosure(false); }}>
      <div className="flex items-center justify-between gap-3"><h2 id="preparation-data-title" className="m-0 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">本次任务的数据使用说明</h2><Button variant="icon" aria-label="关闭说明" onClick={() => setDisclosure(false)} autoFocus><Icon name="close" /></Button></div>
      <p>{modelConsent ? "用于结合你的个人背景和目标岗位，生成所选的准备建议。" : "用于对照岗位要求、检索已发布资料，并生成所选的准备提纲与练习提示。"}</p>
      <dl><dt>使用的数据</dt><dd>本版方案中已保存的岗位描述、个人背景片段{experienceFollowupCount ? `、${experienceFollowupCount} 条经历补充` : ""}{memory.length ? `、本次选用的 ${memory.length} 条经历` : ""}、准备问题和选定的公开资料。</dd>
        <dt>处理方式</dt><dd>{modelConsent ? <>上述个人背景{memory.length ? "、选用的经历" : ""}、岗位描述、准备问题{hasSupplementalAnswers ? "、本次补充回答" : ""}及选定资料的摘录将发送至 {providerName}（{modelConsent.processing.model}）处理。最多调用模型 {modelConsent.limits.request_limit} 次，输入上限 {modelConsent.limits.input_ceiling} token，输出上限 {modelConsent.limits.output_ceiling} token。</> : "当前流程在配置的服务内完成关键词检索与摘录整理，不调用外部大模型。此次确认不包含外部模型处理授权。"}</dd>
        <dt>执行范围</dt><dd>最多使用 {binding.source_version_ids.length} 份已发布资料，执行时按选定版本读取；本次时长上限 {binding.time_budget_seconds / 60} 分钟。执行可能失败或只得到部分结果。</dd>
        <dt>保存与确认</dt><dd>方案、执行记录及结果会保存在当前工作区。此操作确认当前方案，刷新或方案变化后需要重新勾选。</dd>
        {modelConsent ? <><dt>费用与授权有效期</dt><dd>费用上限 ¥{(modelConsent.quota.cost_limit_micro / 1_000_000).toFixed(6).replace(/0+$/, "").replace(/\.$/, "")}，实际费用取决于使用量。授权有效期：<time dateTime={modelConsent.valid_from}>{new Date(modelConsent.valid_from).toLocaleString("zh-CN")}</time> 至 <time dateTime={modelConsent.expires_at}>{new Date(modelConsent.expires_at).toLocaleString("zh-CN")}</time>。</dd></> : null}
        <dt>当前限制</dt><dd>{modelConsent ? "AI 可能给出不准确或不适合的建议，不能据此认定你已掌握某项技能。此勾选仅授权本版任务的数据处理与上述费用上限。" : "当前按本地规则生成提纲，不进行模型分析或能力测评，没有模型计费或已发布服务条款。此勾选仅表示你同意按上述方式执行本次任务。"}</dd></dl>
      <Button variant="secondary" type="button" onClick={() => setDisclosure(false)}>关闭说明</Button>
    </dialog>
    <ConfirmDialog
      open={abandoning}
      title="放弃此方案？"
      confirmLabel={busy ? "正在放弃…" : "确认放弃"}
      cancelLabel="先保留"
      danger
      busy={busy}
      onConfirm={() => void abandon()}
      onClose={() => { if (!busy) setAbandoning(false); }}
    >
      <p>放弃后这项准备不会执行，也不会产生模型费用；方案与记录会保留，任务标记为已取消。需要时可以基于此岗位新建准备。</p>
    </ConfirmDialog>
  </div>;
}
