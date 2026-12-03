"use client";

import { useEffect, useRef, useState } from "react";
import Link from "./task-history-link";
import { usePendingPlanNav } from "../shell/pending-plan-nav";
import PreparationSteps from "./preparation-steps";
import TaskQuestions from "./task-questions";
import { answerLabels, type TaskInteraction } from "../../lib/task-interaction";
import Icon from "../ui/icon";
import { ErrorNotice, LoadingRegion } from "../ui/states";
import { Button } from "../ui/shadcn";
import { assertPreparationDraft, clearSetupDraft, confirmationStillUnknown, PREPARATION_OUTPUTS, saveSetupDraft, type ConfirmationAttempt, type PreparationExecutionPlan } from "../../lib/preparation-setup";
import { ApiError, decideModelPlan, decideProfilePlan, fetchModelPlan, fetchProfilePlan, rebindModelPlan } from "../../lib/research-api";
import { preparationPlanErrorMessage } from "../../lib/preparation-plan-error";
import { fetchPreparationPlan, preparationMemoryReferences, type PreparationPlanReceipt } from "../../lib/roles-api";

/* Flat reading surface: the review sheet is the page, not another boxed card. */
const FOCUS_SUMMARY = "grid gap-1 p-0 bg-transparent text-inherit [&>svg]:hidden [&_span]:text-ink-muted [&_small]:text-ink-muted";
const DECISION_TOP = "mt-5 mb-0 border-t border-b border-line py-0 [&_.review-decision]:mt-0 [&_.review-decision]:pt-4 [&_.review-decision]:pb-4";
const SECTION_HEAD = "mt-8 items-center border-t border-line pt-5 max-md:flex-col max-md:items-start";
const ARRANGEMENT = "review-arrangement [&_th]:border-y-0 [&_th]:px-0 [&_th]:text-ink-muted [&_th]:font-(--weight-section) [&_td]:px-0 [&_td]:text-ink-secondary";
const SETTINGS_SUMMARY = "review-settings-summary mt-5 grid items-center gap-5 border-b border-line py-4 max-md:grid-cols-2 min-md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] min-lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_auto]";
const LIMIT_NOTE = "review-limit-note mt-3 mb-0 flex items-start gap-2 text-12 leading-[1.6] text-ink-secondary [&_svg]:mt-1 [&_svg]:text-ink-muted";
const SOURCE_DETAILS = "review-source-details mt-3 text-12 text-ink-secondary [&_summary]:w-fit [&_summary]:cursor-pointer [&_summary]:font-(--weight-section) [&_summary]:text-ink-secondary";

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
  const [expanded, setExpanded] = useState(false);
  const [disclosure, setDisclosure] = useState(false);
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
  const providerName = modelConsent?.processing.provider === "siliconflow" ? "硅基流动" : "DeepSeek";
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
        setRebindable(cause instanceof ApiError && cause.code === "PLAN_AUTHORIZATION_DENIED");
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
          setRebindable(cause instanceof ApiError && cause.code === "PLAN_AUTHORIZATION_DENIED");
        }
      } catch {
        if (alive.current) setError("确认结果暂时无法核实。请先重新读取当前状态，再决定下一步，避免重复提交。");
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }

  const focus = draft?.snapshot.preparation_focus ?? [];
  const visible = expanded ? focus : focus.slice(0, 4);
  return <div className="grid min-w-0 gap-5 *:min-w-0">
    <header className="border-b border-line pb-5">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <PreparationSteps current={confirmed ? 3 : 2} compact />
        <div className="flex items-center gap-3">
          <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/research/history">返回准备任务</Link>
          <Button variant="quiet" onClick={() => void reload()} disabled={busy || loading}><Icon name="refresh" size={14} />重新读取</Button>
        </div>
      </div>
      <h1 className="mt-4 mb-0 text-32 leading-[1.15] font-(--weight-title) tracking-[-0.015em] max-md:text-24">{needsQuestions ? "完善面试准备方案" : pending ? "确认任务方案" : confirmed ? "任务方案" : "已取消的任务方案"}</h1>
      <p className="mt-2 mb-0 max-w-[70ch] text-14 leading-relaxed text-ink-secondary">{plan.snapshot.request.job.title}{draft?.snapshot.role.company ? ` · ${draft.snapshot.role.company}` : ""} · 方案第 {plan.snapshot.plan.revision} 版 · {pending ? "待确认" : confirmed ? "已确认" : "已取消"}</p>
    </header>
    {loading ? <LoadingRegion label="正在核对岗位与准备设置…" /> : null}
    {error ? <ErrorNotice title={unknown ? "请先核对当前状态" : rebindable ? "这版方案需要重新授权" : "方案读取未完成"}
      actions={<>
        {rebindable ? <Button disabled={busy || loading} onClick={() => void rebind()}>{busy ? "正在重建…" : "改用当前授权重建方案"}</Button> : null}
        <Button variant="secondary" disabled={busy || loading} onClick={() => void reload()}>重新读取当前状态</Button>
      </>}>{error}</ErrorNotice> : null}
    {!loading && memory.length > 0 ? <details className={SOURCE_DETAILS}>
      <summary>本次选用的长期记忆（{memory.length} 条）</summary>
      <ol>{memory.map((fact) => <li key={fact.id}>
        {fact.statement}{fact.excerpt && fact.excerpt !== fact.statement ? <blockquote>{fact.excerpt}</blockquote> : null}
      </li>)}</ol>
    </details> : null}
    {!loading && draft && needsQuestions ? <TaskQuestions key={`${plan.run_id}:${plan.digest}`} taskId={plan.task_id}
      runId={plan.run_id} review onLoaded={setInteraction} onContinued={onAnswersSaved} /> : null}
    {!loading && draft && !needsQuestions ? <section className="min-w-0" aria-label="本次任务方案">
      <div className={`review-focus-summary ${FOCUS_SUMMARY}`}><Icon name="briefcase" size={22} /><div><span>本次准备重点</span>
        <strong>{focus.length ? focus.slice(0, 3).map((item) => item.role_requirement).join("；") : plan.snapshot.request.job.title}</strong>
        {focus.length > 3 ? <small>共 {focus.length} 项岗位要求，详见任务安排</small> : null}</div></div>
      <div className={`review-section-head ${SECTION_HEAD}`}><h2>任务安排</h2><span>{focus.length} 项岗位要求</span></div>
      <table className={ARRANGEMENT}><thead><tr><th scope="col">准备重点</th><th scope="col">处理方式</th></tr></thead>
        <tbody>{visible.map((item) => <tr key={item.line}><td data-label="准备重点"><strong>{item.role_requirement}</strong>
          <small>{item.status === "related_background" ? `相关经历：${item.related_background.map((entry) => entry.title).join("、")}` : "背景暂未提到，保留为待了解内容"}</small></td>
          <td data-label="处理方式">{modelConsent ? "结合背景与资料生成准备建议" : "关联资料并整理练习步骤"}</td></tr>)}</tbody></table>
      {focus.length > 4 ? <button className="link-action review-expand" onClick={() => setExpanded(!expanded)}>{expanded ? "收起" : `查看全部 ${focus.length} 项安排`}</button> : null}
      <div className={SETTINGS_SUMMARY}><div><Icon name="file" size={17} /><span><small>选择的产出</small><strong>{selectedNames.join("、")}</strong></span></div>
        <div><Icon name="clock" size={17} /><span><small>本次任务时长上限</small><strong>{binding.time_budget_seconds / 60} 分钟</strong></span></div>
        {pending ? <Link href={editHref} className="review-edit">修改设置<Icon name="chevron" size={13} /></Link> : null}</div>
      <p className={LIMIT_NOTE}><Icon name="info" size={15} />{modelConsent ? "本次由 AI 结合个人背景生成面试准备建议，不作为能力测评。背景未提到不代表你不会，建议与参考资料需自行核对。" : "本次按岗位要求生成准备提纲与练习提示，未进行能力测评。背景未提到不代表你不会；资料按关键词关联，需核对适用性。"}</p>
      {pending ? <div className={`review-decision ${DECISION_TOP}`}>
        <div className="review-consent-line"><label><input type="checkbox" checked={consent === consentKey}
          onChange={(event) => setConsent(event.target.checked ? consentKey : null)} disabled={busy || unknown} />
          <span>我已阅读并同意本次任务的数据使用说明</span></label>
          <button className="link-action" type="button" onClick={() => setDisclosure(true)}>数据使用说明</button>
          <span className="review-terms-unavailable" title="服务条款尚未发布，没有可供同意的有效版本">服务条款未发布</span></div>
        <div className="review-decision-actions"><span>{unknown ? "确认结果待核实，请先重新读取。" : consent !== consentKey ? "阅读并勾选说明后，即可确认本版方案。" : "确认后才会将这项任务加入执行队列。"}</span>
          <Button type="button" disabled={consent !== consentKey || busy || unknown} onClick={() => void confirm()}>
            {busy ? <><span className="spinner" aria-hidden="true" />正在确认…</> : "确认并开始任务"}</Button><Button variant="secondary" asChild><Link href={editHref}>返回修改</Link></Button></div>
      </div> : null}
      {modelConsent ? <details className={SOURCE_DETAILS}><summary>本次模型与费用</summary>
        <p>{providerName} · {modelConsent.processing.model}</p>
        <p>最多 {modelConsent.limits.request_limit} 次模型请求 · 费用上限 ¥{(modelConsent.quota.cost_limit_micro / 1_000_000).toFixed(6).replace(/0+$/, "").replace(/\.$/, "")}</p>
        <p>岗位版本 {binding.role_revision} · 个人背景版本 {binding.profile_revision}</p></details> : null}
      {answerRound ? <details className={SOURCE_DETAILS}><summary>查看已补充的经历（{answerRound.answers.length} 项）</summary>
        <p>确认本版方案后，下列回答会随本次请求发送给 {providerName}。</p>
        <ol>{answerRound.questions.map((q, index) => {
          const answer = answerRound.answers[index];
          return <li key={q.id}><strong>{q.requirement}</strong><p>{answerLabels[answer.status]}{answer.detail ? `：${answer.detail}` : ""}</p></li>;
        })}</ol></details> : null}
      {answerBatches ? <details className={SOURCE_DETAILS}><summary>查看已补充的经历（{supplementalAnswerCount} 项，{answerBatches.length} 批）</summary>
        <p>确认本版方案后，下列全部批次回答会随本次请求发送给 {providerName}。</p>
        {answerBatches.map((batch) => <section key={batch.round_id}>
          <h3>第 {batch.batch_no} 批</h3>
          <ol>{batch.questions.map((q, index) => {
            const answer = batch.answers[index];
            return <li key={q.id}><strong>{q.requirement}</strong><p>{answerLabels[answer.status]}{answer.detail ? `：${answer.detail}` : ""}</p></li>;
          })}</ol>
        </section>)}</details> : null}
      <details className={SOURCE_DETAILS}><summary>查看本次使用的资料与版本</summary>
        <p>{backgroundTotal > background.length
          ? `已保存的完整背景参与岗位对照。本次提问从 ${backgroundTotal} 段背景中，按岗位关键词选取 ${background.length} 段；未选片段仍保留在个人背景。`
          : `本次提问参考 ${background.length} 段已保存背景。`}</p>
        <details><summary>查看本次提问参考的背景片段</summary><ol>{background.map((fact, index) => <li key={index}>{fact.statement}</li>)}</ol></details>
        <p>系统已选择 {binding.source_version_ids.length} 份已发布资料，执行时使用这些固定版本。</p>
        <ul>{plan.snapshot.request.source_urls.map((url, index) => <li key={url}><a href={url} target="_blank" rel="noreferrer">{url}</a>
          <code>资料版本 {binding.source_version_ids[index]}</code></li>)}</ul>
        <p>仅在现有公开资料范围内匹配关键词，不代表资料覆盖了岗位的全部要求。</p></details>
      {pending ? null : <div className="review-readonly-footer"><span>{confirmed ? "此方案已确认，内容保持只读。" : "此方案已取消，没有安排执行。"}</span>
        {confirmed ? <Button onClick={() => onTrack(plan.task_id)}>查看任务进展</Button> : <Button asChild><Link href={editHref}>创建新准备</Link></Button>}</div>}
    </section> : null}
    <dialog className="preparation-disclosure" ref={dialog} aria-labelledby="preparation-data-title" onClose={() => setDisclosure(false)}
      onCancel={() => setDisclosure(false)} onClick={(event) => { if (event.target === event.currentTarget) setDisclosure(false); }}>
      <div className="preparation-disclosure-head"><h2 id="preparation-data-title">本次任务的数据使用说明</h2><Button variant="icon" aria-label="关闭说明" onClick={() => setDisclosure(false)} autoFocus><Icon name="close" /></Button></div>
      <p>{modelConsent ? "用于结合你的个人背景与目标岗位，生成所选的面试准备建议。" : "用于对照岗位要求、检索已发布资料，并生成所选的准备提纲与练习提示。"}</p>
      <dl><dt>使用的数据</dt><dd>本版方案中已保存的岗位描述、个人背景片段{experienceFollowupCount ? `、${experienceFollowupCount} 条经历补充` : ""}{memory.length ? `、本次选用的 ${memory.length} 条长期记忆` : ""}、准备问题和选定的公开资料。</dd>
        <dt>处理方式</dt><dd>{modelConsent ? <>上述个人背景{memory.length ? "、选用的长期记忆" : ""}、岗位描述、准备问题{hasSupplementalAnswers ? "、本次补充回答" : ""}及选定资料的摘录将发送至 {providerName}（{modelConsent.processing.model}）处理。最多 {modelConsent.limits.request_limit} 次请求，输入上限 {modelConsent.limits.input_ceiling} token，输出上限 {modelConsent.limits.output_ceiling} token。</> : "当前流程在配置的服务内完成关键词检索与摘录整理，不调用外部大模型。此次确认不包含外部模型处理授权。"}</dd>
        <dt>执行范围</dt><dd>最多使用 {binding.source_version_ids.length} 份固定版本资料；本次时长上限 {binding.time_budget_seconds / 60} 分钟。执行可能失败或只得到部分结果。</dd>
        <dt>保存与确认</dt><dd>任务方案、执行记录及结果会保存在当前工作区。此操作确认方案第 {plan.snapshot.plan.revision} 版，刷新或方案变化后需要重新勾选。</dd>
        {modelConsent ? <><dt>费用与授权有效期</dt><dd>费用上限 ¥{(modelConsent.quota.cost_limit_micro / 1_000_000).toFixed(6).replace(/0+$/, "").replace(/\.$/, "")}，实际费用取决于使用量。授权有效期：<time dateTime={modelConsent.valid_from}>{new Date(modelConsent.valid_from).toLocaleString("zh-CN")}</time> 至 <time dateTime={modelConsent.expires_at}>{new Date(modelConsent.expires_at).toLocaleString("zh-CN")}</time>。</dd></> : null}
        <dt>当前限制</dt><dd>{modelConsent ? "AI 可能给出不准确或不适合的建议，不能据此认定你已掌握某项技能。此勾选仅授权本版任务的数据处理与上述费用上限。" : "当前按本地规则生成提纲，不进行模型分析或能力测评，没有模型计费或已发布服务条款。此勾选仅表示你同意按上述方式执行本次任务。"}</dd></dl>
      <Button variant="secondary" type="button" onClick={() => setDisclosure(false)}>关闭说明</Button>
    </dialog>
  </div>;
}
