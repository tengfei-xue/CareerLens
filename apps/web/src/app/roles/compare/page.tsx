"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import PageHeader, { Surface, SurfaceHead } from "../../../components/ui/page-header";
import { EmptyState, ErrorNotice, InfoLine, LoadingRegion } from "../../../components/ui/states";
import { Button } from "../../../components/ui/shadcn";
import { CheckboxRow } from "../../../components/ui/form";
import { SearchInput } from "../../../components/ui/toolbar";
import { SegmentedGroup, segmentedItemClass } from "../../../components/ui/segmented";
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
import { compareSelectionSearch, MAX_COMPARE_ROLES, MIN_COMPARE_ROLES, readCompareSelection } from "../../../lib/compare-selection";

const MIN_COMPARE = MIN_COMPARE_ROLES;
const MAX_COMPARE = MAX_COMPARE_ROLES;
/* 岗位多到一行放不下时才出现搜索，避免小工作区多一个用不上的输入框。 */
const SEARCH_AFTER = 8;

type Failure = "profile" | "role" | "slow" | "service";
type DetailFilter = "all" | "missing";

/* has-checked: 编译成 :has(:checked)，只匹配原生 <input>；CheckboxRow 用的是 Radix 的
   <button role="checkbox">，所以选中态一条都没生效。改用 CheckboxRow 按选中状态写在
   label 自己身上的 data-checked（data-checked: 变体自匹配）。
   原 [&_span]:text-13 会把卡内岗位名和公司名一起压成 13px，两行同字号，看不出主次——
   卡片自己声明的 text-14 / text-12 才是对的。 */
const ROLE_CHIP = "rounded-control border border-line-strong bg-paper px-3 py-2 transition-colors hover:border-action/40 data-checked:border-action data-checked:bg-action-tint";

function roleMeta(role: RoleRecord | undefined): string {
  if (!role) return "已不在当前岗位列表中";
  return [role.company || "公司未填写", role.location].filter(Boolean).join(" · ");
}

function roleLabel(role: RoleRecord): string {
  return role.company ? role.title + " · " + role.company : role.title;
}

function coverage(comparison: RoleProfileComparison): number | null {
  const total = comparison.requirements.length;
  if (!total) return null;
  return Math.round((comparison.requirements.filter((item) => item.status === "related_background").length / total) * 100);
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

/* 补充背景时带上回对比页的地址：用户改完个人背景回来，必须还在对比刚才那几个岗位，
   而不是被换成另一组默认选中的岗位。 */
function profileHref(roleId: string, returnTo: string): string {
  return "/profile?" + new URLSearchParams({ comparisonRole: roleId, returnTo });
}

function failureText(failure: Failure): string {
  if (failure === "role") return "岗位已归档或不可用";
  if (failure === "slow") return "对照结果响应太慢，服务器还在计算";
  return "对照数据没有取回";
}

/* 读超时不是数据丢了，是服务器还没算完：两类失败给用户的下一步不一样，
   说成「没有取回」会让用户以为这个岗位对照不了。 */
function isTimeout(cause: unknown): boolean {
  const name = cause instanceof Error ? cause.name : "";
  return name === "TimeoutError"
    || (name === "AbortError" && /timed?\s*out/i.test(cause instanceof Error ? cause.message : ""));
}

export default function RolesComparePage() {
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [rolesFailed, setRolesFailed] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [comparisons, setComparisons] = useState<Record<string, RoleProfileComparison>>({});
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [failures, setFailures] = useState<Record<string, Failure>>({});
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<DetailFilter>("all");
  const inFlight = useRef(new Set<string>());
  const rolesGeneration = useRef(0);
  const hydrated = useRef(false);

  /* 选中项同步进地址栏（replaceState 不触发路由变化）：刷新、分享、返回都能回到同一组对比。
     岗位列表读回来之前不能同步：那时选中项还是空的，会把地址栏里记着的选择抹掉，
     结果就是「返回对比」之后选中的岗位被换成默认那两个。 */
  useEffect(() => {
    if (!hydrated.current) return;
    const search = compareSelectionSearch(selected);
    const next = window.location.pathname + search;
    if (window.location.search !== search) window.history.replaceState(null, "", next);
  }, [selected]);

  const loadRoles = useCallback(async () => {
    const generation = ++rolesGeneration.current;
    setRolesFailed(false);
    try {
      const list = await retryAfterSessionRace(() => fetchRoles());
      if (generation !== rolesGeneration.current) return;
      setRoles(list);
      hydrated.current = true;
      /* 来到这一页的人就是要对比：岗位够两个时直接选上最近添加的两个，
         不要求用户先点两次才出结果。用户仍然可以移出或换成别的岗位。 */
      setSelected((current) => {
        const kept = current.filter((id) => list.some((role) => role.id === id));
        /* 地址栏里记着的选择优先：用户是带着「刚才那组对比」回来的。 */
        const fromUrl = current.length ? [] : readCompareSelection(window.location.search)
          .filter((id) => list.some((role) => role.id === id));
        if (fromUrl.length) return fromUrl;
        if (kept.length || list.length < MIN_COMPARE) return kept;
        return list.slice(0, MIN_COMPARE).map((role) => role.id);
      });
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
        : isTimeout(cause) ? "slow"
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
  const visibleRoles = useMemo(() => {
    const list = roles ?? [];
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return list;
    return list.filter((role) => role.title.toLocaleLowerCase().includes(needle) || (role.company ?? "").toLocaleLowerCase().includes(needle));
  }, [roles, query]);

  const enoughRoles = (roles?.length ?? 0) >= MIN_COMPARE;
  // 选了岗位就显示结果区：只剩 1 个时保留已选行并提示再选 1 个，
  // 否则用户取消一个岗位后整块消失，看不出刚才选过什么。
  const hasSelection = enoughRoles && selected.length > 0;
  const profileMissing = selected.some((id) => failures[id] === "profile");
  const atLimit = selected.length >= MAX_COMPARE;
  const readyIds = selected.filter((id) => comparisons[id]);
  const missingTotal = readyIds.reduce((total, id) => total + comparisons[id]!.requirements.filter((item) => item.status === "not_mentioned").length, 0);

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

  const returnTo = "/roles/compare" + compareSelectionSearch(selected);

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-6">
      <PageHeader
        title="岗位对比"
        note="选 2 到 3 个目标岗位，用同一份个人背景逐条对照，看清每个岗位已有多少经历对应、还缺哪些内容。"
        stats={roles ? [{ label: "可对比岗位", value: roles.length, hint: "个" }] : undefined}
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
          note="点击岗位即可加入或移出对比，最多 3 个。"
          action={selected.length === 0
            ? <Button variant="secondary" size="sm" type="button" onClick={() => setSelected(roles.slice(0, MIN_COMPARE).map((role) => role.id))}>对比最近添加的 2 个岗位</Button>
            : undefined}
        />
        {roles.length > SEARCH_AFTER ? <div className="pb-3">
          <SearchInput fluid value={query} onChange={setQuery} placeholder="搜索岗位或公司" label="搜索岗位或公司" />
        </div> : null}
        <div className="flex min-w-0 flex-wrap gap-2" role="group" aria-label="选择对比岗位">
          {visibleRoles.map((role) => {
            const checked = selected.includes(role.id);
            return <CheckboxRow
              key={role.id}
              checked={checked}
              disabled={!checked && atLimit}
              onChange={(next) => toggle(role.id, next)}
              label={roleLabel(role)}
              className={cn(ROLE_CHIP, !checked && atLimit && "cursor-not-allowed opacity-60")}
            >
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="text-14 leading-[1.4] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{role.title}</span>
                <span className="text-12 text-ink-muted">{roleMeta(role)}</span>
              </span>
            </CheckboxRow>;
          })}
        </div>
        {visibleRoles.length === 0 ? <p className="m-0 pt-3 text-13 text-ink-muted" role="status">没有匹配的岗位。</p> : null}
        <p className="m-0 mt-3 text-12 text-ink-muted" role="status">
          {selected.length === 0 ? "还没有选择岗位，至少选 2 个。"
            : selected.length === 1 ? "已选 1 个，再选 1 个就能开始对比。"
            : atLimit ? "已选满 3 个岗位；移出一个后可以换成别的岗位。"
            : `已选 ${selected.length} 个，还可以再加 ${MAX_COMPARE - selected.length} 个。`}
        </p>
      </Surface> : null}

      {hasSelection && profileMissing ? <EmptyState level={2} title="先完善个人背景"
        actions={<Button asChild><Link href="/profile">前往个人背景</Link></Button>}>
        保存工作、项目或教育经历后，系统才能逐项对照岗位要求。
      </EmptyState> : null}

      {hasSelection && !profileMissing ? <section aria-label="岗位对比总览" className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
          <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">对比总览</h2>
        </div>
        <Surface flush className="compare-overview-surface overflow-x-auto">
          {/* table-fixed + 百分比列宽：原来按内容自动分列时，「覆盖情况」里固定 9rem 的进度条
              比分到的列还宽，会压进「操作」列，把「开始准备」按钮裁掉并逼出横向滚动条。
              列宽改成按比例分配，并把数字列的左右内边距收窄，保证表头文字和按钮都放得下。 */}
          <table className="compare-overview w-full min-w-[44rem] table-fixed border-collapse text-left">
            <thead>
              <tr className="border-b border-line-quiet">
                <th scope="col" className="w-[29%] py-3 pl-6 pr-3 text-12 font-normal text-ink-muted">岗位</th>
                <th scope="col" className="w-[10%] px-3 py-3 text-12 font-normal text-ink-muted">岗位要求</th>
                <th scope="col" className="w-[12%] px-3 py-3 text-12 font-normal text-ink-muted">经历有对应</th>
                <th scope="col" className="w-[13%] px-3 py-3 text-12 font-normal text-ink-muted">背景暂未提及</th>
                <th scope="col" className="w-[19%] px-3 py-3 text-12 font-normal text-ink-muted">全部要求覆盖率</th>
                <th scope="col" className="w-[17%] py-3 pl-3 pr-6 text-right text-12 font-normal text-ink-muted">操作</th>
              </tr>
            </thead>
            <tbody>
              {selected.map((id) => {
                const role = roleById.get(id);
                const comparison = comparisons[id];
                const failure = failures[id];
                const percent = comparison ? coverage(comparison) : null;
                const missing = comparison ? comparison.requirements.filter((item) => item.status === "not_mentioned").length : 0;
                const matched = comparison ? comparison.requirements.length - missing : 0;
                return <tr className="border-b border-line-quiet last:border-b-0" key={id}>
                  <th scope="row" className="py-3.5 pl-6 pr-3 align-top font-normal">
                    <Link className="inline-flex min-h-7 items-center text-15 leading-[1.4] font-(--weight-control) text-ink no-underline hover:text-action-hover" href={"/roles/" + encodeURIComponent(id)}>{role?.title ?? "已不在列表中的岗位"}</Link>
                    <span className="mt-0.5 block text-12 text-ink-muted">{roleMeta(role)}</span>
                  </th>
                  {comparison ? <>
                    <td className="px-3 py-3.5 align-top text-15 tabular-nums text-ink">{comparison.requirements.length}</td>
                    <td className="px-3 py-3.5 align-top text-15 tabular-nums text-ink">{matched}</td>
                    <td className="px-3 py-3.5 align-top text-15 tabular-nums text-ink">{missing}</td>
                    <td className="px-3 py-3.5 align-top">
                      {percent === null ? <span className="text-13 text-ink-muted">没有可对照的要求</span> : <span className="flex min-w-0 items-center gap-2.5">
                        <span className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-pill bg-surface-muted" aria-hidden="true">
                          <span className="block h-full rounded-pill bg-action" style={{ width: percent + "%" }} />
                        </span>
                        <span className="w-9 flex-none text-13 tabular-nums text-ink-secondary">{percent}%</span>
                      </span>}
                    </td>
                    <td className="py-3.5 pl-3 pr-6 text-right align-top">
                      <Button size="sm" variant="secondary" asChild><Link href={"/research/new?roleId=" + encodeURIComponent(id)}>开始准备</Link></Button>
                    </td>
                  </> : <td colSpan={5} className="py-3.5 pl-4 pr-6 align-top">
                    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                      <span className="text-13 text-ink-secondary" role={failure ? "alert" : "status"}>
                        {failure ? failureText(failure) : "正在对照这个岗位…"}
                      </span>
                      {failure ? <Button size="sm" variant="secondary" type="button" onClick={() => void loadComparison(id)}>重新读取</Button> : null}
                    </div>
                  </td>}
                </tr>;
              })}
            </tbody>
          </table>
        </Surface>
      </section> : null}

      {hasSelection && !profileMissing && readyIds.length ? <section aria-label="岗位要求明细" className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
          <div className="min-w-0">
            <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">要求明细</h2>
            <p className="m-0 mt-1.5 text-15 leading-[1.6] text-ink-secondary">逐条看每个岗位的要求，以及你的背景里有没有对应内容。</p>
          </div>
          <SegmentedGroup label="明细筛选">
            <button type="button" aria-pressed={filter === "all"} className={segmentedItemClass(filter === "all", "cursor-pointer")} onClick={() => setFilter("all")}>全部</button>
            <button type="button" aria-pressed={filter === "missing"} className={segmentedItemClass(filter === "missing", "cursor-pointer")} onClick={() => setFilter("missing")}>只看背景暂未提及{missingTotal ? <span className="tabular-nums text-ink-muted">{missingTotal}</span> : null}</button>
          </SegmentedGroup>
        </div>
        <div className={cn(
          "grid min-w-0 items-start gap-5 grid-cols-1",
          readyIds.length >= 3 ? "lg:grid-cols-3" : "lg:grid-cols-2",
        )}>
          {readyIds.map((id) => {
            const role = roleById.get(id);
            const comparison = comparisons[id]!;
            const requirements = filter === "missing"
              ? comparison.requirements.filter((item) => item.status === "not_mentioned")
              : comparison.requirements;
            return <Surface key={id} labelledBy={"compare-role-" + id} className="compare-role-column flex min-w-0 flex-col">
              <SurfaceHead
                id={"compare-role-" + id}
                title={role?.title ?? "已不在列表中的岗位"}
                note={roleMeta(role)}
                action={<span className="text-12 tabular-nums text-ink-muted">{requirements.length} 项</span>}
              />
              {requirements.length ? <ol className="m-0 grid min-w-0 list-none p-0">
                {requirements.map((item) => {
                  const matched = item.status === "related_background";
                  const details = requirementDetails(item);
                  return <li className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-2 border-b border-line-quiet py-3 last:border-b-0" key={item.line}>
                    <span className="text-12 leading-[1.55] tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
                    <div className="min-w-0">
                      <p className="m-0 text-14 leading-[1.55] text-ink [overflow-wrap:anywhere]">{item.text}</p>
                      {/* 状态、补充入口、说明原来挤在同一个 flex-wrap 里：说明短时和状态同排，
                          说明长时换到下一行，同一个列表里出现两种位置。拆成两行固定结构后，
                          每条要求的状态都在同一位置。 */}
                      <p className="m-0 mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-12 leading-[1.5]">
                        <span className="inline-flex flex-none items-center gap-1.5 text-ink-secondary">
                          <span className={cn("size-1.5 flex-none rounded-full", matched ? "bg-success" : "bg-ink-muted")} aria-hidden="true" />
                          {matched ? "经历有对应" : "背景暂未提及"}
                        </span>
                        {!matched ? <Link className="inline-flex min-h-7 flex-none items-center text-action-text underline-offset-3 hover:underline" href={profileHref(id, returnTo)}>补充背景</Link> : null}
                      </p>
                      {details.length ? (
                        <p className="m-0 mt-0.5 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-12 leading-[1.5] text-ink-muted">
                          {details.map((detail) => <span key={detail}>{detail}</span>)}
                        </p>
                      ) : null}
                    </div>
                  </li>;
                })}
              </ol> : <p className="m-0 py-3 text-13 text-ink-muted">
                {filter === "missing" ? "这个岗位没有背景暂未提及的要求。" : "岗位描述中暂未识别到逐项要求。"}
              </p>}
            </Surface>;
          })}
        </div>
        <InfoLine>
          “背景暂未提及”只表示你的背景里没有写到这一项，不代表你不具备；补充个人背景后这里会更新。
        </InfoLine>
      </section> : null}
    </div>
  );
}
