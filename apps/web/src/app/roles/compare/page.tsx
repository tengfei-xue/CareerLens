"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import PageHeader, { Surface, SurfaceHead } from "../../../components/ui/page-header";
import { EmptyState, ErrorNotice, InfoLine, LoadingRegion, PartialNotice } from "../../../components/ui/states";
import { Button } from "../../../components/ui/shadcn";
import { CheckboxRow } from "../../../components/ui/form";
import { cn } from "../../../components/ui/lib/utils";
import {
  RoleApiError,
  fetchRoleProfileComparison,
  fetchRoles,
  type RoleProfileComparison,
  type RoleRecord,
  type RoleRequirement,
} from "../../../lib/roles-api";
import { retryAfterSessionRace } from "../../../lib/session-retry";

const MIN_COMPARE = 2;
const MAX_COMPARE = 3;
const PICKER_SCROLL_AFTER = 8;

/* “profile” 是整页前提：没有个人背景就无法对照任何岗位。
   “role” 只影响单个岗位，其余岗位照常显示。 */
type Failure = "profile" | "role" | "service";

function roleLabel(role: RoleRecord): string {
  return role.company ? role.title + " · " + role.company : role.title;
}

function roleMeta(role: RoleRecord | undefined): string {
  if (!role) return "已不在当前岗位列表中";
  return [role.company || "公司未填写", role.location].filter(Boolean).join(" · ");
}

function requirementDetails(item: RoleRequirement): string[] {
  const entries = item.profile_entries.map((entry) => entry.title);
  const mentioned = item.skill_coverage?.filter((skill) => skill.mentioned).map((skill) => skill.name) ?? [];
  const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name) ?? [];
  const details: string[] = [];
  if (entries.length) details.push("背景里对应：" + entries.join("、"));
  else if (mentioned.length) details.push("经历里提到：" + mentioned.join("、"));
  if (unmentioned.length) details.push("还没提到：" + unmentioned.join("、"));
  return details;
}

export default function RolesComparePage() {
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [rolesFailed, setRolesFailed] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [comparisons, setComparisons] = useState<Record<string, RoleProfileComparison>>({});
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [failures, setFailures] = useState<Record<string, Failure>>({});
  const inFlight = useRef(new Set<string>());
  const rolesGeneration = useRef(0);

  const loadRoles = useCallback(async () => {
    const generation = ++rolesGeneration.current;
    setRolesFailed(false);
    try {
      const list = await retryAfterSessionRace(() => fetchRoles());
      if (generation !== rolesGeneration.current) return;
      setRoles(list);
      setSelected((current) => current.filter((id) => list.some((role) => role.id === id)));
    } catch {
      if (generation === rolesGeneration.current) setRolesFailed(true);
    }
  }, []);

  useEffect(() => {
    void loadRoles();
    return () => { rolesGeneration.current += 1; };
  }, [loadRoles]);

  const loadComparison = useCallback(async (id: string) => {
    if (inFlight.current.has(id)) return;
    inFlight.current.add(id);
    setLoading((current) => ({ ...current, [id]: true }));
    try {
      const data = await fetchRoleProfileComparison(id);
      setComparisons((current) => ({ ...current, [id]: data }));
      setFailures((current) => {
        if (!(id in current)) return current;
        const next = { ...current };
        delete next[id];
        return next;
      });
    } catch (cause) {
      const failure: Failure = cause instanceof RoleApiError && cause.code === "PROFILE_NOT_FOUND" ? "profile"
        : cause instanceof RoleApiError && cause.status === 404 ? "role"
        : "service";
      setFailures((current) => ({ ...current, [id]: failure }));
    } finally {
      inFlight.current.delete(id);
      setLoading((current) => ({ ...current, [id]: false }));
    }
  }, []);

  useEffect(() => {
    for (const id of selected) {
      if (comparisons[id] || failures[id] || inFlight.current.has(id)) continue;
      void loadComparison(id);
    }
  }, [selected, comparisons, failures, loadComparison]);

  const roleById = useMemo(() => new Map((roles ?? []).map((role) => [role.id, role])), [roles]);
  const enoughRoles = (roles?.length ?? 0) >= MIN_COMPARE;
  const profileMissing = selected.some((id) => failures[id] === "profile");
  const failedIds = selected.filter((id) => failures[id]);
  const columnIds = selected.filter((id) => comparisons[id] || loading[id]);
  const atLimit = selected.length >= MAX_COMPARE;
  const comparing = enoughRoles && selected.length >= MIN_COMPARE;

  function toggle(id: string, checked: boolean) {
    setSelected((current) => {
      if (!checked) return current.filter((item) => item !== id);
      return current.length >= MAX_COMPARE ? current : [...current, id];
    });
    if (checked) {
      // 重新勾选视为再试一次：清掉上次失败，让请求重新发出。
      setFailures((current) => {
        if (!(id in current)) return current;
        const next = { ...current };
        delete next[id];
        return next;
      });
    }
  }

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-5">
      <PageHeader
        title="岗位对比"
        note="选 2 到 3 个目标岗位，用同一份个人背景逐条对照，看清每个岗位已有多少经历对应、还缺哪些内容。"
        stats={roles ? [
          { label: "可对比岗位", value: roles.length, hint: "个" },
          { label: "已选", value: selected.length, hint: "/ " + MAX_COMPARE },
        ] : undefined}
      />

      {rolesFailed ? <ErrorNotice title="岗位列表没有取回" actions={<Button variant="secondary" type="button" onClick={() => void loadRoles()}>重新读取</Button>}>
        当前工作区的岗位没有取回，勾选和对照都还不能进行。
      </ErrorNotice> : null}
      {!roles && !rolesFailed ? <LoadingRegion label="正在读取目标岗位…" /> : null}

      {roles && !enoughRoles ? <EmptyState level={2} title="至少需要 2 个岗位才能对比"
        actions={<Button asChild><Link href="/roles?view=saved">去添加岗位</Link></Button>}>
        当前工作区只有 {roles.length} 个岗位。再添加一个目标岗位后，就能并排看两个岗位的要求与你的经历对照。
      </EmptyState> : null}

      {roles && enoughRoles ? <Surface labelledBy="compare-picker-title">
        <SurfaceHead
          id="compare-picker-title"
          title="选择对比岗位"
          note="勾选要并排对照的岗位，最多 3 个；取消勾选即可移出对比。"
        />
        <div
          className={cn("flex min-w-0 flex-col", roles.length > PICKER_SCROLL_AFTER && "max-h-[420px] overflow-y-auto")}
          role="group"
          aria-label="选择对比岗位"
        >
          {roles.map((role) => {
            const checked = selected.includes(role.id);
            return <CheckboxRow
              key={role.id}
              checked={checked}
              disabled={!checked && atLimit}
              onChange={(next) => toggle(role.id, next)}
              label={roleLabel(role)}
              className={cn(
                "w-full items-start gap-3 border-b border-line-quiet py-3 last:border-b-0",
                checked && "bg-surface-row",
                !checked && atLimit && "cursor-not-allowed opacity-60",
              )}
            >
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="text-14 leading-[1.4] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{role.title}</span>
                <span className="text-12 text-ink-muted">{roleMeta(role)}</span>
              </span>
            </CheckboxRow>;
          })}
        </div>
        {atLimit && roles.length > MAX_COMPARE ? <p className="m-0 mt-3 text-12 text-ink-muted">已选满 3 个岗位。取消其中一个后可以换成别的岗位。</p> : null}
      </Surface> : null}

      {roles && enoughRoles ? <section aria-label="岗位对照结果" className="flex min-w-0 flex-col gap-4">
        {selected.length === 0 ? <EmptyState level={2} title="还没有选择岗位"
          actions={<Button type="button" onClick={() => setSelected(roles.slice(0, MIN_COMPARE).map((role) => role.id))}>对比最近添加的 2 个岗位</Button>}>
          勾选上方 2 到 3 个岗位，这里会并排显示每个岗位的要求与你个人背景的对照。
        </EmptyState> : null}

        {selected.length === 1 ? <EmptyState level={2} title="再选 1 个岗位">
          对比至少需要 2 个岗位，最多 3 个。
        </EmptyState> : null}

        {comparing && profileMissing ? <EmptyState level={2} title="先完善个人背景"
          actions={<Button asChild><Link href="/profile">前往个人背景</Link></Button>}>
          保存工作、项目或教育经历后，系统才能逐项对照岗位要求。
        </EmptyState> : null}

        {comparing && !profileMissing && columnIds.length ? <div className={cn(
          "grid min-w-0 items-start gap-5 grid-cols-1",
          selected.length >= 3 ? "lg:grid-cols-3" : "lg:grid-cols-2",
        )}>
          {columnIds.map((id) => {
            const role = roleById.get(id);
            const comparison = comparisons[id];
            return <Surface key={id} labelledBy={"compare-role-" + id} className="compare-role-column flex min-w-0 flex-col">
              <SurfaceHead
                id={"compare-role-" + id}
                title={<Link className="text-ink no-underline hover:text-action" href={"/roles/" + encodeURIComponent(id)}>{role?.title ?? "已不在列表中的岗位"}</Link>}
                note={roleMeta(role)}
              />
              {!comparison ? <LoadingRegion label="正在对照这个岗位…" rows={4} /> : <ComparisonColumn comparison={comparison} />}
              <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line-quiet pt-4">
                <Button size="sm" variant="secondary" asChild><Link href={"/research/new?roleId=" + encodeURIComponent(id)}>开始准备</Link></Button>
                <Button size="sm" variant="link" asChild><Link href={"/roles/" + encodeURIComponent(id)}>查看岗位详情</Link></Button>
              </div>
            </Surface>;
          })}
        </div> : null}

        {comparing && !profileMissing && failedIds.length ? <div className="flex min-w-0 flex-col items-start gap-2">
          <PartialNotice>
            {failedIds.map((id) => {
              const role = roleById.get(id);
              const reason = failures[id] === "role" ? "已归档或不可用" : "对照数据没有取回";
              return (role?.title ?? "已不在列表中的岗位") + "：" + reason;
            }).join("；")}。
          </PartialNotice>
          <Button variant="secondary" size="sm" type="button" onClick={() => { for (const id of failedIds) void loadComparison(id); }}>重新读取</Button>
        </div> : null}

        {comparing && !profileMissing && columnIds.length ? <InfoLine>
          “个人背景暂未提及”只表示你的背景里没有写到这一项，不代表你不具备；补充个人背景后这里会更新。
        </InfoLine> : null}
      </section> : null}
    </div>
  );
}

function ComparisonColumn({ comparison }: { comparison: RoleProfileComparison }) {
  const requirements = comparison.requirements;
  const covered = requirements.filter((item) => item.status === "related_background").length;
  const stats = [
    { label: "岗位要求", value: requirements.length },
    { label: "经历有对应", value: covered },
    { label: "背景暂未提及", value: requirements.length - covered },
  ];
  return <>
    <dl className="m-0 flex min-w-0 flex-wrap items-baseline gap-x-6 gap-y-2 border-b border-line-quiet pb-4">
      {stats.map((stat) => <div className="flex min-w-0 items-baseline gap-1.5" key={stat.label}>
        <dt className="text-12 leading-[1.5] text-ink-muted">{stat.label}</dt>
        <dd className="m-0 text-16 leading-[1.4] font-(--weight-section) tabular-nums text-ink">{stat.value}</dd>
      </div>)}
    </dl>
    {requirements.length ? <ol className="m-0 grid min-w-0 list-none p-0">
      {requirements.map((item) => {
        const matched = item.status === "related_background";
        const details = requirementDetails(item);
        return <li className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-2 border-b border-line-quiet py-3 last:border-b-0" key={item.line}>
          <span className="text-12 leading-[1.55] tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
          <div className="min-w-0">
            <p className="m-0 text-14 leading-[1.55] text-ink [overflow-wrap:anywhere]">{item.text}</p>
            <p className="m-0 mt-1.5 flex items-center gap-2">
              <span className={cn("size-1.5 flex-none rounded-full", matched ? "bg-success" : "bg-ink-muted")} aria-hidden="true" />
              <span className="text-12 text-ink-secondary">{matched ? "经历有对应" : "个人背景暂未提及"}</span>
            </p>
            {details.length ? <p className="m-0 mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-12 leading-[1.5] text-ink-muted">
              {details.map((detail) => <span key={detail}>{detail}</span>)}
            </p> : null}
          </div>
        </li>;
      })}
    </ol> : <p className="m-0 py-3 text-13 text-ink-muted">岗位描述中暂未识别到逐项要求。</p>}
  </>;
}