"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { CapabilityGap } from "../../components/ui/status";
import { SelectField, TextAreaField } from "../../components/ui/form";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import {
  deleteProfileDraft, readProfileDrafts, saveProfileDraft, type DraftEvidence, type DraftFact,
} from "../../lib/profile-draft";
import { collectSubmittedFacts, evidenceLabel } from "../../lib/profile-facts";
import { fetchProfilePlan, type ProfilePlan } from "../../lib/research-api";
import { readLedger } from "../../lib/task-ledger";

type Submitted = ReturnType<typeof collectSubmittedFacts>;

export default function ProfilePage() {
  const [drafts, setDrafts] = useState<DraftFact[] | null>(null);
  const [submitted, setSubmitted] = useState<Submitted | null>(null);
  const [submittedError, setSubmittedError] = useState<string | null>(null);
  const [statement, setStatement] = useState("");
  const [evidence, setEvidence] = useState<DraftEvidence>("self_reported");
  const [formError, setFormError] = useState<string | null>(null);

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

  return (
    <>
      <PageHeader
        eyebrow="个人背景"
        title="你的背景事实"
        subtitle="这里只保存你自己写下的背景事实，以及你在研究计划里提交过的原文。背景事实只留在本浏览器，除非你在新建研究时主动提交。"
        actions={<Link className="btn btn-primary" href="/research/new"><Icon name="plus" size={14} />用这些背景新建研究</Link>}
      />

      <div className="two-col">
        <div>
          <Panel title="本机背景草稿" caption="仅保存在本浏览器；不会自动上传">
            {drafts === null ? <LoadingRegion label="正在读取本机草稿…" /> : null}
            {drafts && !drafts.length ? (
              <EmptyState title="还没有本机背景事实">
                写一条你能说清楚的经历，例如「用 FastAPI 做过两年半的后端服务」。新建研究时可以一键带入。
              </EmptyState>
            ) : null}
            {drafts && drafts.length ? (
              <ul className="draft-list">
                {drafts.map((draft) => (
                  <li key={draft.id} className="draft-item">
                    <div className="draft-copy">
                      <span className="draft-statement">{draft.statement}</span>
                      <span className="draft-meta">
                        <span className="tag">{evidenceLabel(draft.evidence)}</span>
                        <span className="tiny muted">更新于 {new Date(draft.updatedAt).toLocaleString("zh-CN")}</span>
                      </span>
                    </div>
                    <button
                      className="link-action is-danger"
                      type="button"
                      onClick={() => setDrafts(deleteProfileDraft(draft.id))}
                    >
                      删除
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}

            <div className="draft-form">
              <TextAreaField
                id="draft-statement"
                label="新增一条背景事实"
                hint="一条一件事，最多 500 字。只写你能说清楚的部分。"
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
              <div className="row">
                <button className="btn btn-primary btn-sm" type="button" onClick={addDraft}>保存到本机</button>
              </div>
            </div>
          </Panel>

          <Panel title="已提交过的背景事实" caption="来自你确认过的研究计划快照，按任务分组去重">
            {submitted === null ? <LoadingRegion label="正在读取计划快照…" /> : null}
            {submittedError ? <ErrorNotice>{submittedError}</ErrorNotice> : null}
            {submitted && !submitted.length && !submittedError ? (
              <p className="panel-empty">本浏览器还没有提交过带背景事实的计划。新建研究后，提交过的背景会出现在这里。</p>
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
                        <td><span className="row-title">{fact.statement}</span></td>
                        <td><span className="tag">{evidenceLabel(fact.evidence)}</span></td>
                        <td>
                          <Link className="link-action" href={`/research/${fact.taskId}/plan`}>{fact.goal.slice(0, 24)}…</Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
            <CapabilityGap>
              后端没有独立的个人档案接口；这里列出的是计划快照中你提交过的背景事实，不会补写你没有提交过的内容。
            </CapabilityGap>
          </Panel>
        </div>

        <aside className="reader-rail">
          <Panel title="证据状态是什么意思" caption="与研究计划保持一致">
            <ul className="rule-list">
              <li><span className="tag tag-strong">个人自述</span>你自己能解释清楚，但当前没有外部材料佐证。</li>
              <li><span className="tag tag-strong">证据不足</span>你明确没有相关经历或材料，报告会标为差距。</li>
              <li><span className="tag tag-strong">未写</span>没有写到的能力，报告会标为未知，而不是否定。</li>
            </ul>
          </Panel>
          <Panel title="数据在哪里" caption="浏览器本地存储">
            <ul className="rule-list">
              <li><span className="tag tag-strong">本机</span>背景草稿只存在本浏览器的本地存储中。</li>
              <li><span className="tag tag-strong">提交</span>只有你在新建研究里提交后，才会进入研究计划。</li>
              <li><span className="tag tag-strong">清除</span>可以在设置页清除本地数据。</li>
            </ul>
            <Link className="link-action" href="/settings">打开设置与隐私</Link>
          </Panel>
        </aside>
      </div>
    </>
  );
}
