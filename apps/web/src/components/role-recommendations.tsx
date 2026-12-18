"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Surface, SurfaceHead } from "./ui/page-header";
import { EmptyState, ErrorNotice } from "./ui/states";
import { CheckboxRow } from "./ui/form";
import { Callout } from "./ui/states";
import { Button } from "./ui/shadcn";
import { FilterSelect, SearchInput } from "./ui/toolbar";
import SideDrawer from "./ui/overlays";
import { pollDiscoveryRun, type DiscoveryPollOutcome } from "../lib/job-discovery-poll";
import { createJobDiscovery, fetchJobDiscovery, fetchJobDiscoveryRun, fetchNowcoderComparison, fetchRoles, RoleApiError, saveNowcoderRole, type JobDiscoveryPlatform, type JobDiscoveryRun, type JobIntentSuggestion, type JobPostingRecommendation, type NowcoderComparison, type RoleRecord } from "../lib/roles-api";

const ROW_ACTIONS = "flex flex-wrap items-center justify-end gap-x-4 gap-y-2 self-start pt-0.5 text-13 max-md:justify-start max-md:pt-0";
const NOTICE = "block my-4 rounded-control bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary [&_strong]:mb-1 [&_strong]:block [&_strong]:font-semibold [&_span]:block [&_a]:mt-2";
const NOTE = "m-0 mt-3 text-12 text-ink-muted";
const JOB_ROW = "grid grid-cols-[minmax(0,1fr)_auto] content-start items-start gap-x-8 gap-y-2.5 border-b border-line-quiet py-4 max-md:grid-cols-[minmax(0,1fr)] max-md:py-4";
const JOB_TITLE = "inline-flex items-center text-16 font-(--weight-section) leading-[1.35] text-ink [overflow-wrap:anywhere] hover:text-action-hover hover:underline max-md:min-h-(--touch-min)";
const COMMON_DIRECTIONS = ["Java 后端工程师", "AI Agent开发", "前端工程师", "Python 后端工程师", "测试开发工程师", "数据分析师", "算法工程师", "产品经理"];
/* CheckboxRow 用 Radix <button role="checkbox">，has-checked: 匹配不到；
   改用 CheckboxRow 按选中状态写在 label 上的 data-checked。 */
const DIRECTION_OPTION = "rounded-control border border-line-strong bg-paper px-3 py-2 data-checked:border-action data-checked:bg-action-tint [&_span]:text-13";
const POLL_TIMEOUT_NOTICE = "查找仍在进行，页面已停止自动等待。可以稍后刷新查看结果。";

// 牛客返回的薪酬带招聘站记号（如「10-25K x14」），原样展示用户读不懂，转成中文表述。
function formatSalary(value: string) {
  return value.replace(/x(\d{1,2})\s*薪?$/i, (_match, count: string) => `· ${count} 薪`);
}

// 招聘站会把全国可选地点拼成一行；全部铺开会挤掉岗位名和公司。
function formatLocations(value: string) {
  const parts = value.split(/[\/、,，]/).map((part) => part.trim()).filter(Boolean);
  if (parts.length <= 3) return parts.join(" · ");
  return `${parts.slice(0, 3).join(" · ")} 等 ${parts.length} 地`;
}

/* 查找进行中时只报用户真正关心的结果，不暴露内部扫描数量。 */
function discoverySummary(run: JobDiscoveryRun): string {
  return run.discovered_count > 0
    ? `已找到 ${run.discovered_count} 个岗位，还在继续查找。`
    : "正在查找适合你的岗位。";
}

function splitDirections(value: string): string[] {
  return value.split(/[、，,/／;；|｜]/).map((part) => part.trim()).filter(Boolean);
}
function failure(cause: unknown): string {
  const messages: Record<string, string> = {
    JOB_POSTING_NOT_FOUND: "这份牛客岗位已过期或不可读取，请更新推荐后再试。",
    JOB_POSTING_VERSION_CONFLICT: "这份牛客岗位内容已更新，请刷新推荐后查看新内容。",
  };
  return cause instanceof RoleApiError && cause.code && messages[cause.code]
    ? messages[cause.code]! : "暂时无法读取招聘来源，请稍后重试。";
}

function discoveryFailure(code: string | null): string {
  const messages: Record<string, string> = {
    source_unavailable: "牛客公开岗位暂时无法读取。",
    source_timeout: "读取牛客岗位超时。",
    source_rate_limited: "牛客来源请求较频繁，请稍后重试。",
    robots_unavailable: "暂时无法核实牛客页面访问规则。",
    robots_disallowed: "牛客页面规则不允许读取这类内容。",
    invalid_sitemap: "牛客岗位目录暂时无法识别。",
    empty_sitemap: "牛客暂未提供可读取的岗位目录。",
  };
  return code ? messages[code] ?? "这次岗位查找没有完成。" : "这次岗位查找没有完成。";
}

function RecommendationComparison({ item }: { item: JobPostingRecommendation }) {
  const [result, setResult] = useState<NowcoderComparison | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    void fetchNowcoderComparison(item, controller.signal).then((data) => {
      if (!controller.signal.aborted) setResult(data);
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) setError(failure(cause));
    });
    return () => controller.abort();
  }, [item, retry]);

  return <div className="text-14 leading-[1.65] [overflow-wrap:anywhere] [&_p]:text-ink-secondary [&_h3]:mt-6 [&_h3]:text-16 [&_h3]:font-(--weight-section) [&_h3]:leading-[1.35] [&_h3]:tracking-[-0.012em] [&_h3]:text-ink">
    <Button variant="link" asChild><a href={item.source_url} target="_blank" rel="noreferrer">查看牛客招聘原页 ↗</a></Button>
    <h3 className="text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">岗位要求与简历经历</h3>
    {error ? <ErrorNotice title="暂时无法读取岗位匹配" actions={<Button variant="secondary" type="button" onClick={() => setRetry((value) => value + 1)}>重试</Button>}>{error}</ErrorNotice> :
      !result ? <p role="status">正在对照个人背景…</p> :
      result.profile_revision === 0 ? <EmptyState title="先完善个人背景" actions={<Button variant="secondary" asChild><Link href="/profile">前往个人背景</Link></Button>}>填写经历后可查看岗位要求与经历的对照。</EmptyState> :
      result.requirements.length === 0 ? <EmptyState title="招聘原文没有可对照的岗位要求">在目标岗位里编辑这个岗位，补充清晰的岗位职责和要求后再查看对照。</EmptyState> :
      <>
        <p>根据已保存的个人背景逐项对照。未提及的要求可在准备时补充确认。</p>
        <ol className="m-0 list-none p-0">{result.requirements.map((requirement) => (
          <li key={requirement.line}>
            <strong className="font-semibold text-ink">{requirement.status === "related_background" ? "简历里写过" : "还没写到"}</strong>
            <p className="mt-1 mb-1">{requirement.text}</p>
            {requirement.profile_entries.length ? <small className="text-ink-secondary">{requirement.profile_entries.map((entry) => entry.title).join("、")}</small> : null}
          </li>
        ))}</ol>
      </>}
    <details className="disclosure">
      <summary>查看岗位原文</summary>
      <h3 className="text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">任职要求</h3>
      <p className="whitespace-pre-wrap">{item.requirements}</p>
      {item.duties ? <><h3 className="text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink">岗位职责</h3><p className="whitespace-pre-wrap">{item.duties}</p></> : null}
    </details>
  </div>;
}

export default function RoleRecommendations({
  ready, target, city, intent, intentReady, intentError, onConfirmTarget, onRetryIntent, onAdd, onSaved,
}: {
  ready: boolean;
  target: string;
  city: string;
  intent: JobIntentSuggestion | null;
  intentReady: boolean;
  intentError: boolean;
  onConfirmTarget: (target: string) => Promise<{ ok: true } | { ok: false; message: string }>;
  onRetryIntent: () => void;
  onAdd: () => void;
  onSaved: () => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const [preview, setPreview] = useState<JobPostingRecommendation | null>(null);
  const [query, setQuery] = useState("");
  const [location, setLocation] = useState("");
  const [saved, setSaved] = useState<Record<string, RoleRecord>>({});
  const [knownRoles, setKnownRoles] = useState<RoleRecord[]>([]);
  const [knownError, setKnownError] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [selectedDirections, setSelectedDirections] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [confirmation, setConfirmation] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [canPreview, setCanPreview] = useState(false);
  const [nowcoder, setNowcoder] = useState<JobDiscoveryPlatform | null>(null);
  const [nowcoderError, setNowcoderError] = useState<string | null>(null);
  const [nowcoderLoading, setNowcoderLoading] = useState(false);
  const [nowcoderRefresh, setNowcoderRefresh] = useState(0);
  const [checkingOnce, setCheckingOnce] = useState(false);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [checkNotice, setCheckNotice] = useState<string | null>(null);
  const [pendingSearch, setPendingSearch] = useState<{ target: string; city: string | null } | null>(null);
  const saveBusy = useRef(false);
  const identities = useRef(new Map<string, string>());

  useEffect(() => {
    if (intent?.status !== "suggested") {
      setSelectedDirections([]);
      return;
    }
    setSelectedDirections((current) => {
      const targets = intent.candidates.map((candidate) => candidate.target);
      const kept = current.filter((value) => targets.includes(value));
      return kept.length ? kept : targets.slice(0, 1);
    });
  }, [intent]);

  useEffect(() => {
    let active = true;
    void Promise.all([fetchRoles(), fetchRoles(true)]).then(([current, archived]) => {
      if (active) { setKnownRoles([...current, ...archived]); setKnownError(false); }
    }).catch(() => { if (active) setKnownError(true); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    if (!ready || !intentReady || !intent || intent.status === "insufficient" || !target) {
      setNowcoder(null);
      setNowcoderLoading(false);
      setNowcoderError(null);
      return;
    }
    let active = true;
    const searchCity = city.trim() || null;
    const setRun = (run: JobDiscoveryRun) => {
      if (active) setNowcoder((current) => current ? { ...current, latest_run: run } : current);
    };
    async function poll(runId: string): Promise<DiscoveryPollOutcome> {
      let lastDiscovered = -1;
      let snapshotRefresh = Promise.resolve();
      const outcome = await pollDiscoveryRun({
        fetchRun: () => fetchJobDiscoveryRun(runId),
        onRun: (run) => {
          setRun(run);
          if (active) setCheckedAt(new Date());
          if (run.status === "running" && run.discovered_count > lastDiscovered) {
            lastDiscovered = run.discovered_count;
            snapshotRefresh = snapshotRefresh.then(async () => {
              try {
                const snapshot = await fetchJobDiscovery();
                if (!active) return;
                const platform = snapshot.platforms.find((item) => item.platform === "nowcoder") ?? null;
                if (platform) setNowcoder(platform);
              } catch { /* 岗位进度已显示；列表会在下次轮询或完成时补上。 */ }
            });
          }
        },
        isActive: () => active,
      });
      await snapshotRefresh;
      if (outcome !== "finished") return outcome;
      const latest = await fetchJobDiscovery();
      if (!active) return "cancelled";
      setNowcoder(latest.platforms.find((item) => item.platform === "nowcoder") ?? null);
      setPendingSearch((pending) => {
        if (pending) setNowcoderRefresh((value) => value + 1);
        return pending;
      });
      return "finished";
    }
    const settle = (outcome: DiscoveryPollOutcome, finishedNotice: string) => {
      if (!active || outcome === "cancelled") return;
      setCheckNotice(outcome === "finished" ? finishedNotice : POLL_TIMEOUT_NOTICE);
    };
    async function load() {
      setNowcoderLoading(true);
      setNowcoderError(null);
      try {
        const snapshot = await fetchJobDiscovery();
        if (!active) return;
        setCanPreview(snapshot.comparison_available === true);
        const platform = snapshot.platforms.find((item) => item.platform === "nowcoder") ?? null;
        setNowcoder(platform);
        if (active) setCheckedAt(new Date());
        const latest = platform?.latest_run ?? null;
        if (latest && ["queued", "running"].includes(latest.status)) {
          // Keep the toolbar usable while the worker runs: the poll loop can last
          // minutes, so it must not hold the loading state that disables the button.
          setNowcoderLoading(false);
          setPendingSearch(latest.query === target && latest.city === searchCity ? null : { target, city: searchCity });
          void poll(latest.id)
            .then((outcome) => settle(outcome, "进度已更新，结果已刷新。"))
            .catch(() => {
              if (active) setNowcoderError("暂时无法读取牛客查找进度。已保存的岗位仍可使用，你也可以稍后重试。");
            });
          return;
        }
        setPendingSearch(null);
        const previousSuccess = platform?.last_success_run ?? null;
        const matches = previousSuccess?.query === target && previousSuccess.city === searchCity;
        const recent = matches && previousSuccess !== null &&
          Date.now() - Date.parse(previousSuccess.updated_at) < 24 * 60 * 60 * 1000;
        const latestFailedForCurrentSearch = latest?.query === target && latest.city === searchCity &&
          (latest.status === "failed" || (latest.status === "partial" && latest.discovered_count > 0));
        if (recent && nowcoderRefresh === 0) return;
        if (latestFailedForCurrentSearch && nowcoderRefresh === 0) return;

        const started = await createJobDiscovery(target, searchCity);
        setPendingSearch(null);
        setCheckNotice("已开始查找牛客公开岗位，完成后会自动更新结果。");
        setRun(started);
        setNowcoderLoading(false);
        settle(await poll(started.id), "查找已完成，结果已更新。");
      } catch (cause) {
        if (cause instanceof RoleApiError && cause.code === "DISCOVERY_IN_PROGRESS") {
          try {
            const latest = await fetchJobDiscovery();
            const platform = latest.platforms.find((item) => item.platform === "nowcoder") ?? null;
            if (active) setNowcoder(platform);
            if (active) setCheckedAt(new Date());
            if (active && platform?.latest_run && ["queued", "running"].includes(platform.latest_run.status)) {
              setNowcoderLoading(false);
              setPendingSearch(platform.latest_run.query === target && platform.latest_run.city === searchCity ? null : { target, city: searchCity });
              settle(await poll(platform.latest_run.id), "查找已完成，结果已更新。");
            }
            return;
          } catch { /* Show the regular status error if the active run cannot be read. */ }
        }
        if (active) setNowcoderError("暂时无法读取牛客岗位状态。已保存的岗位仍可使用，你也可以稍后重试或手动添加岗位。");
      } finally {
        if (active) setNowcoderLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, [ready, intentReady, intent?.status, target, city, nowcoderRefresh]);

  async function confirmDirection() {
    const selected = selectedDirections.join("、");
    if (!selected || confirming) return;
    setConfirming(true);
    setConfirmation(null);
    const result = await onConfirmTarget(selected);
    if (result.ok) {
      setConfirmation({ tone: "success", message: "求职方向已确认，岗位结果会自动更新。" });
    } else {
      setConfirmation({ tone: "error", message: result.message });
    }
    setConfirming(false);
  }

  // 同一个按钮承担两件事：有进行中的查找就立刻刷新一次，没有就重新发起查找。
  // 这样按钮不会出现“当前状态点下去没反应”的情况。
  async function refreshDiscovery() {
    if (checkingOnce || nowcoderLoading) return;
    const latestRun = nowcoder?.latest_run ?? null;
    const running = latestRun !== null && ["queued", "running"].includes(latestRun.status);
    if (!running || !latestRun.id) {
      setNowcoderError(null);
      setCheckNotice("正在重新查找牛客公开岗位…");
      setNowcoder((current) => current ? { ...current, latest_run: null } : current);
      setCheckedAt(null);
      setNowcoderRefresh((value) => value + 1);
      return;
    }
    setCheckingOnce(true);
    /* 查找进行中时，进度只有一处说明：下面的状态行（按钮自身也会变成「正在刷新…」）。
       这里不再另起一行提示，避免同一个状态在同一个面板里出现两次。 */
    setCheckNotice(null);
    try {
      const run = await fetchJobDiscoveryRun(latestRun.id);
      setNowcoder((current) => current ? { ...current, latest_run: run } : current);
      setCheckedAt(new Date());
      if (!["queued", "running"].includes(run.status)) {
        const latest = await fetchJobDiscovery();
        setNowcoder(latest.platforms.find((item) => item.platform === "nowcoder") ?? null);
        setCheckNotice("查找已结束，结果已更新。");
      } else {
        setCheckNotice(null);
      }
    } catch {
      setCheckNotice("暂时无法读取查找进度，请稍后再试。");
    } finally {
      setCheckingOnce(false);
    }
  }

  async function save(item: JobPostingRecommendation) {
    if (saveBusy.current) return;
    const key = item.source_url;
    saveBusy.current = true; setSaving(key); setSaveError(null);
    const requestId = identities.current.get(key) ?? crypto.randomUUID();
    identities.current.set(key, requestId);
    try {
      const role = await saveNowcoderRole(item, requestId);
      setSaved((previous) => ({ ...previous, [key]: role }));
      onSaved();
    } catch (cause) {
      setSaveError(cause instanceof RoleApiError && ["JOB_POSTING_NOT_FOUND", "JOB_POSTING_VERSION_CONFLICT"].includes(cause.code ?? "")
        ? failure(cause) : "保存结果尚未确认，请重试。重复保存不会覆盖已有岗位。");
    } finally { saveBusy.current = false; setSaving(null); }
  }

  function actions(item: JobPostingRecommendation) {
    const record = saved[item.source_url] ?? knownRoles.find((role) => role.source_url === item.source_url);
    {/* 蓝色在本产品里只表示「可以点」。这段是状态说明，点不动，用正文色。 */}
    if (record?.archived) return <p className="m-0 text-13 text-ink-secondary max-md:min-h-(--touch-min)" role="status">此岗位已归档，可在“我的岗位 → 已归档”恢复。</p>;
    return record ? <div className="flex flex-none items-center gap-x-4 text-13">
      <Button size="sm" variant="quiet" asChild><Link href={"/roles/" + record.id}>查看匹配</Link></Button>
      <Button size="sm" variant="secondary" asChild><Link href={"/research/new?roleId=" + record.id}>开始准备</Link></Button>
    </div> : <div className="flex flex-none items-center gap-x-4 text-13">
      {canPreview ? <Button size="sm" variant="quiet" type="button" onClick={() => setPreview(item)}>查看匹配</Button> : null}
      <Button size="sm" variant="secondary" type="button" disabled={saving !== null} onClick={() => void save(item)}>{saving === item.source_url ? "正在保存…" : "加入我的岗位"}</Button>
    </div>;
  }

  const needle = query.trim().toLocaleLowerCase();
  const records = nowcoder?.records ?? [];
  const wantedCities = city.split(/[\/、,，]/).map((value) => value.trim()).filter(Boolean);
  const scopedRecords = wantedCities.length
    ? records.filter((item) => {
      const itemCities = (item.city ?? "").split(/[\/、,，]/).map((value) => value.trim()).filter(Boolean);
      return !itemCities.length || itemCities.some((value) => wantedCities.includes(value));
    })
    : records;
  const locations = [...new Set(scopedRecords.flatMap((item) => (item.city ?? "").split(/[\/、,，]/).map((value) => value.trim()).filter(Boolean)))].sort();
  const matchedRecords = scopedRecords.filter((item) => (!location || (item.city ?? "").split(/[\/、,，]/).map((value) => value.trim()).includes(location)) &&
    (!needle || `${item.title} ${item.company ?? ""} ${item.career ?? ""}`.toLocaleLowerCase().includes(needle)));
  const nowcoderRecords = matchedRecords;
  const latestRun = nowcoder?.latest_run ?? null;
  const currentRunActive = latestRun !== null && ["queued", "running"].includes(latestRun.status);
  /* 查找进行中的状态只有一句话：同一个状态原来在列表上方一行、列表下方一块各说一遍，
     两处还都是 role="status"，读屏会播报两次。有结果时用上面那一行（贴着结果），
     没有结果时用下面那一块（占据空出来的位置）。 */
  const runStatusLabel = pendingSearch ? "正在更新查找条件" : "正在查找新岗位";
  const runStatusText = !latestRun ? ""
    : pendingSearch
      ? `上一项查找尚未结束，完成后会自动按“${pendingSearch.target}”${pendingSearch.city ? ` · ${pendingSearch.city}` : " · 不限城市"}更新结果。`
      : latestRun.status === "queued"
        ? (scopedRecords.length ? "正在连接招聘来源，下面先显示上次找到的岗位。" : "正在连接招聘来源，找到岗位后会立即显示在这里。")
        : discoverySummary(latestRun);
  const staleRun = Boolean(nowcoder && nowcoder.last_success_run &&
    (nowcoder.last_success_run.query !== target || nowcoder.last_success_run.city !== (city.trim() || null)));
  return <div className="min-w-0">
    {nowcoderError ? <ErrorNotice title="牛客岗位状态暂不可用" actions={<Button variant="secondary" type="button" onClick={() => setNowcoderRefresh((value) => value + 1)}>重试</Button>}>{nowcoderError}</ErrorNotice> : null}
    {latestRun?.status === "failed" ? <ErrorNotice title="牛客本次查找未完成" actions={<Button variant="secondary" type="button" onClick={() => setNowcoderRefresh((value) => value + 1)}>重新查找</Button>}>{discoveryFailure(latestRun.error_code)}{nowcoder?.last_success_at ? ` 已保留 ${new Date(nowcoder.last_success_at).toLocaleString("zh-CN")} 的成功结果。` : ""}</ErrorNotice> : null}
    {saveError ? <ErrorNotice title="保存岗位未完成">{saveError}</ErrorNotice> : null}
    {knownError ? <p className="m-0 text-13 text-ink-secondary" role="status">暂时无法读取已收藏岗位。<Button variant="link" className="ml-1" type="button" onClick={() => setRefresh((value) => value + 1)}>重新读取</Button></p> : null}
    {!ready ? <p role="status">等待个人背景读取完成…</p> : !intentReady ? <p role="status">正在根据个人背景整理求职方向…</p> : intentError ? <ErrorNotice
      title="暂时无法读取求职方向"
      actions={<><Button variant="secondary" type="button" onClick={onRetryIntent}>重新读取</Button><Button variant="secondary" asChild><Link href="/profile">查看个人背景</Link></Button></>}
    >系统不会在方向确认前请求岗位推荐。你仍可通过上方按钮添加招聘链接或手动填写岗位。</ErrorNotice> : intent?.status === "suggested" ? <Surface labelledBy="job-intent-suggestion-title" className="mb-4">
      <SurfaceHead id="job-intent-suggestion-title" title="确认求职方向" note="系统会先按最匹配的方向在后台查找；确认或调整方向后会立即更新结果。" />
      <div className="grid gap-x-8 gap-y-4 py-4">
        <div className="grid min-w-0 gap-3">
          {(() => {
            const options = [...new Set([...intent.candidates.map((candidate) => candidate.target), ...COMMON_DIRECTIONS])];
            const toggle = (value: string, checked: boolean) => {
              setSelectedDirections((previous) => checked ? [...new Set([...previous, value])] : previous.filter((item) => item !== value));
              setConfirmation(null);
            };
            return <div className="flex flex-wrap gap-2" role="group" aria-label="选择求职方向">
              {options.map((option) => <CheckboxRow key={option} checked={selectedDirections.includes(option)} onChange={(checked) => toggle(option, checked)} className={DIRECTION_OPTION}>{option}</CheckboxRow>)}
            </div>;
          })()}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="button" disabled={!selectedDirections.length || confirming} onClick={() => void confirmDirection()}>{confirming ? "正在确认…" : "确认方向并更新岗位"}</Button>
          </div>
          {confirmation ? <p className={confirmation.tone === "error" ? "m-0 text-12 text-danger" : "m-0 text-12 text-ink-secondary"} role={confirmation.tone === "error" ? "alert" : "status"}>{confirmation.message}</p> : null}
        </div>
        <div className="min-w-0 rounded-control bg-surface-row p-4">
          <h3 className="m-0 text-12 font-(--weight-section) text-ink-muted">方向依据</h3>
          <div className="mt-2 grid gap-3">
            {intent.candidates.map((candidate) => <div className="min-w-0" key={`evidence-${candidate.target}`}>
              <strong className="block text-12 font-(--weight-control) text-ink">{candidate.target}</strong>
              <ul className="m-0 mt-1 list-none p-0 text-12 leading-[1.6] text-ink-secondary">
                {candidate.evidence.map((evidence, index) => <li className="border-b border-line-quiet py-1.5 last:border-b-0" key={`${evidence.section}-${evidence.title}-${index}`}>
                  <span className="text-ink-muted">{evidence.section === "basics" ? "基本信息" : evidence.section === "work" ? "工作经历" : evidence.section === "projects" ? "项目经历" : "教育经历"} · </span>{evidence.title}
                  {evidence.matched_terms.length ? <span className="text-ink-muted">（{evidence.matched_terms.join("、")}）</span> : null}
                </li>)}
              </ul>
            </div>)}
          </div>
        </div>
      </div>
    </Surface> : intent?.status === "insufficient" ? <Surface labelledBy="job-intent-insufficient-title">
      <div className="grid gap-6 py-7">
        <div className="max-w-[560px]">
          <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]" id="job-intent-insufficient-title">还不能可靠判断求职方向</h2>
          <p className="m-0 mt-2 text-13 leading-[1.7] text-ink-secondary">依据不足时系统不会猜测方向，也不会提前发起岗位推荐。先补齐下面两项，再回到这里确认。</p>
          {/* 这一步的出口是另一页；本页唯一的主操作仍是页首的「添加岗位」，
              所以这里用文字链接，不和主操作抢实心按钮。 */}
          <p className="m-0 mt-2 text-13 leading-[1.7]">
            <Link className="font-(--weight-control) text-action-text no-underline hover:underline" href="/profile">前往个人背景填写这两项 →</Link>
          </p>
        </div>
        <div className="grid gap-px border-t border-line-quiet bg-line-quiet pt-px md:grid-cols-2">
          <div className="bg-paper pt-4 md:pr-8">
            <p className="m-0 text-13 font-(--weight-section) text-ink">求职目标</p>
            <p className="m-0 mt-1 text-12 leading-[1.6] text-ink-secondary">在个人背景里写清想做的方向，或至少填一个目标岗位名称。</p>
          </div>
          <div className="bg-paper pt-4 md:pl-8">
            <p className="m-0 text-13 font-(--weight-section) text-ink">工作或项目经历</p>
            <p className="m-0 mt-1 text-12 leading-[1.6] text-ink-secondary">一段经历就够，写清做了什么、解决什么问题，方向判断才有依据。</p>
          </div>
        </div>
      </div>
    </Surface> : null}
    {intent && intent.status !== "insufficient" && target ? <div className="grid min-w-0">
    <Surface labelledBy="nowcoder-recommendations-title">
      <SurfaceHead id="nowcoder-recommendations-title" title="推荐岗位"
        note={target ? undefined : "确认求职方向后自动查找公开岗位。"}
        action={
          <Button variant="secondary" size="sm" type="button" disabled={!ready || !intentReady || !intent || !target || nowcoderLoading || checkingOnce} onClick={() => void refreshDiscovery()}>
            {checkingOnce ? "正在刷新…" : nowcoderLoading ? "正在查找…" : currentRunActive ? "刷新进度" : "刷新推荐"}
          </Button>
        } />
      {/* 没有推荐结果时这一行原本仍会渲染：只剩一条悬空的分隔线和一段空白。 */}
      {records.length ? <div className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-line-quiet py-3">
        <SearchInput fluid value={query} onChange={setQuery} placeholder="搜索岗位或公司" label="搜索推荐岗位或公司" />
        <FilterSelect label="岗位地区" value={location} onChange={setLocation} options={[{ value: "", label: "全部地区" }, ...locations.map((value) => ({ value, label: value }))]} />
        <span className="flex-none text-12 tabular-nums text-ink-muted" aria-live="polite">{matchedRecords.length} 个结果</span>
      </div> : null}
      {checkNotice ? <p className="m-0 border-b border-line-quiet py-2.5 text-12 leading-[1.6] text-ink-secondary" role="status" aria-live="polite">{checkNotice}</p> : null}
      {!checkNotice && !currentRunActive && latestRun && (latestRun.status === "succeeded" || latestRun.status === "partial") ? (
        <p className="m-0 border-b border-line-quiet py-2.5 text-12 text-ink-muted">
          {latestRun.discovered_count > 0
            ? `刚刚更新 · 新增 ${latestRun.discovered_count} 个岗位`
            : "刚刚更新 · 暂时没有新岗位"}
        </p>
      ) : null}
      {currentRunActive && nowcoderRecords.length ? <p className="m-0 flex flex-wrap items-baseline gap-x-2 border-b border-line-quiet py-2.5 text-12 text-ink-secondary" role="status">
        <span className="font-(--weight-control) text-ink">{runStatusLabel}</span>
        <span>{runStatusText}</span>
        {checkedAt ? <span className="text-ink-muted tabular-nums" aria-live="polite">最近刷新 · {checkedAt.toLocaleTimeString("zh-CN", { hour12: false })}</span> : null}
      </p> : null}
      {!currentRunActive && staleRun ? <p className={NOTE}>{scopedRecords.length ? "当前方向还没有成功查找记录，以下是上次结果。" : "上次结果没有覆盖你选择的城市，查找完成后会自动更新。"}</p> : null}
      {nowcoderRecords.length ? <ul className="m-0 list-none p-0">{nowcoderRecords.map((item) => (
        <li className={JOB_ROW + " first:border-t-0"} key={`${item.platform}:${item.platform_job_id}`}>
          <div className="grid min-w-0 gap-1.5">
            <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
              <a className={JOB_TITLE} href={item.source_url} target="_blank" rel="noreferrer">{item.title}</a>
              <span className="text-14 font-(--weight-control) text-ink-secondary">{item.company || "公司信息未提供"}</span>
            </div>
            <div className="m-0 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-12 text-ink-muted">
              <span>{formatLocations(item.city || "城市未注明")}</span>
              <span className="tabular-nums text-ink-secondary">{item.salary ? formatSalary(item.salary) : "薪酬未公开"}</span>
              <span>{new Date(item.fetched_at).toLocaleDateString("zh-CN")} 更新</span>
              <details className="disclosure text-12 text-ink-secondary [&_p]:mt-1 [&_p]:whitespace-pre-wrap [&_p]:leading-[1.6]"><summary>岗位要求</summary><p>{item.requirements || "招聘页面未提供明确要求。"}</p>{item.duties ? <p>{item.duties}</p> : null}</details>
            </div>
          </div>
          <div className="flex flex-none flex-wrap items-center justify-end gap-x-4 gap-y-2 self-center max-md:justify-start">
            {actions(item)}
          </div>
        </li>
      ))}</ul> : records.length ? <EmptyState title="没有匹配筛选的岗位"
        actions={<Button variant="secondary" type="button" onClick={() => { setQuery(""); setLocation(""); }}>清除筛选</Button>}
      >试试其他岗位名称或地区。</EmptyState> : nowcoderLoading ? <div className="grid gap-1.5 py-4" role="status">
        <p className="m-0 text-13 text-ink">正在读取牛客岗位状态</p>
        <p className="m-0 text-12 leading-[1.6] text-ink-secondary">如果有正在进行的查找，会在这里显示进度和已找到的岗位。</p>
      </div> : currentRunActive ? <div className="grid gap-1.5 py-4" role="status">
        <p className="m-0 text-13 font-(--weight-control) text-ink">{runStatusLabel}</p>
        <p className="m-0 text-12 leading-[1.6] text-ink-secondary">{runStatusText}</p>
        {checkedAt ? <p className="m-0 text-12 tabular-nums text-ink-muted">最近刷新 · {checkedAt.toLocaleTimeString("zh-CN", { hour12: false })}</p> : null}
        {/* 查找进行中却还没有结果时，给出此刻就能做的两件事。 */}
        <p className="m-0 mt-1 text-12 leading-[1.6] text-ink-secondary">不想等的话，可以先<Button variant="link" className="mx-1" type="button" onClick={onAdd}>添加心仪岗位</Button>，或到<Link className="mx-1 text-action-text no-underline hover:underline" href="/roles?view=saved">我的岗位</Link>里从已有岗位开始准备。</p>
      </div> : nowcoder && !nowcoderLoading ? <EmptyState
        title={nowcoder.latest_run?.status === "failed" ? "暂时没有可显示的岗位" : "当前方向还没有匹配岗位"}
        actions={<Button variant="secondary" type="button" onClick={onAdd}>添加心仪岗位</Button>}
      >可以粘贴招聘链接，或手动填写岗位信息。</EmptyState> : null}
    </Surface>
    </div> : null}
    {preview ? <SideDrawer
      open
      title={preview.title}
      caption={[preview.company, preview.city].filter(Boolean).join(" · ")}
      labelledBy="nowcoder-comparison-title"
      onClose={() => setPreview(null)}
    >
      <RecommendationComparison key={preview.platform_job_id + ":" + preview.fetched_at} item={preview} />
    </SideDrawer> : null}
  </div>;
}
