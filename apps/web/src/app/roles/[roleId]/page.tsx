"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import PageHeader, { Panel, Surface, SurfaceHead } from "../../../components/ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import SideDrawer from "../../../components/ui/overlays";
import { Button, Textarea } from "../../../components/ui/shadcn";
import { RoleApiError, roleContextMatches, roleDiscoverySourceName, roleSourceLines, type RequirementDecisionStatus, type RolePreparationContext, type RoleRecord, type RoleRequirementDecision, fetchRolePreparationContext, fetchRoles, saveRoleRequirementDecision } from "../../../lib/roles-api";

const REQUIREMENT_PREVIEW_COUNT = 5;
const SOURCE_TRIGGER = "inline-flex min-h-7 cursor-pointer items-center border-0 bg-transparent p-0 text-left text-13 text-action underline underline-offset-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action max-md:min-h-(--touch-min)";

type SourceDrawerState = {
  roleId: string;
  sourceLine: number | null;
  sourceText: string | null;
  requirementText: string | null;
};

export default function RolePreparationPage() {
  const params = useParams<{ roleId: string }>();
  const router = useRouter();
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
  const selectableRoles = roles?.filter((item) => !item.archived) ?? [];
  const requirements = comparison?.requirements ?? [];
  const coveredCount = requirements.filter((item) => {
    const status = decisions.get(item.line)?.status;
    return status === "has_experience" || (!status && item.status === "related_background");
  }).length;
  const gapCount = requirements.length - coveredCount;

  return <div className="grid min-w-0 gap-5">
    <PageHeader eyebrow={<span className="inline-flex flex-wrap items-center gap-x-3 gap-y-2">
      {role && selectableRoles.length > 1 ? <label className="flex items-center gap-2 text-12 text-ink-muted">
        <span>切换岗位</span>
        <select
          className="h-(--control-h-sm) max-w-[22rem] truncate rounded-control border border-line-strong bg-paper px-2 text-13 text-ink outline-none focus-visible:border-action focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25"
          aria-label="切换目标岗位"
          value={role.id}
          onChange={(event) => router.push("/roles/" + encodeURIComponent(event.target.value))}
        >
          {selectableRoles.map((item) => <option key={item.id} value={item.id}>
            {[item.title, item.company].filter(Boolean).join(" · ")}
          </option>)}
        </select>
      </label> : null}
    </span>} title={role?.title ?? "岗位匹配与能力差距"}
      subtitle={roleSubtitle}
      stats={role && comparison ? [
        { label: "岗位要求", value: requirements.length, hint: "项" },
        { label: "背景有对应", value: coveredCount, hint: "项" },
        { label: "待补充", value: gapCount, hint: "项" },
      ] : undefined}
      actions={role ? <Button asChild><Link href={"/research/new?roleId=" + encodeURIComponent(role.id)}>设置面试准备</Link></Button> : undefined} />
    {loading || (context !== null && !contextMatches) ? <LoadingRegion label="正在读取目标岗位与个人背景…" /> : null}
    {!loading && error === "profile" ? <EmptyState title="先完善个人背景" actions={<Button asChild><Link href={profileHref}>完善个人背景</Link></Button>}>
      保存工作、项目或教育经历后，系统才能逐项对照岗位要求。
    </EmptyState> : null}
    {!loading && error === "role" ? <ErrorNotice title="岗位暂不可用" actions={<Button variant="secondary" asChild><Link href="/roles">返回目标岗位</Link></Button>}>
      该岗位可能已归档或已删除，请从目标岗位列表重新选择。
    </ErrorNotice> : null}
    {!loading && error === "service" ? <ErrorNotice title="暂时无法读取岗位匹配" actions={<Button variant="secondary" type="button" onClick={() => void load()}>重试</Button>}>
      岗位或背景服务暂时无法连接。现有资料没有被更改。
    </ErrorNotice> : null}
    {!loading && role && comparison && currentContext ? <div className="grid grid-cols-1 items-start gap-5">
      {rolesError ? <p className="m-0 text-12 text-ink-muted">岗位列表暂不可用，当前岗位内容不受影响。</p> : null}
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,300px)] items-start gap-6 max-lg:grid-cols-1">
        <Panel title="岗位要求与个人背景"
          caption="「未提及」只表示当前保存的个人背景中没有对应记录，不代表你不具备；补充背景后重新打开本页即可更新。"
          headAction={<div className="flex flex-wrap items-center gap-3 max-md:justify-start">
            <button className={SOURCE_TRIGGER} type="button" onClick={() => setSourceDrawer({ roleId: role.id, sourceLine: null, sourceText: null, requirementText: null })}>查看岗位原文</button>
            {role.source_url ? <a className="text-13 text-action underline-offset-3" href={role.source_url} target="_blank" rel="noreferrer">查看招聘原文 ↗</a> : null}
          </div>}>
        {comparison.requirements.length ? <section className="mt-1" aria-label="岗位要求与个人背景逐项对照">
          {visibleRequirements.map((item) => {
            const mentioned = item.skill_coverage?.filter((skill) => skill.mentioned).map((skill) => skill.name) ?? [];
            const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name) ?? [];
            const priority = item.priority === "required" ? "必须项"
              : item.priority === "preferred" ? "加分项"
              : item.priority === "unspecified" ? "未标注优先级" : null;
            const decision = decisions.get(item.line);
            const sourceLine = item.source_line && item.source_text ? item.source_line : null;
            const decisionStatus = decision?.status;
            const matched = decisionStatus === "has_experience" || (!decisionStatus && item.status === "related_background");
            return <article className="grid grid-cols-[minmax(0,1fr)_minmax(0,240px)] items-start gap-6 border-b border-line-quiet py-4 last:border-b-0 max-lg:grid-cols-1 max-lg:gap-2" key={item.line}>
              <div className="min-w-0">
                <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
                  <span className="text-12 tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
                  <p className="m-0 flex-1 text-15 leading-[1.6] whitespace-pre-wrap text-ink [overflow-wrap:anywhere]">{item.text}</p>
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-12 text-ink-muted">
                  {priority ? <span>{priority}</span> : null}
                  {sourceLine ? <button className="underline-offset-3 hover:text-action hover:underline" type="button"
                    onClick={() => setSourceDrawer({
                      roleId: role.id, sourceLine,
                      sourceText: item.source_text ?? null,
                      requirementText: item.text,
                    })}>原文第 {sourceLine} 行</button> : null}
                </div>
              </div>
              <div className="grid min-w-0 gap-1.5 self-start [overflow-wrap:anywhere]">
                <div className="flex items-center gap-2">
                  <span className={`size-1.5 flex-none rounded-full ${matched ? "bg-success" : "bg-warning"}`} aria-hidden="true" />
                  <strong className={`text-13 font-(--weight-control) ${matched ? "text-ink" : "text-ink-secondary"}`}>
                    {decisionStatus === "has_experience" ? "你确认有相关经历"
                      : decisionStatus === "no_experience" ? "你标记为暂未做过"
                      : decisionStatus === "unsure" ? "你标记为暂不确定"
                      : mentioned.length && unmentioned.length ? "背景提及部分要求"
                      : matched ? "背景中找到相关经历"
                      : mentioned.length ? "背景已提及" : "背景暂未提及"}
                  </strong>
                </div>
                <p className="m-0 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-12 text-ink-muted">
                  {item.profile_entries.length ? <span className="flex flex-wrap items-baseline gap-x-2">{item.profile_entries.map((entry) => <Link className="text-action underline-offset-3 hover:underline" href={profileHref} key={entry.id}>{entry.title}</Link>)}</span> : null}
                  {mentioned.length ? <span className="text-ink-secondary">提及 {mentioned.join("、")}</span> : null}
                  {unmentioned.length ? <span>未提及 {unmentioned.join("、")}</span> : null}
                  {!item.profile_entries.length && !mentioned.length && !unmentioned.length ? <span>可补充个人背景后再次查看</span> : null}
                </p>
                {decision && (decision.status || !matched) ? <RequirementDecisionEditor
                  key={role.id + ":" + decision.requirement_sha256}
                  context={currentContext}
                  decision={decision}
                  onRefresh={refreshDecisions}
                  onReload={() => void load()}
                /> : null}
              </div>
            </article>;
          })}
        </section> : <EmptyState title="岗位描述中暂未识别到逐项要求">
          可编辑目标岗位，补充清晰的岗位职责和要求后再查看匹配。
        </EmptyState>}
        {comparison.requirements.length > REQUIREMENT_PREVIEW_COUNT ? <div className="mt-3">
          <button className={SOURCE_TRIGGER} type="button" aria-expanded={showAllRequirements}
            onClick={() => setShowAllRequirements((value) => !value)}>
            {showAllRequirements ? "收起要求列表" : "查看全部 " + comparison.requirements.length + " 项要求"}
          </button>
        </div> : null}
        </Panel>

        <aside className="grid min-w-0 gap-5 [&>*]:min-w-0 lg:sticky lg:top-[calc(var(--topbar-height)+24px)]">
        <Surface>
          <SurfaceHead title="岗位信息" />
          <dl className="m-0 mt-3 grid grid-cols-[72px_minmax(0,1fr)] gap-x-4 gap-y-2 text-12">
            <dt className="text-ink-muted">来源</dt>
            <dd className="m-0 text-ink">{role.source_kind === "platform" ? "系统推荐岗位" : "你添加的岗位"}</dd>
            <dt className="text-ink-muted">版本</dt>
            <dd className="m-0 tabular-nums text-ink">第 {role.revision} 版</dd>
            {role.company ? <><dt className="text-ink-muted">公司</dt><dd className="m-0 text-ink">{role.company}</dd></> : null}
            {role.location ? <><dt className="text-ink-muted">地点</dt><dd className="m-0 text-ink">{role.location}</dd></> : null}
          </dl>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line-quiet pt-3 text-12">
            <button className={SOURCE_TRIGGER} type="button" onClick={() => setSourceDrawer({ roleId: role.id, sourceLine: null, sourceText: null, requirementText: null })}>查看岗位原文</button>
            {role.source_url ? <a className="text-action underline-offset-3 hover:underline" href={role.source_url} target="_blank" rel="noreferrer">招聘原页 ↗</a> : null}
            <Link className="text-action underline-offset-3 hover:underline" href={`/preparation?roleId=${encodeURIComponent(role.id)}&view=week`}>准备计划</Link>
          </div>
        </Surface>
        {focus.length ? <Panel title="本次建议准备重点" headAction={<Button variant="link" asChild><Link href={profileHref}>补充个人背景</Link></Button>}>
          <div className="min-w-0 [overflow-wrap:anywhere]">
          <ul className="m-0 my-2 list-disc pl-5">{focus.map((item) => <li key={item.line}>{item.practice ? "优先练习" : "核对经历"}「{item.text}」</li>)}</ul>
          <div className="flex flex-wrap items-center gap-3">
            <Link className="text-action underline-offset-3" href={"/sources?" + new URLSearchParams({ roleId: role.id })}>查找学习资料</Link>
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

  return <div className="min-w-0 text-13">
    {decision.status ? <div className="border-l-2 border-line-strong pl-3 [overflow-wrap:anywhere]">
      <strong>{DECISION_LABELS[decision.status]}</strong>
      {decision.detail ? <p className="mt-1 mb-2 whitespace-pre-wrap">{decision.detail}</p> : null}
    </div> : decision.revision > 0 ? <p className="mt-0 mb-2 text-ink-secondary">岗位或背景已更新，请重新确认。</p> : null}
    <details className="mt-1 rounded-control open:border open:border-line open:bg-surface-soft open:p-3" ref={details}>
      <summary className="inline-flex min-h-7 w-fit cursor-pointer items-center text-12 text-action max-md:min-h-(--touch-min)">{decision.is_current ? "编辑我的情况" : "补充我的情况"}</summary>
      <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
        <fieldset disabled={saving} className="m-1 mb-3 min-w-0 border-0 p-0">
          <legend className="p-0 font-semibold">这项要求你有相关经历吗？</legend>
          <div className="my-1 flex flex-wrap gap-x-4 gap-y-1">
            {(Object.entries(DECISION_LABELS) as [RequirementDecisionStatus, string][]).map(([value, label]) => (
              <label key={value} className="flex min-h-8 items-center gap-1 max-md:min-h-(--touch-min)">
                <input type="radio" name={"role-decision-" + decision.requirement_line} checked={status === value}
                  className="size-4 flex-none accent-action max-md:size-4.5"
                  onChange={() => setStatus(value)} />
                {label}
              </label>
            ))}
          </div>
          {status ? <label className="grid max-w-[560px] gap-1">
            <span>{status === "has_experience" ? "简单描述你做过的事" : "补充说明（选填）"}</span>
            <Textarea rows={3} maxLength={4000} value={detail} onChange={(event) => setDetail(event.target.value)}
              className="min-h-24 resize-y text-13" required={status === "has_experience"} />
          </label> : null}
        </fieldset>
        <Button variant="secondary" type="submit"
          disabled={saving || !status || (status === "has_experience" && !detail.trim())}>
          {saving ? "正在保存…" : "保存我的情况"}
        </Button>
      </form>
    </details>
    {notice === "saved" ? <p className="mt-1 mb-0 text-ink-secondary" role="status">已保存</p> : null}
    {notice === "retry" ? <p className="mt-1 mb-0 text-ink-secondary" role="alert">暂时无法确认保存结果，请重试。</p> : null}
    {notice === "refresh" || notice === "conflict" ? <div className="mt-1 text-ink-secondary" role="alert">
      <p className="m-0 mb-1">{notice === "refresh" ? "已保存，请重新读取查看结果。" : "岗位、背景或记录已更新，请重新读取后再确认。"}</p>
      <button type="button" className={SOURCE_TRIGGER} onClick={onReload}>重新读取</button>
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
  const meta: Array<[string, string]> = [
    ["岗位", role.title],
    ["公司", role.company ?? "未填写"],
    ["版本", "第 " + role.revision + " 版"],
  ];
  if (role.discovery_provider) meta.push(["招聘平台", roleDiscoverySourceName(role.discovery_provider)]);
  if (role.fetched_at) meta.push(["收录时间", formatSourceTime(role.fetched_at)]);
  if (role.published_at) meta.push(["发布时间", formatSourceTime(role.published_at)]);
  if (role.availability === "listed_at_fetch") meta.push(["收录时状态", "可见于来源"]);
  meta.push(["定位", selectedLine ? "原文第 " + selectedLine + " 行" : "完整岗位原文"]);
  return <SideDrawer
    open={open}
    title="岗位原文"
    caption={role.title + (role.company ? " · " + role.company : "")}
    labelledBy="role-source-drawer-title"
    onClose={onClose}
    footer={role.source_url
      ? <Button asChild><a href={role.source_url} target="_blank" rel="noreferrer">查看招聘原页 ↗</a></Button>
      : <span className="text-12 text-ink-muted">该岗位没有可访问的招聘原页链接</span>}
  >
    <dl className="m-0 mb-6 grid grid-cols-1">
      {meta.map(([label, value]) => <div key={label} className="grid grid-cols-[minmax(0,7rem)_minmax(0,1fr)] gap-x-3 py-2">
        <dt className="text-12 whitespace-normal text-ink-muted [overflow-wrap:anywhere]">{label}</dt><dd className="m-0 font-mono text-12 text-ink-secondary [overflow-wrap:anywhere]">{value}</dd>
      </div>)}
    </dl>
    {selectedLine && selectedSourceText ? <section className="[overflow-wrap:anywhere]" aria-label="当前岗位要求原文">
      <h3 className="m-0 mb-2 text-16 text-ink">当前定位</h3>
      <p className="m-0 mb-3 leading-[1.6] text-ink-secondary">{requirementText}</p>
      <ol className="m-0 grid gap-2 list-none p-0" start={selectedLine}>
        <li className="grid grid-cols-[86px_minmax(0,1fr)] gap-2 border-l-2 border-action bg-action-tint px-2 py-2" data-source-line={selectedLine}>
          <span className="text-12 text-ink-secondary">原文第 {selectedLine} 行</span>
          <pre className="m-0 font-[inherit] text-13 leading-[1.55] whitespace-pre-wrap [overflow-wrap:anywhere]">{selectedSourceText}</pre>
        </li>
      </ol>
    </section> : null}
    <section className="mt-6 [overflow-wrap:anywhere]" aria-label="完整岗位原文">
      <h3 className="m-0 mb-2 text-16 text-ink">完整岗位原文</h3>
      <ol className="m-0 grid gap-2 list-none p-0">
        {sourceLines.map((line, index) => {
          const lineNumber = index + 1;
          return <li
            className={"grid grid-cols-[86px_minmax(0,1fr)] gap-2 border-l-2 px-2 py-2 " + (lineNumber === selectedLine ? "border-action bg-action-tint" : "border-transparent")}
            data-source-line={lineNumber}
            key={lineNumber}
          >
            <span className="text-12 text-ink-secondary">第 {lineNumber} 行</span>
            <pre className="m-0 font-[inherit] text-13 leading-[1.55] whitespace-pre-wrap [overflow-wrap:anywhere]">{line}</pre>
          </li>;
        })}
      </ol>
    </section>
  </SideDrawer>;
}
