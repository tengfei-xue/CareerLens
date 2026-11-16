"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import PageHeader from "../../../components/ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { fetchPreferences } from "../../../lib/preferences-api";
import {
  createPreparationPlan, fetchRolePreparationContext, RoleApiError,
  type PreparationDeliverable, type PreparationPlanReceipt, type RolePreparationContext,
} from "../../../lib/roles-api";

const DELIVERABLES: Array<{ id: PreparationDeliverable; title: string; detail: string }> = [
  { id: "gap_report", title: "岗位能力差距报告", detail: "逐项整理岗位要求与现有经历" },
  { id: "skill_recommendations", title: "技能提升建议", detail: "围绕暂未提到的要求给出学习重点" },
  { id: "interview_checklist", title: "面试准备清单", detail: "汇总需要练习和补充的内容" },
];

function requestMessage(error: unknown): string {
  if (error instanceof RoleApiError) {
    if (error.status === 404) return "岗位已不可用，请返回目标岗位重新选择。";
    if (error.status === 409) return "岗位或个人背景已更新，请刷新准备重点后再保存。";
    if (error.status === 422) return "提交内容未通过校验，请检查选择后重试。";
    if (error.status >= 500) return "准备服务暂时不可用，已保留你的选择。";
  }
  return "网络连接暂时不可用，已保留你的选择。";
}

export default function NewResearchPage() {
  const [roleId, setRoleId] = useState<string | null>(null);
  const [queryReady, setQueryReady] = useState(false);
  const [context, setContext] = useState<RolePreparationContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<"missing_role" | "profile" | "role" | "service" | null>(roleId ? null : "missing_role");
  const [selected, setSelected] = useState<PreparationDeliverable[]>(["gap_report", "interview_checklist"]);
  const [duration, setDuration] = useState<600 | 1200>(600);
  const [preferenceWarning, setPreferenceWarning] = useState(false);
  const durationChosen = useRef(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<PreparationPlanReceipt | null>(null);
  const requestId = useRef<string | null>(null);

  const load = useCallback(async () => {
    if (!queryReady) return;
    if (!roleId) { setLoadError("missing_role"); setLoading(false); return; }
    setLoading(true);
    setLoadError(null);
    setError(null);
    setReceipt(null);
    try {
      setContext(await fetchRolePreparationContext(roleId));
    } catch (cause) {
      setContext(null);
      setLoadError(cause instanceof RoleApiError && cause.status === 409 ? "profile" : cause instanceof RoleApiError && cause.status === 404 ? "role" : "service");
    } finally { setLoading(false); }
  }, [queryReady, roleId]);

  useEffect(() => {
    setRoleId(new URLSearchParams(window.location.search).get("roleId"));
    setQueryReady(true);
  }, []);
  useEffect(() => { if (queryReady) void load(); }, [load, queryReady]);
  useEffect(() => {
    let active = true;
    void fetchPreferences().then((value) => {
      if (active && !durationChosen.current) setDuration(value.time_budget_seconds);
    }).catch(() => { if (active) setPreferenceWarning(true); });
    return () => { active = false; };
  }, []);

  function toggleDeliverable(id: PreparationDeliverable) {
    setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
    setReceipt(null);
    setError(null);
    requestId.current = null;
  }

  async function save() {
    if (!context || saving || selected.length === 0) return;
    durationChosen.current = true;
    setSaving(true);
    setError(null);
    try {
      const saved = await createPreparationPlan({
        request_id: requestId.current ?? (requestId.current = crypto.randomUUID()),
        role_id: context.role.id,
        role_revision: context.role.revision,
        role_sha256: context.role.content_sha256,
        profile_revision: context.profile.revision,
        profile_sha256: context.profile.content_sha256,
        deliverables: selected,
        time_budget_seconds: duration,
      });
      setReceipt(saved);
    } catch (cause) {
      setError(requestMessage(cause));
      if (cause instanceof RoleApiError && cause.status === 409) {
        setLoadError("service");
        setContext(null);
      }
    } finally { setSaving(false); }
  }

  const related = context?.comparison.requirements.filter((item) => item.status === "related_background").length ?? 0;
  const unknown = context?.comparison.requirements.filter((item) => item.status === "not_mentioned").length ?? 0;

  return (
    <div className="preparation-setup">
      <PageHeader
        eyebrow={<Link href={roleId ? `/roles/${encodeURIComponent(roleId)}` : "/roles"}>返回目标岗位</Link>}
        title="设置本次面试准备"
        subtitle="确认本次需要的内容和 Agent 任务时长。岗位与个人背景由系统自动对照。"
      />

      {loading ? <LoadingRegion label="正在读取岗位与个人背景…" detail="准备重点来自已保存版本" /> : null}
      {!loading && loadError === "missing_role" ? (
        <EmptyState title="先选择一个目标岗位">本次准备需要对应一份明确的岗位要求。<Link className="btn btn-primary" href="/roles">选择目标岗位</Link></EmptyState>
      ) : null}
      {!loading && loadError === "profile" ? (
        <EmptyState title="先完善个人背景">保存个人经历后，系统才能整理与岗位相关的准备重点。<Link className="btn btn-primary" href="/profile">完善个人背景</Link></EmptyState>
      ) : null}
      {!loading && loadError === "role" ? (
        <ErrorNotice title="目标岗位暂不可用" actions={<Link className="btn btn-secondary" href="/roles">返回目标岗位</Link>}>该岗位可能已归档或已更新，请重新选择。</ErrorNotice>
      ) : null}
      {!loading && loadError === "service" ? (
        <ErrorNotice title="无法读取最新准备重点" actions={<button className="btn btn-secondary" type="button" onClick={() => void load()}>重新读取</button>}>{error ?? "连接恢复后重试；本次选择仍会保留。"}</ErrorNotice>
      ) : null}

      {!loading && context ? <>
        <section className="setup-role-context" aria-label="当前目标岗位">
          <span className="setup-context-label">本次目标岗位</span>
          <div className="setup-role-title">
            <strong>{context.role.title}</strong>
            {context.role.company ? <span>{context.role.company}</span> : null}
          </div>
          <div className="setup-context-meta">
            <span>岗位版本 {context.role.revision}</span>
            <span>个人背景版本 {context.profile.revision}</span>
            <span>找到相关经历 {related} 项</span>
            <span>背景暂未提到 {unknown} 项</span>
          </div>
          <p>“背景暂未提到”表示当前资料没有对应内容，不代表你不具备这项能力。</p>
        </section>

        <section className="setup-focus" aria-labelledby="setup-focus-heading">
          <div className="setup-section-heading">
            <div><span className="setup-step">系统整理</span><h2 id="setup-focus-heading">本次准备重点</h2></div>
            <Link href={`/roles/${encodeURIComponent(context.role.id)}`}>查看完整岗位对照</Link>
          </div>
          {context.comparison.requirements.length ? <ul className="setup-focus-list">
            {context.comparison.requirements.slice(0, 5).map((item) => <li key={`${item.line}-${item.text}`}>
              <span className={item.status === "related_background" ? "focus-mark is-related" : "focus-mark"} aria-hidden="true" />
              <span>{item.text}</span>
              <small>{item.status === "related_background" ? `关联经历：${item.profile_entries.map((entry) => entry.title).join("、")}` : "当前个人背景暂未提到"}</small>
            </li>)}
          </ul> : <p className="setup-focus-empty">岗位原文中没有可整理的分项要求。请返回岗位详情补充原文。</p>}
        </section>

        <fieldset className="setup-choice-group" disabled={saving || Boolean(receipt)}>
          <legend><span>01</span>需要哪些产出</legend>
          <p className="setup-field-hint">至少选择一项，准备重点不需要重复填写。</p>
          <div className="setup-deliverables">
            {DELIVERABLES.map((item) => <label className="setup-deliverable" key={item.id}>
              <input type="checkbox" checked={selected.includes(item.id)} onChange={() => toggleDeliverable(item.id)} />
              <span><strong>{item.title}</strong><small>{item.detail}</small></span>
            </label>)}
          </div>
          {selected.length === 0 ? <p className="setup-validation" role="alert">请至少选择一项产出。</p> : null}
        </fieldset>

        <fieldset className="setup-choice-group setup-duration-group" disabled={saving || Boolean(receipt)}>
          <legend><span>02</span>Agent 本次任务时长上限</legend>
          <p className="setup-field-hint">这是单次 Agent 执行时长，不是你每周的学习时间，也不代表任务一定完成。</p>
          <div className="setup-duration-options">
            {[600, 1200].map((seconds) => <label className="setup-duration-option" key={seconds}>
              <input type="radio" name="duration" checked={duration === seconds} onChange={() => { durationChosen.current = true; setDuration(seconds as 600 | 1200); setReceipt(null); requestId.current = null; }} />
              <span><strong>{seconds / 60} 分钟</strong><small>{seconds === 600 ? "较短任务" : "较长任务"}</small></span>
            </label>)}
          </div>
          {preferenceWarning ? <p className="setup-field-hint" role="status">未能读取默认时长。当前选择仍可使用，请确认后保存。</p> : null}
        </fieldset>

        {error && !loadError ? <ErrorNotice title="保存未完成">{error}</ErrorNotice> : null}
        {saving ? <LoadingRegion label="正在保存本次准备设置…" /> : null}
        {receipt ? <div className="setup-saved-receipt" role="status" aria-live="polite">
          <span className="receipt-mark" aria-hidden="true">✓</span>
          <div><strong>本次准备设置已保存</strong><p>已固定岗位版本 {receipt.snapshot.role.revision} 与个人背景版本 {receipt.snapshot.profile.revision}。当前保存的是准备草案，尚未生成执行计划。</p></div>
          <code>版本摘要 {receipt.digest.slice(0, 12)}</code>
        </div> : null}

        <footer className="setup-footer">
          <Link className="btn btn-secondary" href={`/roles/${encodeURIComponent(context.role.id)}`}>返回岗位对照</Link>
          {receipt ? <button className="btn btn-secondary" type="button" onClick={() => { setReceipt(null); setError(null); }}>修改设置</button> : null}
          <button className="btn btn-primary" type="button" disabled={!selected.length || saving || Boolean(receipt)} onClick={() => void save()}>{saving ? "正在保存…" : "保存本次准备设置"}</button>
        </footer>
      </> : null}
    </div>
  );
}
