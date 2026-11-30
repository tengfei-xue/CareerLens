"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import SideDrawer from "../../../components/ui/overlays";
import { RoleApiError, roleContextMatches, roleDiscoverySourceName, roleSourceLines, type RequirementDecisionStatus, type RolePreparationContext, type RoleRecord, type RoleRequirementDecision, fetchRolePreparationContext, fetchRoles, saveRoleRequirementDecision } from "../../../lib/roles-api";
import "./role-detail.css";

const REQUIREMENT_PREVIEW_COUNT = 5;

type SourceDrawerState = {
  roleId: string;
  sourceLine: number | null;
  sourceText: string | null;
  requirementText: string | null;
};

export default function RolePreparationPage() {
  const params = useParams<{ roleId: string }>();
  const roleId = params.roleId;
  const profileHref = "/profile?" + new URLSearchParams({ comparisonRole: roleId });
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [context, setContext] = useState<RolePreparationContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [rolesError, setRolesError] = useState(false);
  const [error, setError] = useState<"profile" | "role" | "service" | null>(null);
  const [sourceDrawer, setSourceDrawer] = useState<SourceDrawerState | null>(null);
  const [showAllRequirements, setShowAllRequirements] = useState(false);
  const requestGeneration = useRef(0);
  const load = useCallback(async () => {
    const generation = ++requestGeneration.current;
    const requestedRoleId = roleId;
    setLoading(true);
    setError(null);
    setContext(null);
    const [rolesResult, contextResult] = await Promise.allSettled([
      fetchRoles(),
      fetchRolePreparationContext(requestedRoleId),
    ]);
    if (generation !== requestGeneration.current) return;
    if (rolesResult.status === "fulfilled") {
      setRoles(rolesResult.value);
      setRolesError(false);
    } else {
      setRolesError(true);
    }
    if (contextResult.status === "fulfilled") {
      if (roleContextMatches(requestedRoleId, contextResult.value)) {
        setContext(contextResult.value);
      } else {
        setContext(null);
        setError("role");
      }
    } else {
      const cause = contextResult.reason;
      setContext(null);
      if (cause instanceof RoleApiError && cause.code === "PROFILE_NOT_FOUND") {
        setContext(null);
        setError("profile");
      } else if (cause instanceof RoleApiError && cause.status === 404) {
        setError("role");
      } else {
        setError("service");
      }
    }
    if (generation === requestGeneration.current) setLoading(false);
  }, [roleId]);
  useEffect(() => {
    void load();
    return () => { requestGeneration.current += 1; };
  }, [load]);
  const contextMatches = roleContextMatches(roleId, context);
  const currentContext = contextMatches ? context : null;
  const role = currentContext?.role ?? null;
  const comparison = currentContext?.comparison ?? null;
  const drawerOpen = Boolean(role && sourceDrawer?.roleId === role.id);
  const decisions = new Map(currentContext?.decisions?.map((item) => [item.requirement_line, item]));
  const refreshDecisions = async () => {
    const generation = requestGeneration.current;
    const refreshed = await fetchRolePreparationContext(roleId);
    if (!roleContextMatches(roleId, refreshed)) throw new Error("岗位已切换");
    if (generation === requestGeneration.current) setContext(refreshed);
  };
  const focus = (comparison?.requirements ?? []).flatMap((item) => {
    const decision = decisions.get(item.line);
    if (decision?.status === "has_experience") return [];
    if (decision?.status === "no_experience") return [{ line: item.line, text: item.text, practice: true }];
    const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name);
    return unmentioned?.length ? [{ line: item.line, text: unmentioned.join("、"), practice: false }]
      : item.status === "not_mentioned" ? [{ line: item.line, text: item.text, practice: false }] : [];
  }).slice(0, 3);

  const roleSubtitle = role
    ? [role.company, role.location, role.source_kind === "platform" ? "系统推荐岗位" : "你添加的岗位", "第 " + role.revision + " 版"].filter(Boolean).join(" · ")
    : "逐项对照岗位要求与你已保存的个人背景，确定下一步准备重点。";
  const visibleRequirements = showAllRequirements ? comparison?.requirements ?? [] : comparison?.requirements.slice(0, REQUIREMENT_PREVIEW_COUNT) ?? [];

  return <div className="role-match-page role-detail-page">
    <PageHeader eyebrow={<Link href="/roles">返回目标岗位</Link>} title={role?.title ?? "岗位匹配与能力差距"}
      subtitle={roleSubtitle}
      actions={role ? <>
        {role.source_url ? <a className="btn btn-secondary" href={role.source_url} target="_blank" rel="noreferrer">查看招聘原页 ↗</a> : null}
        <Link className="btn btn-secondary" href={`/preparation?roleId=${encodeURIComponent(role.id)}&view=week`}>查看准备计划</Link>
        <Link className="btn btn-primary" href={"/research/new?roleId=" + encodeURIComponent(role.id)}>设置面试准备</Link>
      </> : undefined} />
    {loading || (context !== null && !contextMatches) ? <LoadingRegion label="正在读取目标岗位与个人背景…" /> : null}
    {!loading && error === "profile" ? <EmptyState title="先完善个人背景" actions={<Link className="btn btn-primary" href={profileHref}>完善个人背景</Link>}>
      保存工作、项目或教育经历后，系统才能逐项对照岗位要求。
    </EmptyState> : null}
    {!loading && error === "role" ? <ErrorNotice title="岗位暂不可用" actions={<Link className="btn btn-secondary" href="/roles">返回目标岗位</Link>}>
      该岗位可能已归档或已删除，请从目标岗位列表重新选择。
    </ErrorNotice> : null}
    {!loading && error === "service" ? <ErrorNotice title="暂时无法读取岗位匹配" actions={<button className="btn btn-secondary" type="button" onClick={() => void load()}>重试</button>}>
      岗位或背景服务暂时无法连接。现有资料没有被更改。
    </ErrorNotice> : null}
    {!loading && role && comparison && currentContext ? <div className="role-match-layout">
      <nav className="role-match-index" aria-label="目标岗位">
        <h2>目标岗位</h2>
        {rolesError ? <p className="tiny muted">岗位列表暂不可用</p> : null}
        {roles?.filter((item) => !item.archived).map((item) => <Link
          className="role-match-index-item"
          data-active={item.id === role.id ? "true" : "false"}
          href={"/roles/" + encodeURIComponent(item.id)}
          key={item.id}
          aria-current={item.id === role.id ? "page" : undefined}
        >
          <strong>{item.title}</strong>
          <span>{[item.company, item.location].filter(Boolean).join(" · ") || "公司与地点待补充"}</span>
        </Link>)}
        <Link className="role-match-add" href="/roles">管理目标岗位</Link>
      </nav>

      <div className="role-match-main layout-duo">
        <Panel title="岗位要求与个人背景"
          caption="「未提及」只表示当前保存的个人背景中没有对应记录，不代表你不具备；补充背景后重新打开本页即可更新。"
          headAction={<div className="role-match-source-actions">
            <button className="role-source-trigger" type="button" onClick={() => setSourceDrawer({ roleId: role.id, sourceLine: null, sourceText: null, requirementText: null })}>查看岗位原文</button>
            {role.source_url ? <a href={role.source_url} target="_blank" rel="noreferrer">查看招聘原文 ↗</a> : null}
          </div>}>
        {comparison.requirements.length ? <section className="role-requirement-list" aria-label="岗位要求与个人背景逐项对照">
          {visibleRequirements.map((item) => {
            const mentioned = item.skill_coverage?.filter((skill) => skill.mentioned).map((skill) => skill.name) ?? [];
            const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name) ?? [];
            const priority = item.priority === "required" ? "必须项"
              : item.priority === "preferred" ? "加分项"
              : item.priority === "unspecified" ? "未标注优先级" : null;
            const decision = decisions.get(item.line);
            const sourceLine = item.source_line && item.source_text ? item.source_line : null;
            return <article className="role-requirement-row" key={item.line}>
              <div className="role-requirement-copy">
                <button
                  className="role-source-trigger"
                  type="button"
                  aria-label={"查看岗位要求 " + item.line + (sourceLine ? "，原文第 " + sourceLine + " 行" : "")}
                  onClick={() => setSourceDrawer({
                    roleId: role.id,
                    sourceLine,
                    sourceText: sourceLine ? item.source_text ?? null : null,
                    requirementText: item.text,
                  })}
                >
                  岗位要求 {item.line}{sourceLine ? " · 原文第 " + sourceLine + " 行" : ""}
                </button>
                {priority ? <span className="role-requirement-priority">{priority}</span> : null}
                <p>{item.text}</p>
              </div>
              <div className={"role-requirement-match " + (item.status === "related_background" ? "is-related" : "is-unknown")}>
                <strong>{mentioned.length && unmentioned.length ? "个人背景提及部分要求" : item.status === "related_background" ? "个人背景中找到相关经历" : "个人背景暂未提及"}</strong>
                {mentioned.length ? <p>已提及：{mentioned.join("、")}</p> : null}
                {unmentioned.length ? <p>未提及：{unmentioned.join("、")}</p> : null}
                {item.profile_entries.length ? <ul>{item.profile_entries.map((entry) => <li key={entry.id}>
                  <Link href={profileHref}>{entry.title}</Link>
                  {entry.excerpt ? <details className="role-profile-excerpt"><summary>查看相关内容</summary><p>{entry.excerpt}</p></details> : null}
                </li>)}</ul> : <p>可补充个人背景后再次查看</p>}
              </div>
              {decision ? <RequirementDecisionEditor
                key={role.id + ":" + decision.requirement_sha256}
                context={currentContext}
                decision={decision}
                onRefresh={refreshDecisions}
                onReload={() => void load()}
              /> : null}
            </article>;
          })}
        </section> : <EmptyState title="岗位描述中暂未识别到逐项要求">
          可编辑目标岗位，补充清晰的岗位职责和要求后再查看匹配。
        </EmptyState>}
        {comparison.requirements.length > REQUIREMENT_PREVIEW_COUNT ? <div className="role-detail-list-toggle">
          <button className="role-source-trigger" type="button" aria-expanded={showAllRequirements}
            onClick={() => setShowAllRequirements((value) => !value)}>
            {showAllRequirements ? "收起要求列表" : "查看全部 " + comparison.requirements.length + " 项要求"}
          </button>
        </div> : null}
        </Panel>

        <aside className="role-detail-side">
        {focus.length ? <Panel title="本次建议准备重点" headAction={<Link className="section-link" href={profileHref}>补充个人背景</Link>}>
          <div className="role-preparation-focus">
          <ul>{focus.map((item) => <li key={item.line}>{item.practice ? "优先练习" : "核对可用于说明"}「{item.text}」{item.practice ? "" : "的经历"}</li>)}</ul>
          <div className="role-match-source-actions">
            <Link href={"/sources?" + new URLSearchParams({ roleId: role.id })}>查找学习资料</Link>
          </div>
          </div>
        </Panel> : null}
        </aside>
      </div>
      <RoleSourceDrawer
        open={drawerOpen}
        role={role}
        selectedLine={sourceDrawer?.sourceLine ?? null}
        selectedSourceText={sourceDrawer?.sourceText ?? null}
        requirementText={sourceDrawer?.requirementText ?? null}
        onClose={() => setSourceDrawer(null)}
      />
    </div> : null}
  </div>;
}

const DECISION_LABELS: Record<RequirementDecisionStatus, string> = {
  has_experience: "有相关经历",
  no_experience: "暂未做过",
  unsure: "暂不确定",
};

function RequirementDecisionEditor({ context, decision, onRefresh, onReload }: {
  context: RolePreparationContext;
  decision: RoleRequirementDecision;
  onRefresh: () => Promise<void>;
  onReload: () => void;
}) {
  const [status, setStatus] = useState<RequirementDecisionStatus | "">(decision.status ?? "");
  const [detail, setDetail] = useState(decision.detail ?? "");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<"saved" | "refresh" | "conflict" | "retry" | null>(null);
  const submitted = useRef<{ signature: string; requestId: string } | null>(null);
  const details = useRef<HTMLDetailsElement>(null);

  async function save() {
    if (saving || !status || (status === "has_experience" && !detail.trim())) return;
    const signature = JSON.stringify([decision.revision, status, detail.trim()]);
    if (submitted.current?.signature !== signature) {
      submitted.current = { signature, requestId: crypto.randomUUID() };
    }

    setSaving(true);
    setNotice(null);
    let saved = false;
    try {
      await saveRoleRequirementDecision(context, decision, submitted.current.requestId, status, detail.trim());
      saved = true;
      await onRefresh();
      submitted.current = null;
      setNotice("saved");
      if (details.current) details.current.open = false;
      details.current?.querySelector("summary")?.focus();
    } catch (error) {
      setNotice(saved ? "refresh" : error instanceof RoleApiError && error.status === 409 ? "conflict" : "retry");
    } finally {
      setSaving(false);
    }
  }

  return <div className="role-decision">
    {decision.status ? <div className="role-decision-summary">
      <strong>{DECISION_LABELS[decision.status]}</strong>
      {decision.detail ? <p>{decision.detail}</p> : null}
    </div> : decision.revision > 0 ? <p className="role-decision-stale">岗位或背景已更新，请重新确认。</p> : null}
    <details className="role-decision-editor" ref={details}>
      <summary>{decision.is_current ? "编辑我的情况" : "补充我的情况"}</summary>
      <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
        <fieldset disabled={saving}>
          <legend>这项要求你有相关经历吗？</legend>
          <div className="role-decision-options">
            {(Object.entries(DECISION_LABELS) as [RequirementDecisionStatus, string][]).map(([value, label]) => (
              <label key={value}>
                <input type="radio" name={"role-decision-" + decision.requirement_line} checked={status === value}
                  onChange={() => setStatus(value)} />
                {label}
              </label>
            ))}
          </div>
          {status ? <label className="role-decision-detail">
            <span>{status === "has_experience" ? "简单描述你做过的事" : "补充说明（选填）"}</span>
            <textarea rows={3} maxLength={4000} value={detail} onChange={(event) => setDetail(event.target.value)}
              required={status === "has_experience"} />
          </label> : null}
        </fieldset>
        <button className="btn btn-secondary" type="submit"
          disabled={saving || !status || (status === "has_experience" && !detail.trim())}>
          {saving ? "正在保存…" : "保存我的情况"}
        </button>
      </form>
    </details>
    {notice === "saved" ? <p className="role-decision-notice" role="status">已保存</p> : null}
    {notice === "retry" ? <p className="role-decision-notice" role="alert">暂时无法确认保存结果，请重试。</p> : null}
    {notice === "refresh" || notice === "conflict" ? <div className="role-decision-notice" role="alert">
      <p>{notice === "refresh" ? "已保存，请重新读取查看结果。" : "岗位、背景或记录已更新，请重新读取后再确认。"}</p>
      <button type="button" className="role-source-trigger" onClick={onReload}>重新读取</button>
    </div> : null}
  </div>;
}

function formatSourceTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function RoleSourceDrawer({ open, role, selectedLine, selectedSourceText, requirementText, onClose }: {
  open: boolean;
  role: RoleRecord;
  selectedLine: number | null;
  selectedSourceText: string | null;
  requirementText: string | null;
  onClose: () => void;
}) {
  const sourceLines = roleSourceLines(role.description);
  return <SideDrawer
    open={open}
    title="岗位原文"
    caption={role.title + (role.company ? " · " + role.company : "")}
    labelledBy="role-source-drawer-title"
    onClose={onClose}
    footer={role.source_url
      ? <a className="btn btn-primary" href={role.source_url} target="_blank" rel="noreferrer">查看招聘原页 ↗</a>
      : <span className="tiny muted">该岗位没有可访问的招聘原页链接</span>}
  >
    <dl className="meta-grid role-source-meta">
      <div><dt>岗位</dt><dd>{role.title}</dd></div>
      <div><dt>公司</dt><dd>{role.company ?? "未填写"}</dd></div>
      <div><dt>版本</dt><dd>第 {role.revision} 版</dd></div>
      {role.discovery_provider ? <div><dt>招聘平台</dt><dd>{roleDiscoverySourceName(role.discovery_provider)}</dd></div> : null}
      {role.fetched_at ? <div><dt>收录时间</dt><dd><time dateTime={role.fetched_at}>{formatSourceTime(role.fetched_at)}</time></dd></div> : null}
      {role.published_at ? <div><dt>发布时间</dt><dd><time dateTime={role.published_at}>{formatSourceTime(role.published_at)}</time></dd></div> : null}
      {role.availability === "listed_at_fetch" ? <div><dt>收录时状态</dt><dd>可见于来源</dd></div> : null}
      <div><dt>定位</dt><dd>{selectedLine ? "原文第 " + selectedLine + " 行" : "完整岗位原文"}</dd></div>
    </dl>
    {selectedLine && selectedSourceText ? <section className="role-source-selected" aria-label="当前岗位要求原文">
      <h3>当前定位</h3>
      <p className="role-source-requirement">{requirementText}</p>
      <ol className="role-source-line-list" start={selectedLine}>
        <li className="role-source-line is-current" data-source-line={selectedLine}>
          <span>原文第 {selectedLine} 行</span>
          <pre>{selectedSourceText}</pre>
        </li>
      </ol>
    </section> : null}
    <section className="role-source-full" aria-label="完整岗位原文">
      <h3>完整岗位原文</h3>
      <ol className="role-source-line-list">
        {sourceLines.map((line, index) => {
          const lineNumber = index + 1;
          return <li
            className={"role-source-line" + (lineNumber === selectedLine ? " is-current" : "")}
            data-source-line={lineNumber}
            key={lineNumber}
          >
            <span>第 {lineNumber} 行</span>
            <pre>{line}</pre>
          </li>;
        })}
      </ol>
    </section>
  </SideDrawer>;
}
