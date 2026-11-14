"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Panel } from "../../components/ui/page-header";
import { SelectField, TextAreaField } from "../../components/ui/form";
import { Callout, EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import {
  deleteProfileDraft, readProfileDrafts, saveProfileDraft, type DraftEvidence, type DraftFact,
} from "../../lib/profile-draft";
import { collectSubmittedFacts, evidenceLabel } from "../../lib/profile-facts";
import { fetchProfilePlan, type ProfilePlan } from "../../lib/research-api";
import { readLedger } from "../../lib/task-ledger";

type Submitted = ReturnType<typeof collectSubmittedFacts>;
type Tab = "all" | "self_reported" | "insufficient";

const TABS: Array<{ id: Tab; label: string }> = [
  { id: "all", label: "全部事实" },
  { id: "self_reported", label: "个人自述" },
  { id: "insufficient", label: "证据不足" },
];

export default function ProfilePage() {
  const [drafts, setDrafts] = useState<DraftFact[] | null>(null);
  const [submitted, setSubmitted] = useState<Submitted | null>(null);
  const [submittedError, setSubmittedError] = useState<string | null>(null);
  const [statement, setStatement] = useState("");
  const [evidence, setEvidence] = useState<DraftEvidence>("self_reported");
  const [formError, setFormError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("all");

  const loadSubmitted = useCallback(async () => {
    const entries = readLedger().slice(0, 8);
    if (!entries.length) {
      setSubmitted([]);
      return;
    }
    const results = await Promise.allSettled(entries.map((entry) => fetchProfilePlan(entry.taskId)));
    const plans: Array<{ plan: ProfilePlan; capturedAt: string }> = [];
    let failures = 0;
    results.forEach((result, index) => {
      if (result.status === "fulfilled") {
        plans.push({ plan: result.value, capturedAt: entries[index]!.lastOpenedAt });
      } else {
        failures += 1;
      }
    });
    setSubmittedError(failures === results.length ? "服务端暂时无法读取计划快照。" : null);
    setSubmitted(collectSubmittedFacts(plans));
  }, []);

  useEffect(() => {
    setDrafts(readProfileDrafts());
    void loadSubmitted();
  }, [loadSubmitted]);

  function addDraft() {
    const value = statement.trim();
    if (!value) {
      setFormError("先写一条能说清楚的经历。");
      return;
    }
    if (value.length > 500) {
      setFormError("单条经历最多 500 字。");
      return;
    }
    setDrafts(saveProfileDraft({ statement: value, evidence }));
    setStatement("");
    setFormError(null);
  }

  const rows = useMemo(() => drafts ?? [], [drafts]);
  const visible = rows.filter((draft) => (tab === "all" ? true : draft.evidence === tab));
  const insufficientCount = rows.filter((draft) => draft.evidence === "insufficient").length;
  const submittedCount = submitted?.length ?? 0;

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">个人背景与证据</h1>
          <p className="page-subtitle">基于现有背景信息，展示可用的事实记录与证据状态。缺证据不表示技能失败。</p>
        </div>
        <div className="page-actions">
          <Link className="btn btn-primary" href="/research/new">用这些背景新建研究</Link>
        </div>
      </div>

      <div className="kpi-strip">
        <div className="kpi">
          <span className="kpi-icon" aria-hidden="true">◧</span>
          <div>
            <span className="kpi-label">本机事实记录</span>
            <strong className="kpi-value">{rows.length}</strong>
            <span className="kpi-note">已记录的内容</span>
          </div>
        </div>
        <div className="kpi">
          <span className="kpi-icon is-green" aria-hidden="true">✓</span>
          <div>
            <span className="kpi-label">已提交到计划</span>
            <strong className="kpi-value">{submittedCount ? `${submittedCount}` : "0"}</strong>
            <span className="kpi-note">可用于分析与参考</span>
          </div>
        </div>
        <div className="kpi">
          <span className="kpi-icon is-blue" aria-hidden="true">◷</span>
          <div>
            <span className="kpi-label">证据状态</span>
            <strong className="kpi-value">{rows.length && insufficientCount === 0 ? "已采纳" : "待完善"}</strong>
            <span className="kpi-note">{rows.length && insufficientCount === 0 ? "事实均可用于分析" : "仍需更多背景信息"}</span>
          </div>
        </div>
        <div className="kpi">
          <span className="kpi-icon is-amber" aria-hidden="true">!</span>
          <div>
            <span className="kpi-label">证据不足</span>
            <strong className="kpi-value">{insufficientCount}</strong>
            <span className="kpi-note">项内容缺少充分证据</span>
          </div>
        </div>
      </div>

      <Panel bodyFull>
        <div className="tabs" role="tablist" aria-label="背景事实分类">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              className="tab"
              aria-selected={tab === item.id}
              onClick={() => setTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        {drafts === null ? <LoadingRegion label="正在读取本机草稿…" /> : null}
        {drafts !== null && !visible.length ? (
          <div className="panel-empty">
            <EmptyState title={rows.length ? "这个分类还没有记录" : "还没有本机背景事实"}>
              写一条你能说清楚的经历，例如「用 FastAPI 做过两年半的后端服务」。
            </EmptyState>
          </div>
        ) : null}
        {visible.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">序号</th>
                  <th scope="col">事实内容</th>
                  <th scope="col">证据状态</th>
                  <th scope="col">更新于</th>
                  <th scope="col" className="cell-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((draft, index) => (
                  <tr key={draft.id}>
                    <td className="tiny muted">{index + 1}</td>
                    <td>{draft.statement}</td>
                    <td><span className="tag">{evidenceLabel(draft.evidence)}</span></td>
                    <td className="tiny muted nowrap">{new Date(draft.updatedAt).toLocaleDateString("zh-CN")}</td>
                    <td className="cell-actions">
                      <button
                        className="link-action is-danger"
                        type="button"
                        onClick={() => setDrafts(deleteProfileDraft(draft.id))}
                      >
                        删除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Panel>

      <Panel title="新增背景事实" caption="一条一件事，最多 500 字">
        <TextAreaField
          id="draft-statement"
          label="事实内容"
          hint="只写你能说清楚的部分，不要写成能力清单。"
          maxLength={500}
          value={statement}
          error={formError ?? undefined}
          onChange={(event) => { setStatement(event.target.value); setFormError(null); }}
          placeholder="例如：用 FastAPI 做过两年半的后端服务"
        />
        <div className="form-grid">
          <SelectField
            id="draft-evidence"
            label="证据状态"
            value={evidence}
            onChange={(event) => setEvidence(event.target.value as DraftEvidence)}
          >
            <option value="self_reported">个人自述</option>
            <option value="insufficient">证据不足</option>
          </SelectField>
        </div>
        <div className="submit-bar-inline">
          <button className="btn btn-primary" type="button" onClick={addDraft}>保存到本机</button>
        </div>
      </Panel>

      <Panel title="已提交过的背景事实" caption="来自你确认过的研究计划快照">
        {submitted === null ? <LoadingRegion label="正在读取计划快照…" /> : null}
        {submittedError ? <ErrorNotice>{submittedError}</ErrorNotice> : null}
        {submitted && !submitted.length && !submittedError ? (
          <p className="panel-empty">还没有提交过带背景事实的计划。</p>
        ) : null}
        {submitted && submitted.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr><th scope="col">背景事实</th><th scope="col">证据状态</th><th scope="col">来自研究</th></tr>
              </thead>
              <tbody>
                {submitted.map((fact) => (
                  <tr key={`${fact.taskId}-${fact.statement}`}>
                    <td>{fact.statement}</td>
                    <td><span className="tag">{evidenceLabel(fact.evidence)}</span></td>
                    <td><Link className="link-action" href={`/research/${fact.taskId}/plan`}>{fact.goal.slice(0, 24)}…</Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Panel>

      <Callout tone="info" title="数据在哪里">
        背景事实只保存在本浏览器。只有你在新建研究里提交后才会进入研究计划，可在<Link className="link-action" href="/settings">设置与隐私</Link>清除。
      </Callout>
    </>
  );
}
