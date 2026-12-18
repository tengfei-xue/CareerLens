"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import PageHeader, { SectionHead, Surface } from "../../components/ui/page-header";
import SideDrawer from "../../components/ui/overlays";
import { useConfirm } from "../../components/ui/use-confirm";
import Icon from "../../components/ui/icon";
import { Button } from "../../components/ui/shadcn";
import { SearchInput } from "../../components/ui/toolbar";
import RoleRecommendations from "../../components/role-recommendations";
import { CheckboxRow, TextAreaField, TextField } from "../../components/ui/form";
import { Callout, EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { SegmentedGroup, segmentedItemClass, tabBarGroupClass, tabBarItemClass } from "../../components/ui/segmented";
import { ListRow, RowActions } from "../../components/ui/list-row";
import { readRoles, deleteRole, type RoleSnapshot } from "../../lib/roles";
import { fetchJobIntent, fetchRole, fetchRoles, parseRoleUrl, RoleApiError, roleDraftSaveHint, saveRole as saveRoleApi, type JobIntentSuggestion, roleDiscoverySourceName, type RoleRecord } from "../../lib/roles-api";
import { EMPTY_PROFILE, fetchProfile, ProfileApiError, saveProfile, type PersonalProfile, type ProfileSnapshot } from "../../lib/profile-api";
import { joinPreference, splitPreference, togglePreference } from "../../lib/job-preference";
import { retryAfterSessionRace } from "../../lib/session-retry";
import { rememberListQuery } from "../../lib/list-return";

type Draft = { id: string; revision: number; title: string; company: string; location: string; text: string; url: string; sourceKind: RoleRecord["source_kind"]; legacyId?: string };
type Tab = "recommended" | "saved";
const SEGMENT = "cursor-pointer disabled:cursor-not-allowed disabled:opacity-60";
const CITY_OPTIONS = [
  "北京", "上海", "广州", "深圳", "杭州", "成都", "南京", "武汉", "西安", "苏州",
  "重庆", "天津", "长沙", "郑州", "合肥", "无锡", "宁波", "厦门", "青岛", "大连",
];
const DIRECTION_OPTIONS = ["Java 后端工程师", "AI Agent开发", "前端工程师", "Python 后端工程师", "测试开发工程师", "数据分析师", "算法工程师", "产品经理"];
/* CheckboxRow 用 Radix <button role="checkbox">，has-checked: 匹配不到；
   改用 CheckboxRow 按选中状态写在 label 上的 data-checked。 */
const PICK_OPTION = "rounded-control border border-line-strong bg-paper px-3 py-2 data-checked:border-action data-checked:bg-action-tint [&_span]:text-13";
const PICK_GROUP = "grid gap-2";
const PICK_GROUP_LABEL = "text-12 font-(--weight-control) text-ink-secondary";
const PICK_GROUP_ITEMS = "flex flex-wrap gap-2";
const PICK_PANEL = "grid gap-4 rounded-card border border-line-quiet bg-surface-row p-5";
const PICK_ACTIONS = "flex flex-wrap items-center gap-2 border-t border-line-quiet pt-4";
const DIRECTION_GROUPS = [
  { label: "技术", items: ["Java 后端工程师", "Python 后端工程师", "前端工程师", "算法工程师", "测试开发工程师", "AI Agent开发"] },
  { label: "数据与产品", items: ["数据分析师", "产品经理"] },
];
function toDraft(role: RoleRecord): Draft {
  return { id: role.id, revision: role.revision, title: role.title, company: role.company ?? "", location: role.location ?? "", text: role.description, url: role.source_url ?? "", sourceKind: role.source_kind };
}

export default function RolesPage() {
  return <Suspense fallback={<LoadingRegion label="正在读取目标岗位…" />}><RolesWorkspace /></Suspense>;
}

function RolesWorkspace() {
  const searchParams = useSearchParams();
  const viewParam = searchParams.get("view");
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  // 没有显式指定页签时按上下文决定：已经有岗位就打开「我的岗位」，
  // 而不是让用户先面对一个空的等待面板再自己去找列表。
  const [tabChoice, setTabChoice] = useState<Tab | null>(null);
  const tab: Tab = tabChoice ?? (viewParam === "saved" || viewParam === "recommended" ? viewParam : roles?.length ? "saved" : "recommended");

  function setTab(next: Tab) {
    setTabChoice(next);
    const params = new URLSearchParams(window.location.search);
    params.set("view", next);
    const query = params.toString();
    window.history.replaceState(null, "", query ? "/roles?" + query : "/roles");
  }

  const [legacy, setLegacy] = useState<RoleSnapshot[]>([]);
  const [archived, setArchived] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [savedRoleId, setSavedRoleId] = useState<string | null>(null);
  const [profile, setProfile] = useState<PersonalProfile | null>(null);
  const [profileReady, setProfileReady] = useState(false);
  const [profileUnavailable, setProfileUnavailable] = useState(false);
  const [cityEditing, setCityEditing] = useState(false);
  const [cityDraft, setCityDraft] = useState<string[]>([]);
  const [cityQuery, setCityQuery] = useState("");
  const [citySaving, setCitySaving] = useState(false);
  const [cityError, setCityError] = useState<string | null>(null);
  const [directionEditing, setDirectionEditing] = useState(false);
  const [directionDraft, setDirectionDraft] = useState<string[]>([]);
  const [jobIntent, setJobIntent] = useState<JobIntentSuggestion | null>(null);
  const [jobIntentReady, setJobIntentReady] = useState(false);
  const [jobIntentError, setJobIntentError] = useState(false);
  const [jobIntentRefresh, setJobIntentRefresh] = useState(0);
  const [query, setQuery] = useState("");
  /* 搜索词写进地址栏：用户点进某个岗位看完再返回，列表要回到原来的筛选结果，
     而不是回到一份空白列表。 */
  useEffect(() => {
    const saved = new URLSearchParams(window.location.search).get("q");
    if (saved) setQuery(saved);
  }, []);
  function rememberQuery(value: string) {
    setQuery(value);
    const params = new URLSearchParams(window.location.search);
    if (value.trim()) params.set("q", value.trim()); else params.delete("q");
    const search = params.toString();
    window.history.replaceState(null, "", search ? "/roles?" + search : "/roles");
    /* 地址栏替换不会触发外层路由的重新读取，所以由本页自己把当前查询串
       记给返回入口用；记不上只影响返回时的筛选恢复，不影响筛选本身。 */
    rememberListQuery(search ? "/roles?" + search : "/roles");
  }
  const [draft, setDraft] = useState<Draft | null>(null);
  const [manual, setManual] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [parsing, setParsing] = useState(false);
  const [parseNotice, setParseNotice] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const initialDraft = useRef("");
  const saveIdentity = useRef<{ payload: string; requestId: string } | null>(null);
  const actionIds = useRef(new Map<string, string>());
  const busy = useRef(false);
  const focusPreview = useRef(false);

  useEffect(() => {
    if (manual && !parsing && focusPreview.current) {
      document.getElementById("role-title")?.focus();
      focusPreview.current = false;
    }
  }, [manual, parsing]);

  useEffect(() => {
    let active = true;
    setLegacy(readRoles());
    setProfileReady(false);
    setJobIntentReady(false);
    setJobIntentError(false);
    void (async () => {
      let profileSnapshot: ProfileSnapshot | null = null;
      let suggestion: JobIntentSuggestion | null = null;
      let profileFailed = false;
      let intentFailed = false;
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const [profileResult, intentResult] = await Promise.allSettled([
          retryAfterSessionRace(fetchProfile),
          retryAfterSessionRace(fetchJobIntent),
        ]);
        if (profileResult.status === "fulfilled") profileSnapshot = profileResult.value;
        else {
          profileSnapshot = null;
          suggestion = null;
          profileFailed = true;
          break;
        }
        if (intentResult.status === "rejected") {
          suggestion = null;
          intentFailed = true;
          break;
        }
        if (profileSnapshot.revision === intentResult.value.profile_revision) {
          suggestion = intentResult.value;
          break;
        }
        suggestion = null;
      }
      if (active) {
        setProfile(profileSnapshot?.content ?? null);
        setProfileUnavailable(profileFailed);
        setJobIntent(suggestion);
        setJobIntentError(intentFailed || !suggestion);
        setProfileReady(true);
        setJobIntentReady(true);
      }
    })();
    return () => { active = false; };
  }, [jobIntentRefresh]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setListError(null);
    void retryAfterSessionRace(() => fetchRoles(archived)).then((saved) => { if (active) setRoles(saved); }).catch(() => {
      if (active) setListError("暂时无法读取岗位。已显示的内容保留上次读取结果，请重试。");
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [archived, refresh]);

  const { confirm, dialog: confirmDialog } = useConfirm();
  const closeDraft = useCallback(() => {
    if (busy.current) return;
    void (async () => {
      if (draft && JSON.stringify(draft) !== initialDraft.current && !(await confirm({
        title: "放弃未保存的岗位修改？",
        description: "当前填写的岗位信息还没有保存，关闭后会丢失。",
        confirmLabel: "放弃修改",
        danger: true,
      }))) return;
      setDraft(null);
      setParseNotice(null);
    })();
  }, [draft, confirm]);

  const visible = useMemo(() => {
    const list = roles ?? [];
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return list;
    return list.filter((role) => role.title.toLocaleLowerCase().includes(needle) || (role.company ?? "").toLocaleLowerCase().includes(needle));
  }, [roles, query]);

  const saveHint = draft ? roleDraftSaveHint(initialDraft.current, draft, draft.revision === 0) : "";

  async function save() {
    if (!draft || busy.current) return;
    if (saveHint) return;
    if (!draft.title.trim() || !draft.text.trim()) {
      setError("请填写岗位名称和岗位要求。");
      return;
    }
    if (draft.url.trim()) {
      try {
        const url = new URL(draft.url.trim());
        if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw new Error();
      } catch {
        setError("请输入有效的 HTTP 或 HTTPS 招聘链接。");
        return;
      }
    }
    busy.current = true;
    setSaving(true);
    setError(null);
    setConflict(false);
    const content = {
      id: draft.id, expected_revision: draft.revision,
      title: draft.title.trim(), company: draft.company.trim() || null,
      location: draft.location.trim() || null,
      source_kind: draft.url.trim() ? "user_url" as const : "manual" as const,
      source_url: draft.url.trim() || null, description: draft.text.trim(),
    };
    const payload = JSON.stringify(content);
    if (saveIdentity.current?.payload !== payload) saveIdentity.current = { payload, requestId: crypto.randomUUID() };
    try {
      const savedRole = await saveRoleApi({ ...content, request_id: saveIdentity.current.requestId });
      if (draft.legacyId) setLegacy(deleteRole(draft.legacyId));
      saveIdentity.current = null;
      setDraft(null);
      setTab("saved");
      setArchived(false);
      setRoles(null);
      setRefresh((value) => value + 1);
      setNotice("岗位已保存至当前工作区。");
      setSavedRoleId(savedRole.id);
    } catch (cause) {
      const isConflict = cause instanceof RoleApiError && cause.status === 409;
      setConflict(isConflict);
      setError(isConflict
        ? "这个岗位已在其他位置更新。请刷新岗位列表后再编辑。"
        : "保存失败，岗位内容尚未同步。请检查服务连接后重试。");
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }

  async function parseLink() {
    if (!draft || busy.current) return;
    if (!draft.url.trim()) {
      setError("请先粘贴招聘页面链接。");
      return;
    }
    if ((draft.title || draft.company || draft.location || draft.text) &&
        !(await confirm({
          title: "重新解析这个链接？",
          description: "已填写的岗位名称、公司、地点和岗位要求会被解析结果替换。",
          confirmLabel: "重新解析",
        }))) return;
    busy.current = true;
    setParsing(true);
    focusPreview.current = true;
    setError(null);
    setParseNotice(null);
    try {
      const parsed = await parseRoleUrl(draft.url.trim());
      setDraft((current) => current ? {
        ...current,
        title: parsed.title,
        company: parsed.company ?? "",
        location: parsed.location ?? "",
        text: parsed.description,
        sourceKind: "user_url",
      } : current);
      setManual(true);
      setParseNotice("已读取岗位信息。请检查标题、公司和完整岗位要求，补充缺项后保存。");
    } catch (cause) {
      const reasons: Record<string, string> = {
        UNSUPPORTED_URL: "暂只支持牛客的 HTTPS 公开岗位链接。",
        ROBOTS_DISALLOWED: "招聘平台不允许自动读取此页面，请手动填写岗位信息。",
        ROBOTS_UNAVAILABLE: "暂时无法核实招聘平台的页面访问规则，请手动填写岗位信息。",
        REDIRECT_DENIED: "页面发生跳转，请打开招聘页面后复制最终链接。",
        JOB_UNAVAILABLE: "岗位已下架或链接已失效。",
        SOURCE_TIMEOUT: "招聘页面读取超时。",
        JOB_DETAILS_NOT_FOUND: "未找到完整职位信息，页面可能需要登录或无法公开读取。",
        MULTIPLE_JOBS_FOUND: "此页面包含多个岗位，请复制单个职位的详情链接。",
        JOB_DETAILS_TOO_LONG: "职位内容超出导入上限，请手动整理岗位要求。",
        ROLE_PARSE_RATE_LIMITED: "读取岗位链接过于频繁，请稍后再试。",
        ROLE_PARSE_RATE_LIMIT_UNAVAILABLE: "岗位链接读取服务暂时不可用。",
      };
      const reason = cause instanceof RoleApiError && cause.code ? reasons[cause.code] : null;
      setError((reason ?? "暂时无法读取该招聘页面。") + "链接和已有内容已保留，你可以手动填写继续。");
      setManual(true);
    } finally {
      busy.current = false;
      setParsing(false);
    }
  }

  function openDraft(value?: Draft) {
    const next = value ?? { id: crypto.randomUUID(), revision: 0, title: "", company: "", location: "", text: "", url: "", sourceKind: "manual" as const };
    initialDraft.current = JSON.stringify(next);
    saveIdentity.current = null;
    setDraft(next);
    setManual(false);
    setError(null);
    setConflict(false);
    setParseNotice(null);
  }

  async function reloadDraft() {
    if (!draft || busy.current) return;
    if (!(await confirm({
      title: "读取最新版本？",
      description: "当前编辑的内容会被最新版本替换。",
      confirmLabel: "读取最新版本",
    }))) return;
    busy.current = true;
    setSaving(true);
    try {
      const current = await fetchRole(draft.id);
      if (current.archived) { setError("岗位已归档。请关闭编辑，在已归档列表中恢复后再修改。"); return; }
      openDraft(toDraft(current));
      setManual(true);
    } catch { setError("读取最新版本失败，当前编辑内容仍保留。"); }
    finally { busy.current = false; setSaving(false); }
  }

  async function toggleArchive(role: RoleRecord) {
    if (busy.current) return;
    if (!(await confirm(role.archived
      ? { title: `恢复「${role.title}」？`, description: "恢复后会回到我的岗位列表。", confirmLabel: "恢复" }
      : { title: `归档「${role.title}」？`, description: "岗位原文与已有任务记录会保留，随时可以在已归档列表中恢复。", confirmLabel: "归档" }))) return;
    busy.current = true;
    setSaving(true);
    setNotice(null);
    setSavedRoleId(null);
    setListError(null);
    const key = `${role.id}:${role.revision}:${!role.archived}`;
    const requestId = actionIds.current.get(key) ?? crypto.randomUUID();
    actionIds.current.set(key, requestId);
    try {
      await saveRoleApi({ id: role.id, expected_revision: role.revision, request_id: requestId, title: role.title, company: role.company, location: role.location, source_kind: role.source_kind, source_url: role.source_url, description: role.description, archived: !role.archived });
      setRoles((current) => current?.filter((item) => item.id !== role.id) ?? null);
      setRefresh((value) => value + 1);
      setNotice(role.archived ? "岗位已恢复。" : "岗位已归档，可在已归档列表恢复。");
    } catch (cause) {
      setListError(cause instanceof RoleApiError && cause.status === 409 ? "岗位已在其他位置更新，请刷新列表后再操作。" : "操作结果尚未确认，请重试或刷新查看。");
    } finally { busy.current = false; setSaving(false); }
  }

  async function confirmJobIntent(direction: string): Promise<{ ok: true } | { ok: false; message: string }> {
    const target = direction.trim();
    if (!target) return { ok: false, message: "请选择或填写一个求职方向。" };

    let latest: ProfileSnapshot;
    try {
      latest = await fetchProfile();
    } catch {
      return { ok: false, message: "暂时无法读取最新个人背景，尚未保存方向。请检查连接后重试。" };
    }

    try {
      const current = latest.content ?? EMPTY_PROFILE;
      if (current.basics.target.trim() === target) {
        setProfile(current);
        setProfileUnavailable(false);
        setProfileReady(true);
        setJobIntent({
          schema_version: "job-intent-suggestion-v1",
          profile_revision: latest.revision,
          status: "confirmed",
          target,
          candidates: [],
        });
        return { ok: true };
      }
      const snapshot = await saveProfile(latest.revision, {
        ...current,
        basics: { ...current.basics, target },
      }, crypto.randomUUID());
      if (!snapshot.content) throw new Error("保存结果缺少个人背景");
      setProfile(snapshot.content);
      setProfileUnavailable(false);
      setProfileReady(true);
      setJobIntent({
        schema_version: "job-intent-suggestion-v1",
        profile_revision: snapshot.revision,
        status: "confirmed",
        target,
        candidates: [],
      });
      return { ok: true };
    } catch (cause) {
      if (cause instanceof ProfileApiError && cause.status === 409) {
        return { ok: false, message: "个人背景已在其他位置更新。本次方向尚未覆盖任何字段；再次确认时会先读取最新版本并保留其他内容。" };
      }
      return { ok: false, message: "求职方向暂未保存。请检查服务连接后重试。" };
    }
  }

  async function saveJobPreferences() {
    if (saving || citySaving) return;
    const targetValue = joinPreference(directionDraft);
    if (!targetValue) {
      setCityError("请至少选择一个求职方向。");
      return;
    }
    if (cityDraft.length > 10) {
      setCityError("意向城市最多选择 10 个。");
      return;
    }
    setCitySaving(true);
    setCityError(null);
    try {
      const latest = await fetchProfile();
      const current = latest.content ?? EMPTY_PROFILE;
      const cityValue = joinPreference(cityDraft);
      if (current.basics.target.trim() === targetValue && (current.basics.job_city ?? "").trim() === cityValue) {
        setProfile(current);
        setDirectionEditing(false);
        setCityEditing(false);
        setCityQuery("");
        return;
      }
      const snapshot = await saveProfile(latest.revision, {
        ...current,
        basics: { ...current.basics, target: targetValue, job_city: cityValue },
      }, crypto.randomUUID());
      if (!snapshot.content) throw new Error("保存结果缺少个人背景");
      setProfile(snapshot.content);
      setProfileUnavailable(false);
      setProfileReady(true);
      setJobIntent({
        schema_version: "job-intent-suggestion-v1",
        profile_revision: snapshot.revision,
        status: "confirmed",
        target: targetValue,
        candidates: [],
      });
      setDirectionEditing(false);
      setCityEditing(false);
      setCityQuery("");
      setJobIntentRefresh((value) => value + 1);
    } catch (cause) {
      setCityError(cause instanceof ProfileApiError && cause.status === 409
        ? "个人背景已在其他位置更新，请重新打开后保存。"
        : "求职偏好暂未保存，请检查连接后重试。");
    } finally {
      setCitySaving(false);
    }
  }

  const target = profile?.basics.target.trim();
  const confirmedTarget = jobIntent?.status === "confirmed" ? jobIntent.target ?? "" : "";
  const discoveryTarget = confirmedTarget || (jobIntent?.status === "suggested"
    ? jobIntent.candidates[0]?.target ?? ""
    : "");
  // 方向还在“待确认”时，页头只显示待确认，编辑入口收进下方的确认面板，避免同一设置出现两条路径。
  const displayedTarget = jobIntent?.status === "suggested" ? "" : confirmedTarget || target;
  const jobCity = profile?.basics.job_city?.trim() ?? "";
  const citySelection = splitPreference(jobCity);
  const cityOptions = [...new Set([...citySelection, ...CITY_OPTIONS])];
  const visibleCityOptions = cityOptions.filter((option) => !cityQuery.trim() || option.includes(cityQuery.trim()));
  const directionSelection = splitPreference(displayedTarget ?? "");
  const directionOptions = [...new Set([...(jobIntent?.candidates ?? []).map((candidate) => candidate.target), ...directionSelection, ...DIRECTION_OPTIONS])];

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-5">
      <PageHeader
        title="目标岗位"
        note="选定一个岗位后，系统会逐条对照你的经历，整理出准备重点和还需要补充的内容。"
        className="mb-1"
        actions={<>
          <Button type="button" disabled={saving} onClick={() => openDraft()}><Icon name="plus" size={16} />添加岗位</Button>
          <Button variant="secondary" asChild><Link href="/roles/compare">对比岗位</Link></Button>
        </>}
      />
      {notice ? <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1 text-13 leading-normal text-ink-secondary" role="status">{notice}{savedRoleId ? <Link className="font-(--weight-control) text-action-text no-underline hover:underline" href={`/roles/${encodeURIComponent(savedRoleId)}`}>对照岗位要求</Link> : null}</p> : null}
      {listError ? <ErrorNotice title="岗位读取或操作未完成" actions={<Button variant="secondary" type="button" disabled={loading || saving} onClick={() => setRefresh((value) => value + 1)}>重新读取岗位</Button>}>{listError}</ErrorNotice> : null}
      {profileReady && profileUnavailable ? <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-card bg-surface-muted px-4 py-3">
        <p className="m-0 text-13 leading-normal text-ink-secondary">个人背景服务暂不可用，岗位仍可手动添加。</p>
        <Button variant="secondary" size="sm" asChild><Link href="/profile">打开个人背景</Link></Button>
      </div> : null}

      <section aria-label="求职方向" className="flex flex-col gap-3">
        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2.5">
          <div className="flex min-w-0 items-baseline gap-2.5">
            <span className="flex-none text-12 text-ink-muted">想找的方向</span>
            <span className="min-w-0 text-15 leading-[1.4] font-(--weight-control) text-ink [overflow-wrap:anywhere]">
              {!profileReady ? "正在读取…" : profileUnavailable ? "不可用" : displayedTarget || (jobIntent?.status === "suggested" ? "待确认" : "未设置")}
            </span>
          </div>
          <div className="flex min-w-0 items-baseline gap-2.5">
            <span className="flex-none text-12 text-ink-muted">想去的城市</span>
            <span className="min-w-0 text-15 leading-[1.4] font-(--weight-control) text-ink [overflow-wrap:anywhere]">
              {!profileReady ? "正在读取…" : profileUnavailable ? "不可用" : jobCity || "不限城市"}
            </span>
          </div>
          {!directionEditing && !cityEditing && jobIntent?.status !== "suggested" ? <Button variant="link" size="sm" type="button" disabled={!profileReady || profileUnavailable} onClick={() => { setDirectionDraft(directionSelection); setCityDraft([...citySelection]); setDirectionEditing(true); setCityEditing(true); setCityQuery(""); setCityError(null); }}>调整求职偏好</Button> : null}
        </div>
        {directionEditing || cityEditing ? (
          <form className={PICK_PANEL} onSubmit={(event) => { event.preventDefault(); void saveJobPreferences(); }}>
            <div className="grid gap-3" role="group" aria-label="选择求职方向">
              {[...DIRECTION_GROUPS, { label: "其它", items: directionOptions.filter((option) => !DIRECTION_GROUPS.some((group) => group.items.includes(option))) }]
                .filter((group) => group.items.length)
                .map((group) => <div key={group.label} className={PICK_GROUP}>
                  <span className={PICK_GROUP_LABEL}>{group.label}</span>
                  <div className={PICK_GROUP_ITEMS}>
                    {group.items.map((option) => <CheckboxRow key={option} checked={directionDraft.includes(option)} disabled={saving} onChange={(checked) => setDirectionDraft((previous) => togglePreference(previous, option, checked))} className={PICK_OPTION}>{option}</CheckboxRow>)}
                  </div>
                </div>)}
            </div>
            <div className={PICK_GROUP} role="group" aria-label="选择意向城市">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className={PICK_GROUP_LABEL}>意向城市 · 最多 10 个{cityDraft.length ? ` · 已选 ${cityDraft.length}` : ""}</span>
                <Button size="sm" variant="quiet" type="button" disabled={citySaving || !cityDraft.length} onClick={() => { setCityDraft([]); setCityError(null); }}>不限城市</Button>
              </div>
              <input
                className="h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper px-3 text-13 text-ink outline-none placeholder:text-ink-muted focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25"
                value={cityQuery}
                onChange={(event) => setCityQuery(event.target.value.slice(0, 20))}
                placeholder="搜索城市"
                aria-label="搜索意向城市"
              />
              <div className="grid max-h-[172px] grid-cols-5 gap-2 overflow-y-auto pr-1 max-lg:grid-cols-4 max-md:grid-cols-2">
                {visibleCityOptions.map((option) => <CheckboxRow key={option} checked={cityDraft.includes(option)} disabled={citySaving || (!cityDraft.includes(option) && cityDraft.length >= 10)} onChange={(checked) => {
                  if (checked && cityDraft.length >= 10) {
                    setCityError("意向城市最多选择 10 个。");
                    return;
                  }
                  setCityDraft((previous) => togglePreference(previous, option, checked));
                  setCityError(null);
                }} className={PICK_OPTION}>{option}</CheckboxRow>)}
              </div>
              {!visibleCityOptions.length ? <p className="m-0 text-12 text-ink-muted" role="status">没有匹配的城市。</p> : null}
            </div>
            <div className={PICK_ACTIONS}>
              <Button size="sm" type="button" disabled={!directionDraft.length || saving || citySaving} onClick={() => void saveJobPreferences()}>{citySaving ? "保存中…" : "保存并查找岗位"}</Button>
              <Button size="sm" variant="quiet" type="button" disabled={saving || citySaving} onClick={() => { setDirectionEditing(false); setCityEditing(false); setCityQuery(""); setCityError(null); }}>取消</Button>
              {cityError ? <span className="text-12 text-danger" role="alert">{cityError}</span> : null}
            </div>
          </form>
        ) : null}
      </section>

      <div className="flex min-w-0 flex-col gap-4">
        <div className={tabBarGroupClass} role="tablist" aria-label="岗位列表">
          <button type="button" role="tab" aria-selected={tab === "recommended"} className={tabBarItemClass(tab === "recommended", "cursor-pointer")} onClick={() => setTab("recommended")}>找新岗位</button>
          <button type="button" role="tab" aria-selected={tab === "saved"} className={tabBarItemClass(tab === "saved", "cursor-pointer")} onClick={() => setTab("saved")}>我的岗位{roles?.length ? <span className="tabular-nums text-ink-muted">{roles.length}</span> : null}</button>
          {tab === "saved" ? <SegmentedGroup label="归档筛选" className="ml-auto self-center">
            <button type="button" aria-pressed={!archived} disabled={saving} className={segmentedItemClass(!archived, SEGMENT)} onClick={() => { if (archived) { setRoles(null); setArchived(false); } }}>当前关注</button>
            <button type="button" aria-pressed={archived} disabled={saving} className={segmentedItemClass(archived, SEGMENT)} onClick={() => { if (!archived) { setRoles(null); setArchived(true); } }}>已归档</button>
          </SegmentedGroup> : null}
        </div>

        {tab === "recommended" ? (
          <div className="grid min-w-0 gap-5">
            <RoleRecommendations
              ready={profileReady}
              target={discoveryTarget}
              city={jobCity}
              intent={jobIntent}
              intentReady={jobIntentReady}
              intentError={jobIntentError}
              onConfirmTarget={confirmJobIntent}
              onRetryIntent={() => setJobIntentRefresh((value) => value + 1)}
              onAdd={() => openDraft()}
              onSaved={() => setRefresh((value) => value + 1)}
            />
          </div>
        ) : (
          <div className="grid min-w-0 items-start gap-y-6">
          <Surface aria-label="我的岗位" className="flex flex-col">
            {/* 搜索是这份列表唯一的过滤入口，必须从行的左边缘起：原先右对齐时输入框左边空出
                一大片，用户第一眼看到的是空白而不是能用的控件。宽度回到常规的 280px，
                右边只在筛选生效时给出命中数量，避免和页签上的总数重复。 */}
            {roles?.length ? <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pb-3">
              <SearchInput value={query} onChange={rememberQuery} placeholder="搜索岗位或公司" label="搜索岗位或公司" />
              {query.trim() ? <span className="text-12 tabular-nums text-ink-muted" role="status" aria-live="polite">筛选出 {visible.length} 个，共 {roles.length} 个</span> : null}
            </div> : null}
            <div className="flex min-w-0 flex-col">
            {loading ? <LoadingRegion label="正在读取工作区岗位…" /> : null}
            {!loading && !listError && roles?.length === 0 ? <EmptyState level={2} title={archived ? "暂无归档岗位" : "还没有添加岗位"} actions={!archived ? <Button variant="secondary" type="button" onClick={() => openDraft()}>添加岗位</Button> : undefined}>{archived ? "归档岗位会保留原文，可随时恢复。" : "粘贴招聘链接，或手动填写岗位信息。"}</EmptyState> : null}
            {roles?.length && !visible.length ? <EmptyState level={2} title="没有匹配的岗位">试试其他岗位名称或公司名。</EmptyState> : null}
            {visible.length ? <div>{visible.map((role) => (
              <ListRow
                key={role.id}
                interactive
                title={<Link className="inline-flex min-h-7 items-center text-ink no-underline hover:text-action-hover" href={"/roles/" + encodeURIComponent(role.id)}>{role.title}</Link>}
                meta={<>
                  <span>{role.company || "公司未填写"}</span>
                  {role.location ? <span className="before:mr-2 before:text-line-strong before:content-['·']">{role.location}</span> : null}
                </>}
                detail={<span className="text-12 text-ink-muted">{role.discovery_provider ? roleDiscoverySourceName(role.discovery_provider) : role.source_kind === "platform" ? "平台岗位" : "用户添加"} · 更新于 {new Date(role.created_at).toLocaleDateString("zh-CN")}{role.source_url ? <a className="ml-2 font-(--weight-control) text-action-text underline-offset-3 hover:text-action-hover hover:underline" href={role.source_url} target="_blank" rel="noreferrer">招聘原页 ↗</a> : null}</span>}
                actions={<RowActions>
                  {!role.archived ? <Button variant="link" type="button" disabled={saving} onClick={() => { openDraft(toDraft(role)); setManual(true); }}>编辑</Button> : null}
                  <Button variant="link" type="button" disabled={saving || loading} onClick={() => void toggleArchive(role)}>{role.archived ? "恢复" : "归档"}</Button>
                  {/* 「开始准备」是这一行唯一的决定，必须比两侧的文字动作更重：
                      用无底色的 ghost 会让它看起来比「编辑」还弱。 */}
                  {!role.archived ? <Button asChild variant="secondary" size="sm"><Link href={"/research/new?roleId=" + encodeURIComponent(role.id)}>开始准备</Link></Button> : <span className="text-12 text-ink-muted">已归档</span>}
                </RowActions>}
              />
            ))}</div> : null}
            </div>
            {legacy.length ? <section aria-label="此浏览器的旧岗位草稿">
              <SectionHead title="此浏览器的旧岗位草稿" />
              {legacy.map((item) => <article className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-4 border-b border-line-quiet px-3 py-3 max-md:grid-cols-1 max-md:gap-2 max-md:px-1" key={item.id}>
                <div className="flex min-w-0 flex-col gap-1"><strong className="truncate text-14 font-(--weight-section) text-ink max-md:whitespace-normal max-md:[overflow-wrap:anywhere]">{item.title}</strong><span className="text-12 text-ink-muted">{item.company} · 仅保存在此浏览器</span></div>
                <div className="flex items-center justify-end gap-3 max-md:w-full max-md:flex-wrap max-md:justify-start">
                  <Button variant="secondary" size="sm" type="button" disabled={saving} onClick={() => { openDraft({ id: crypto.randomUUID(), revision: 0, legacyId: item.id, title: item.title, company: item.company ?? "", location: "", text: item.text, url: item.sourceUrl ?? "", sourceKind: item.sourceUrl ? "user_url" : "manual" }); setManual(true); }}>查看并导入</Button>
                  <Button variant="link" type="button" disabled={saving} onClick={() => void (async () => {
                    if (await confirm({
                      title: `删除「${item.title}」草稿？`,
                      description: "这份草稿只保存在此浏览器，删除后无法恢复。",
                      confirmLabel: "删除草稿",
                      danger: true,
                    })) setLegacy(deleteRole(item.id));
                  })()}>删除草稿</Button>
                </div>
              </article>)}
            </section> : null}
          </Surface>
          </div>
        )}
      </div>

      <SideDrawer open={Boolean(draft)} title={draft?.revision ? "编辑岗位" : draft?.legacyId ? "导入岗位草稿" : "添加心仪岗位"} caption="确认岗位信息后保存到当前工作区" onClose={closeDraft} labelledBy="role-drawer-title" footer={<><Button variant="secondary" type="button" disabled={saving || parsing} onClick={closeDraft}>取消</Button>{saveHint ? <span className="text-12 text-ink-secondary" role="status">{saveHint}</span> : null}<Button type="button" disabled={saving || parsing || conflict || !manual || Boolean(saveHint)} onClick={() => void save()}>{saving ? "正在保存…" : "保存岗位"}</Button></>}>
        {draft ? <div className="flex flex-col gap-4">
          <div role="status">{parsing ? "正在读取招聘页面，请稍候…" : parseNotice}</div>
          <fieldset disabled={saving || parsing} className="m-0 flex min-w-0 flex-col gap-4 border-0 p-0">
          <SegmentedGroup label="添加方式">
            <button type="button" aria-pressed={!manual} className={segmentedItemClass(!manual, SEGMENT)} onClick={() => setManual(false)}>粘贴招聘链接</button>
            <button type="button" aria-pressed={manual} className={segmentedItemClass(manual, SEGMENT)} onClick={() => setManual(true)}>手动填写</button>
          </SegmentedGroup>
          <div className="grid min-w-0 gap-4"><TextField id="role-url" label={manual ? "招聘页面链接（选填）" : "招聘页面链接"} type="url" placeholder={manual ? "粘贴招聘链接" : "粘贴牛客的 HTTPS 招聘链接"} value={draft.url} onChange={(event) => { setDraft({ ...draft, url: event.target.value }); setError(null); }} />{!manual ? <><p className="m-0 text-12 leading-[1.5] text-ink-muted">支持读取无需登录的公开岗位页面。解析结果仅作草稿，确认后才会保存。</p><Button variant="secondary" type="button" disabled={parsing || !draft.url.trim()} onClick={() => void parseLink()}>{parsing ? "正在读取招聘页面…" : "解析岗位"}</Button></> : null}</div>
          {manual ? <>
          <TextField id="role-title" label="岗位名称" maxLength={120} value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
          <TextField id="role-company" label="公司（选填）" maxLength={120} value={draft.company} onChange={(event) => setDraft({ ...draft, company: event.target.value })} />
          <TextField id="role-location" label="岗位城市（选填）" maxLength={120} value={draft.location} onChange={(event) => setDraft({ ...draft, location: event.target.value })} />
          <TextAreaField id="role-text" label="岗位要求" hint={`${draft.text.length} / 12000`} maxLength={12000} rows={10} value={draft.text} onChange={(event) => setDraft({ ...draft, text: event.target.value })} />
          </> : null}
          {error ? <p className="m-0 text-12 text-danger" role="alert">{error}</p> : null}
          {conflict ? <Button variant="secondary" type="button" onClick={() => void reloadDraft()}>读取最新岗位版本</Button> : null}
          </fieldset>
        </div> : null}
      </SideDrawer>
      {confirmDialog}
    </div>
  );
}
