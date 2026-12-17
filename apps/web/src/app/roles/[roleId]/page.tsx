"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import PageHeader, { Panel, Surface, SurfaceHead } from "../../../components/ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import SideDrawer from "../../../components/ui/overlays";
import { Button, Textarea } from "../../../components/ui/shadcn";
import { RoleApiError, roleContextMatches, roleDiscoverySourceName, roleSourceLines, type RequirementDecisionStatus, type RolePreparationContext, type RoleRecord, type RoleRequirementDecision, fetchRolePreparationContext, fetchRoles, saveRoleRequirementDecision } from "../../../lib/roles-api";

const SOURCE_TRIGGER = "inline-flex min-h-7 cursor-pointer items-center border-0 bg-transparent p-0 text-left text-13 text-action underline underline-offset-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action max-md:min-h-(--touch-min)";

type SourceDrawerState = {
  roleId: string;
  sourceLine: number | null;
};

export default function RolePreparationPage() {
  const params = useParams<{ roleId: string }>();
  const router = useRouter();
  const roleId = params.roleId;
  const profileHref = "/profile?" + new URLSearchParams({ comparisonRole: roleId });
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [archivedRoles, setArchivedRoles] = useState<RoleRecord[]>([]);
  const [context, setContext] = useState<RolePreparationContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [rolesError, setRolesError] = useState(false);
  const [error, setError] = useState<"profile" | "role" | "service" | null>(null);
  const [sourceDrawer, setSourceDrawer] = useState<SourceDrawerState | null>(null);
  const requestGeneration = useRef(0);
  const load = useCallback(async () => {
    const generation = ++requestGeneration.current;
    const requestedRoleId = roleId;
    setLoading(true);
    setError(null);
    setContext(null);
    const [rolesResult, contextResult, archivedResult] = await Promise.allSettled([
      fetchRoles(),
      fetchRolePreparationContext(requestedRoleId),
      fetchRoles(true),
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
    setArchivedRoles(archivedResult.status === "fulfilled" ? archivedResult.value : []);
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
  const archivedRole = archivedRoles.find((item) => item.id === roleId && item.archived) ?? null;
  const drawerOpen = Boolean(role && sourceDrawer?.roleId === role.id);
  const decisions = new Map(currentContext?.decisions?.map((item) => [item.requirement_line, item]));
  const refreshDecisions = async () => {
    const generation = requestGeneration.current;
    const refreshed = await fetchRolePreparationContext(roleId);
    if (!roleContextMatches(roleId, refreshed)) throw new Error("岗位已切换");
    if (generation === requestGeneration.current) setContext(refreshed);
  };
  /* 右栏曾经把左侧逐条列出的要求再抄一遍（最多三条），而左侧已经用状态点标出
     同一批要求，读的人要在两栏之间来回对同一个编号。这里只保留左侧没有的
     汇总——每条待办对应第几号要求、属于哪种待办——不再重复正文。 */
  const focus: { line: number; action: string; detail?: string }[] = (comparison?.requirements ?? []).flatMap((item) => {
    const decision = decisions.get(item.line);
    if (decision?.status === "has_experience") return [];
    if (decision?.status === "no_experience") return [{ line: item.line, action: "建议优先练习" }];
    const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name);
    if (unmentioned?.length) return [{ line: item.line, action: "还需核对", detail: unmentioned.join("、") }];
    if (item.status === "not_mentioned") return [{ line: item.line, action: "还需补充" }];
    return [];
  }).slice(0, 3);

  const roleSubtitle = role
    ? [role.company, role.location, role.source_kind === "platform" ? "系统推荐岗位" : "你添加的岗位"].filter(Boolean).join(" · ")
    : "";
  const selectableRoles = roles?.filter((item) => !item.archived) ?? [];
  const requirements = comparison?.requirements ?? [];
  const coveredCount = requirements.filter((item) => {
    const status = decisions.get(item.line)?.status;
    return status === "has_experience" || (!status && item.status === "related_background");
  }).length;
  const gapCount = requirements.length - coveredCount;

  return <div className="flex min-w-0 flex-1 flex-col gap-5">
    <PageHeader eyebrow={<span className="inline-flex flex-wrap items-center gap-x-3 gap-y-2">
      {role && selectableRoles.length > 1 ? <label className="flex items-center gap-2 text-12 text-ink-muted">
        <span>切换岗位</span>
        {/* 原来是一个没有边框的灰底下拉，和页面的灰底几乎分不开，看着像一行说明文字而不是能点的控件。
            控件要有自己的边界和箭头。 */}
        <span className="relative inline-flex items-center">
          <select
            className="h-(--control-h-sm) max-w-[22rem] cursor-pointer appearance-none truncate rounded-control border border-line-strong bg-paper pr-7 pl-2 text-13 text-ink transition-[color,box-shadow] outline-none hover:border-action focus-visible:border-action focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25"
            aria-label="切换目标岗位"
            value={role.id}
            onChange={(event) => router.push("/roles/" + encodeURIComponent(event.target.value))}
          >
            {selectableRoles.map((item) => <option key={item.id} value={item.id}>
              {[item.title, item.company].filter(Boolean).join(" · ")}
            </option>)}
          </select>
          <svg className="pointer-events-none absolute right-2 size-3.5 text-ink-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </span>
      </label> : null}
    </span>} title={role?.title ?? "目标岗位"}
      stats={role && comparison ? [
        { label: "岗位要求", value: requirements.length, hint: "项" },
        { label: "经历有对应", value: coveredCount, hint: "项" },
        { label: "待补充", value: gapCount, hint: "项" },
      ] : roleSubtitle ? [{ label: "岗位信息", value: roleSubtitle }] : undefined}
      actions={role ? <Button asChild><Link href={"/research/new?roleId=" + encodeURIComponent(role.id)}>开始准备</Link></Button> : undefined} />
    {loading || (context !== null && !contextMatches) ? <LoadingRegion label="正在读取目标岗位与个人背景…" /> : null}
    {!loading && error === "profile" ? <EmptyState level={2} title="先完善个人背景" actions={<Button asChild><Link href={profileHref}>前往个人背景</Link></Button>}>
      保存工作、项目或教育经历后，系统才能逐项对照岗位要求。
    </EmptyState> : null}
    {!loading && error === "role" && archivedRole ? <EmptyState level={2} title="这个岗位已归档" actions={<Button variant="secondary" asChild><Link href="/roles">回到我的岗位</Link></Button>}>
      归档会保留岗位原文和已有报告。需要继续准备时，在“我的岗位 → 已归档”中恢复。
    </EmptyState> : null}
    {!loading && error === "role" && !archivedRole ? <ErrorNotice title="岗位暂不可用" actions={<Button variant="secondary" asChild><Link href="/roles">返回目标岗位</Link></Button>}>
      该岗位可能已删除或不属于当前账户，请从目标岗位列表重新选择。
    </ErrorNotice> : null}
    {!loading && error === "service" ? <ErrorNotice title="暂时无法读取岗位信息" actions={<Button variant="secondary" type="button" onClick={() => void load()}>重试</Button>}>
      岗位或个人背景服务暂时无法连接。现有资料没有被更改。
    </ErrorNotice> : null}
    {!loading && role && comparison && currentContext ? <div className="grid min-w-0 flex-1 grid-cols-1 gap-5">
      {rolesError ? <p className="m-0 text-12 text-ink-muted">岗位列表暂不可用，当前岗位内容不受影响。</p> : null}
       {/* items-start 不能省：网格默认把每一格拉到整行高度，右栏被拉成 1391px 的空壳，
           sticky 就再也动不了——往下滚时右半屏全是空白。 */}
       <div className="grid min-w-0 items-start grid-cols-[minmax(0,1fr)_minmax(0,264px)] gap-6 max-lg:grid-cols-1">
         {/* 面板宽度由外层两栏决定，比视口窄得多：按视口断点决定内部分栏，1095 宽的窗口里
             正文列只剩 104px、每行四个字。改用容器查询，面板自身够宽才并排。 */}
         <Panel className="@container flex flex-1 flex-col" title="岗位要求与你的经历"
          headAction={<div className="flex flex-wrap items-center gap-3 max-md:justify-start">
            <button className={SOURCE_TRIGGER} type="button" onClick={() => setSourceDrawer({ roleId: role.id, sourceLine: null })}>查看岗位原文</button>
          </div>}>
         {comparison.requirements.length ? <section className="mt-1 flex min-w-0 flex-1 flex-col" aria-label="岗位要求与简历经历逐项对照">
          {comparison.requirements.map((item) => {
            const mentioned = item.skill_coverage?.filter((skill) => skill.mentioned).map((skill) => skill.name) ?? [];
            const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name) ?? [];
            const priority = item.priority === "required" ? "必须项"
              : item.priority === "preferred" ? "加分项"
              : null;
            const decision = decisions.get(item.line);
            const decisionStatus = decision?.status;
            const matched = decisionStatus === "has_experience" || (!decisionStatus && item.status === "related_background");
            const statusLabel = decisionStatus === "has_experience" ? "你确认有相关经历"
              : decisionStatus === "no_experience" ? "你标记为暂未做过"
              : decisionStatus === "unsure" ? "你标记为暂不确定"
              : mentioned.length && unmentioned.length ? "个人背景提及部分要求"
              : matched ? null
              : mentioned.length ? "个人背景已提及" : "个人背景暂未提及";
             return <article className="border-b border-line-quiet py-4 last:border-b-0" key={item.line}>
              <div className="grid grid-cols-1 items-start gap-y-2 @min-[36rem]:grid-cols-[minmax(0,1fr)_minmax(0,264px)] @min-[36rem]:gap-x-8">
              <div className="min-w-0">
                <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
                  <span className="text-12 tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
                  <p className="m-0 flex-1 text-15 leading-[1.6] whitespace-pre-wrap text-ink [overflow-wrap:anywhere]">{item.text}</p>
                </div>
                {priority ? <div className="mt-1.5 text-12 text-ink-muted">{priority}</div> : null}
                {/* 系统把原文拆成了逐条要求，用户会想确认“这条是原文里的话吗”。
                    原来只能打开完整原文自己找；这里直接定位到那一行。 */}
                {item.source_line ? <div className="mt-1.5 text-12">
                  <button className={SOURCE_TRIGGER} type="button" onClick={() => setSourceDrawer({ roleId: role.id, sourceLine: item.source_line ?? null })}>看原文第 {item.source_line} 行</button>
                </div> : null}
              </div>
              <div className="grid min-w-0 gap-1.5 self-start [overflow-wrap:anywhere]">
                {statusLabel ? <div className="flex items-center gap-2">
                  <span className={`size-1.5 flex-none rounded-full ${matched ? "bg-success" : "bg-warning"}`} aria-hidden="true" />
                  <strong className={`text-13 font-(--weight-control) ${matched ? "text-ink" : "text-ink-secondary"}`}>{statusLabel}</strong>
                </div> : null}
                <p className="m-0 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-12 text-ink-muted">
                  {item.profile_entries.length ? <span className="text-ink-secondary">背景里对应：{item.profile_entries.map((entry) => entry.title).join("、")}</span> : null}
                  {!item.profile_entries.length && mentioned.length ? <span className="text-ink-secondary">经历里提到：{mentioned.join("、")}</span> : null}
                  {unmentioned.length ? <span>还没提到：{unmentioned.join("、")}</span> : null}
                </p>
              </div>
              </div>
              {/* 诊断结论和它的解法必须在一处：原先「补充我的情况」掉到左列下一行，
                  用户在右列读到「个人背景暂未提及」，还要横跨整行回头找能做的事。
                  入口对齐到右列（与结论同列），但展开后的表单占满整行——
                  挤在 264px 的右列里写描述太窄，等于把一个问题换成了另一个。 */}
              {decision && (decision.status || !matched) ? <RequirementDecisionEditor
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
        </Panel>

        <aside className="grid min-w-0 content-start gap-5 [&>*]:min-w-0 lg:sticky lg:top-[calc(var(--topbar-height)+24px)]">
        <Surface>
          <SurfaceHead title="岗位信息" />
          <dl className="m-0 mt-3 grid grid-cols-[72px_minmax(0,1fr)] gap-x-4 gap-y-2 text-12">
            <dt className="text-ink-muted">来源</dt>
            <dd className="m-0 text-ink">{role.source_kind === "platform" ? "系统推荐岗位" : "你添加的岗位"}</dd>
            {role.company ? <><dt className="text-ink-muted">公司</dt><dd className="m-0 text-ink">{role.company}</dd></> : null}
            {role.location ? <><dt className="text-ink-muted">地点</dt><dd className="m-0 text-ink">{role.location}</dd></> : null}
          </dl>
          {role.source_url ? <div className="mt-3 border-t border-line-quiet pt-3 text-12">
            <a className="text-action underline-offset-3 hover:underline" href={role.source_url} target="_blank" rel="noreferrer">查看招聘原页 ↗</a>
          </div> : null}
        </Surface>
        {focus.length ? <Panel title="还需要补充" headAction={<Button variant="link" asChild><Link href={profileHref}>补充个人背景</Link></Button>}>
          <div className="min-w-0 [overflow-wrap:anywhere]">
          {/* 只写编号和待办类型：正文在左侧同编号的那一行，重复一遍只会让人两边对照。 */}
          <ul className="m-0 my-2 list-none p-0">{focus.map((item) => <li className="flex items-baseline gap-x-3 py-1" key={item.line}>
            <span className="flex-none text-13 tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
            <span className="min-w-0 text-13 text-ink-secondary">{item.action}{item.detail ? `：${item.detail}` : ""}</span>
          </li>)}</ul>
          </div>
        </Panel> : null}
        </aside>
      </div>
      <RoleSourceDrawer
        open={drawerOpen}
        role={role}
        selectedLine={sourceDrawer?.sourceLine ?? null}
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

  /* 入口和已保存的答复必须落在右列（与诊断结论同列，读到问题就看到解法），
     展开后的表单占满整行——挤在 264px 的右列里写描述太窄。
     左列是 1fr 弹性宽度，不能用写死的偏移量对齐，所以这里复用与上方同一套栅格。
     内边距只加在表单上：加在 details 上会把入口从右列推偏 12px，展开前后位置不一致。 */
  const GRID = "grid min-w-0 grid-cols-1 gap-x-0 @min-[36rem]:grid-cols-[minmax(0,1fr)_minmax(0,264px)] @min-[36rem]:gap-x-8";
  const RIGHT = "col-start-1 @min-[36rem]:col-start-2";
  return <div className="mt-2 min-w-0 text-13">
    {/* 结论已经在上方状态行里写明（“你标记为暂不确定”）。这里原来又把标签重写一遍，
        同一件事在一行里出现两次；只有用户自己写的说明才值得单独占一块。 */}
    {decision.status ? (decision.detail ? <div className={GRID}>
      <p className={RIGHT + " m-0 mb-1 rounded-control bg-surface-row px-3 py-2 whitespace-pre-wrap [overflow-wrap:anywhere]"}>{decision.detail}</p>
    </div> : null) : decision.revision > 0 ? <div className={GRID}><p className={RIGHT + " mt-0 mb-2 text-ink-secondary"}>你对这条的答复已过期：岗位或个人背景在答复之后更新过，请重新确认。</p></div> : null}
    <details className="mt-1 rounded-control open:bg-surface-row" ref={details}>
      <summary className={GRID + " cursor-pointer list-none [&::-webkit-details-marker]:hidden"}>
        <span className={RIGHT + " inline-flex min-h-7 w-fit items-center text-12 text-action max-md:min-h-(--touch-min)"}>{decision.is_current ? "编辑我的情况" : "补充我的情况"}</span>
      </summary>
      <form className="px-3 pb-3" onSubmit={(event) => { event.preventDefault(); void save(); }}>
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
        {/* 置灰的按钮必须说明原因：这里唯一的主操作在选完之前点不动。 */}
        {!saving && !status ? <span className="ml-2 text-12 text-ink-muted">先选一项，才能保存。</span> : null}
        {!saving && status === "has_experience" && !detail.trim() ? <span className="ml-2 text-12 text-ink-muted">选「有相关经历」需要写一句你做过的事。</span> : null}
      </form>
    </details>
    {/* 保存反馈要和刚操作的那个入口放在一起；原来落在左列最下面，看着像另一条要求的内容。 */}
    {notice === "saved" ? <div className={GRID}><p className={RIGHT + " mt-1 mb-0 text-12 text-ink-secondary"} role="status">已保存</p></div> : null}
    {notice === "retry" ? <p className="mt-1 mb-0 text-ink-secondary" role="alert">暂时无法确认保存结果，请重试。</p> : null}
    {notice === "refresh" || notice === "conflict" ? <div className="mt-1 text-ink-secondary" role="alert">
      <p className="m-0 mb-1">{notice === "refresh" ? "已保存，请重新读取查看结果。" : "岗位、个人背景或记录已更新，请重新读取后再确认。"}</p>
      <button type="button" className={SOURCE_TRIGGER} onClick={onReload}>重新读取</button>
    </div> : null}
  </div>;
}

function formatSourceTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function RoleSourceDrawer({ open, role, selectedLine, onClose }: {
  open: boolean;
  role: RoleRecord;
  selectedLine: number | null;
  onClose: () => void;
}) {
  const highlighted = useRef<HTMLLIElement>(null);
  /* 打开抽屉时把高亮的那一行滚进视野：定位了却停在第一行，等于没定位。 */
  useEffect(() => {
    if (open && selectedLine) highlighted.current?.scrollIntoView({ block: "center" });
  }, [open, selectedLine]);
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
        <dt className="text-12 whitespace-normal text-ink-muted [overflow-wrap:anywhere]">{label}</dt><dd className="m-0 text-12 text-ink-secondary [overflow-wrap:anywhere]">{value}</dd>
      </div>)}
    </dl>
    {/* 定位到这里之后，用户要的是“在原文里看到这一条”，不是把同一句话再抄一遍：
        上方抄一次、下方完整原文里高亮一次，等于同一行出现两回。这里只留说明和原文里的高亮。 */}
    {selectedLine ? <p className="m-0 mb-4 rounded-control bg-action-tint px-3 py-2 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">
      已定位到原文第 {selectedLine} 行，下方高亮的那一行就是这条要求的出处。
    </p> : null}
    <section className="mt-6 [overflow-wrap:anywhere]" aria-label="完整岗位原文">
      <h3 className="m-0 mb-2 text-ink text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">完整岗位原文</h3>
      <ol className="m-0 grid gap-2 list-none p-0">
        {sourceLines.map((line, index) => {
          const lineNumber = index + 1;
          return <li
            className={"grid grid-cols-[86px_minmax(0,1fr)] gap-2 rounded-control px-2 py-2 " + (lineNumber === selectedLine ? "bg-action-tint" : "")}
            data-source-line={lineNumber}
            key={lineNumber}
            ref={lineNumber === selectedLine ? highlighted : undefined}
          >
            <span className="text-12 text-ink-secondary">第 {lineNumber} 行</span>
            <pre className="m-0 font-[inherit] text-13 leading-[1.55] whitespace-pre-wrap [overflow-wrap:anywhere]">{line}</pre>
          </li>;
        })}
      </ol>
    </section>
  </SideDrawer>;
}
