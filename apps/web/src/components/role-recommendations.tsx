"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Surface, SurfaceHead } from "./ui/page-header";
import { EmptyState, ErrorNotice } from "./ui/states";
import { TextField } from "./ui/form";
import { Callout } from "./ui/states";
import { Button } from "./ui/shadcn";
import { FilterSelect, SearchInput } from "./ui/toolbar";
import SideDrawer from "./ui/overlays";
import { discoveryPollDeadline } from "../lib/job-discovery-poll";
import { createJobDiscovery, fetchJobDiscovery, fetchJobDiscoveryRun, fetchNowcoderComparison, fetchRoles, RoleApiError, saveNowcoderRole, type JobDiscoveryPlatform, type JobDiscoveryRun, type JobIntentSuggestion, type JobPostingRecommendation, type NowcoderComparison, type RoleRecord } from "../lib/roles-api";

const CANDIDATE = "inline-flex min-h-(--control-h) min-w-(--control-h-sm) items-center justify-start rounded-control border border-line-strong bg-paper px-2 text-left text-13 font-medium text-ink transition-colors duration-(--motion-fast) aria-pressed:border-action aria-pressed:bg-action-tint aria-pressed:text-action max-md:min-h-(--touch-min) max-md:min-w-(--touch-min)";
const ROW_ACTIONS = "flex flex-wrap items-center justify-end gap-x-4 gap-y-2 self-start pt-0.5 text-13 max-md:justify-start max-md:pt-0";
const NOTICE = "block my-4 rounded-control border-l-3 border-l-line-strong bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary [&_strong]:mb-1 [&_strong]:block [&_strong]:font-semibold [&_span]:block [&_a]:mt-2";
const NOTE = "m-0 mt-3 text-12 text-ink-muted";
const JOB_ROW = "grid grid-cols-[minmax(0,1fr)_auto] content-start items-start gap-x-8 gap-y-2.5 border-b border-line-quiet bg-paper py-4 max-md:grid-cols-[minmax(0,1fr)] max-md:py-4";
const JOB_TITLE = "inline-flex items-center text-16 font-(--weight-section) leading-[1.35] text-ink [overflow-wrap:anywhere] hover:text-action hover:underline max-md:min-h-(--touch-min)";

function failure(cause: unknown): string {
  const messages: Record<string, string> = {
    JOB_POSTING_NOT_FOUND: "这份牛客岗位已过期或不可读取，请更新推荐后再试。",
    JOB_POSTING_VERSION_CONFLICT: "这份牛客岗位内容已更新，请刷新推荐后核对新内容。",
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

  return <div className="text-14 leading-[1.65] [overflow-wrap:anywhere] [&_p]:text-ink-secondary [&_h3]:mt-6 [&_h3]:text-16">
    <Button variant="link" asChild><a href={item.source_url} target="_blank" rel="noreferrer">查看牛客招聘原页 ↗</a></Button>
    <h3>岗位要求与个人背景</h3>
    {error ? <ErrorNotice title="暂时无法读取能力差距" actions={<Button variant="secondary" type="button" onClick={() => setRetry((value) => value + 1)}>重试</Button>}>{error}</ErrorNotice> :
      !result ? <p role="status">正在对照个人背景…</p> :
      result.profile_revision === 0 ? <EmptyState title="先完善个人背景" actions={<Button variant="secondary" asChild><Link href="/profile">前往个人背景</Link></Button>}>填写经历后可查看岗位要求与背景的对照。</EmptyState> :
      result.requirements.length === 0 ? <EmptyState title="招聘原文没有可对照的岗位要求" /> :
      <>
        <p>根据已保存的个人背景逐项对照。未提及的要求可在准备时补充核对。</p>
        <ol className="m-0 list-none p-0">{result.requirements.map((requirement) => (
          <li key={requirement.line}>
            <strong className="font-semibold text-ink">{requirement.status === "related_background" ? "有相关经历" : "待核对"}</strong>
            <p className="mt-1 mb-1">{requirement.text}</p>
            {requirement.profile_entries.length ? <small className="text-ink-secondary">{requirement.profile_entries.map((entry) => entry.title).join("、")}</small> : null}
          </li>
        ))}</ol>
      </>}
    <details>
      <summary>查看岗位原文</summary>
      <h3>任职要求</h3>
      <p className="whitespace-pre-wrap">{item.requirements}</p>
      {item.duties ? <><h3>岗位职责</h3><p className="whitespace-pre-wrap">{item.duties}</p></> : null}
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
  const [direction, setDirection] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [confirmation, setConfirmation] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [canPreview, setCanPreview] = useState(false);
  const [nowcoder, setNowcoder] = useState<JobDiscoveryPlatform | null>(null);
  const [nowcoderError, setNowcoderError] = useState<string | null>(null);
  const [nowcoderLoading, setNowcoderLoading] = useState(false);
  const [nowcoderRefresh, setNowcoderRefresh] = useState(0);
  const [showAllNowcoder, setShowAllNowcoder] = useState(false);
  const saveBusy = useRef(false);
  const identities = useRef(new Map<string, string>());

  useEffect(() => {
    if (intent?.status !== "suggested") {
      setDirection("");
      return;
    }
    setDirection((current) => intent.candidates.some((candidate) => candidate.target === current)
      ? current : intent.candidates[0]?.target ?? "");
  }, [intent]);

  useEffect(() => {
    let active = true;
    void Promise.all([fetchRoles(), fetchRoles(true)]).then(([current, archived]) => {
      if (active) { setKnownRoles([...current, ...archived]); setKnownError(false); }
    }).catch(() => { if (active) setKnownError(true); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    if (!ready || !intentReady || intent?.status !== "confirmed" || !target) {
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
    async function poll(runId: string) {
      const startedAt = Date.now();
      const first = await fetchJobDiscoveryRun(runId);
      setRun(first);
      if (!["queued", "running"].includes(first.status)) {
        const latest = await fetchJobDiscovery();
        if (active) setNowcoder(latest.platforms.find((item) => item.platform === "nowcoder") ?? null);
        return;
      }
      const deadline = discoveryPollDeadline(first.started_at, startedAt);
      while (active && Date.now() < deadline) {
        const delay = Date.now() - startedAt < 90_000 ? 3000 : 10000;
        await new Promise((resolve) => window.setTimeout(resolve, delay));
        if (!active) return;
        const run = await fetchJobDiscoveryRun(runId);
        setRun(run);
        if (!["queued", "running"].includes(run.status)) {
          const latest = await fetchJobDiscovery();
          if (active) setNowcoder(latest.platforms.find((item) => item.platform === "nowcoder") ?? null);
          return;
        }
      }
    }
    async function load() {
      setNowcoderLoading(true);
      setNowcoderError(null);
      try {
        const snapshot = await fetchJobDiscovery();
        if (!active) return;
        setCanPreview(snapshot.comparison_available === true);
        const platform = snapshot.platforms.find((item) => item.platform === "nowcoder") ?? null;
        setNowcoder(platform);
        const latest = platform?.latest_run ?? null;
        if (latest && ["queued", "running"].includes(latest.status)) {
          await poll(latest.id);
          return;
        }
        const previousSuccess = platform?.last_success_run ?? null;
        const matches = previousSuccess?.query === target && previousSuccess.city === searchCity;
        const recent = matches && previousSuccess !== null &&
          Date.now() - Date.parse(previousSuccess.updated_at) < 24 * 60 * 60 * 1000;
        const latestFailedForCurrentSearch = latest?.query === target && latest.city === searchCity &&
          ["failed", "partial"].includes(latest.status);
        if (recent && nowcoderRefresh === 0) return;
        if (latestFailedForCurrentSearch && nowcoderRefresh === 0) return;

        const started = await createJobDiscovery(target, searchCity);
        setRun(started);
        await poll(started.id);
      } catch (cause) {
        if (cause instanceof RoleApiError && cause.code === "DISCOVERY_IN_PROGRESS") {
          try {
            const latest = await fetchJobDiscovery();
            const platform = latest.platforms.find((item) => item.platform === "nowcoder") ?? null;
            if (active) setNowcoder(platform);
            if (active && platform?.latest_run && ["queued", "running"].includes(platform.latest_run.status)) {
              await poll(platform.latest_run.id);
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
    const selected = direction.trim();
    if (!selected || confirming) return;
    setConfirming(true);
    setConfirmation(null);
    const result = await onConfirmTarget(selected);
    if (result.ok) {
      setConfirmation({ tone: "success", message: "求职方向已确认，正在开始岗位推荐。" });
    } else {
      setConfirmation({ tone: "error", message: result.message });
    }
    setConfirming(false);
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
    if (record?.archived) return <p className="m-0 text-13 text-action max-md:min-h-(--touch-min)" role="status">此岗位已归档，可在“我的岗位 → 已归档”恢复。</p>;
    return record ? <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-13">
      <span className="text-13 text-action" role="status">已加入我的岗位</span>
      <Button variant="link" asChild><Link href={"/roles/" + record.id}>查看能力差距</Link></Button>
      <Button size="sm" asChild><Link href={"/research/new?roleId=" + record.id}>设置面试准备</Link></Button>
    </div> : <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-13">
      {canPreview ? <Button variant="link" type="button" onClick={() => setPreview(item)}>查看能力差距</Button> : null}
      <Button variant="secondary" size="sm" type="button" disabled={saving !== null} onClick={() => void save(item)}>{saving === item.source_url ? "正在保存…" : "加入我的岗位"}</Button>
    </div>;
  }

  const needle = query.trim().toLocaleLowerCase();
  const records = nowcoder?.records ?? [];
  const locations = [...new Set(records.flatMap((item) => item.city ? [item.city] : []))].sort();
  const filterChanged = () => setShowAllNowcoder(false);
  const matchedRecords = records.filter((item) => (!location || item.city === location) &&
    (!needle || `${item.title} ${item.company ?? ""} ${item.career ?? ""}`.toLocaleLowerCase().includes(needle)));
  const nowcoderRecords = showAllNowcoder ? matchedRecords : matchedRecords.slice(0, 5);
  const hiddenCount = matchedRecords.length - nowcoderRecords.length;
  const latestRun = nowcoder?.latest_run ?? null;
  const currentRunActive = latestRun !== null && ["queued", "running"].includes(latestRun.status);
  const nowcoderStatus = nowcoderLoading || currentRunActive ? "正在查找" :
    nowcoder?.status === "available" ? "已连接" :
    nowcoder?.status === "temporarily_unavailable" ? "暂时不可用" : "等待查找";
  return <div className="min-w-0">
    {nowcoderError ? <ErrorNotice title="牛客岗位状态暂不可用" actions={<Button variant="secondary" type="button" onClick={() => setNowcoderRefresh((value) => value + 1)}>重试</Button>}>{nowcoderError}</ErrorNotice> : null}
    {latestRun?.status === "failed" ? <ErrorNotice title="牛客本次查找未完成" actions={<Button variant="secondary" type="button" onClick={() => setNowcoderRefresh((value) => value + 1)}>重新查找</Button>}>{discoveryFailure(latestRun.error_code)}{nowcoder?.last_success_at ? ` 已保留 ${new Date(nowcoder.last_success_at).toLocaleString("zh-CN")} 的成功结果。` : ""}</ErrorNotice> : null}
    {saveError ? <ErrorNotice title="保存岗位未完成">{saveError}</ErrorNotice> : null}
    {knownError ? <p className="m-0 text-13 text-ink-secondary" role="status">暂时无法核对已收藏岗位。<Button variant="link" className="ml-1" type="button" onClick={() => setRefresh((value) => value + 1)}>重新读取</Button></p> : null}
    {!ready ? <p role="status">等待个人背景读取完成…</p> : !intentReady ? <p role="status">正在根据个人背景整理求职方向…</p> : intentError ? <ErrorNotice
      title="暂时无法读取求职方向"
      actions={<><Button variant="secondary" type="button" onClick={onRetryIntent}>重新读取</Button><Button variant="secondary" asChild><Link href="/profile">查看个人背景</Link></Button></>}
    >系统不会在方向确认前请求岗位推荐。你仍可通过上方按钮添加招聘链接或手动填写岗位。</ErrorNotice> : intent?.status === "suggested" ? <Surface labelledBy="job-intent-suggestion-title" className="mb-4">
      <SurfaceHead id="job-intent-suggestion-title" title="确认求职方向" note="系统根据已保存的经历整理了方向。选定或改写后确认，才会开始查找岗位。" />
      <div className="grid gap-x-8 gap-y-4 py-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="grid min-w-0 gap-3">
          <div className="flex flex-wrap gap-2" role="group" aria-label="系统整理的求职方向建议">
          {intent.candidates.map((candidate, index) => <button
              key={`${candidate.target}-${index}`}
              className={CANDIDATE}
              type="button"
              aria-pressed={direction === candidate.target}
              onClick={() => { setDirection(candidate.target); setConfirmation(null); }}
            >
              建议 {index + 1} · {candidate.target}
            </button>)}
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-[240px] flex-1">
              <TextField
                label="方向名称（可修改）"
                maxLength={160}
                value={direction}
                onChange={(event) => { setDirection(event.target.value); setConfirmation(null); }}
                placeholder="例如：后端工程师"
              />
            </div>
            <Button type="button" disabled={!direction.trim() || confirming} onClick={() => void confirmDirection()}>{confirming ? "正在确认…" : "确认并查找岗位"}</Button>
            <Button variant="link" asChild><Link href="/profile">调整经历</Link></Button>
          </div>
          {confirmation ? <p className={confirmation.tone === "error" ? "m-0 text-12 text-danger" : "m-0 text-12 text-ink-secondary"} role={confirmation.tone === "error" ? "alert" : "status"}>{confirmation.message}</p> : null}
        </div>
        <div className="min-w-0 border-t border-line-quiet pt-3 xl:border-l xl:border-t-0 xl:pl-6 xl:pt-0">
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
          <h2 className="m-0 text-18 leading-[1.3] font-(--weight-title) tracking-[-0.01em] text-ink" id="job-intent-insufficient-title">还不能可靠判断求职方向</h2>
          <p className="m-0 mt-2 text-13 leading-[1.7] text-ink-secondary">依据不足时系统不会猜测方向，也不会提前发起岗位推荐。先补齐下面两项，再回到这里确认。</p>
          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2">
            <Button asChild><Link href="/profile">完善个人背景</Link></Button>
            <Button variant="link" type="button" onClick={onAdd}>先手动添加一个岗位</Button>
          </div>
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
    {intent?.status === "confirmed" && target ? <div className="grid min-w-0 gap-x-10 gap-y-6 xl:grid-cols-[minmax(0,1fr)_260px] xl:items-start">
    <Surface labelledBy="nowcoder-recommendations-title">
      <SurfaceHead id="nowcoder-recommendations-title" title="牛客公开岗位"
        note={target ? `按“${target}”${city ? ` · ${city}` : ""}查找。` : "确认求职方向后自动查找公开岗位。"}
        action={<Button variant="secondary" size="sm" type="button" disabled={!ready || !intentReady || intent?.status !== "confirmed" || !target || nowcoderLoading} onClick={() => setNowcoderRefresh((value) => value + 1)}>
          {nowcoderLoading ? "正在查找…" : currentRunActive ? "检查进度" : "重新查找"}
        </Button>} />
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-line-quiet py-3">
        {records.length ? <>
          <SearchInput fluid value={query} onChange={(value) => { setQuery(value); filterChanged(); }} placeholder="搜索岗位或公司" label="搜索推荐岗位或公司" />
          <FilterSelect label="岗位地区" value={location} onChange={(value) => { setLocation(value); filterChanged(); }} options={[{ value: "", label: "全部地区" }, ...locations.map((value) => ({ value, label: value }))]} />
          <span className="flex-none text-12 tabular-nums text-ink-muted" aria-live="polite">{matchedRecords.length} 个岗位</span>
        </> : null}
      </div>
      {currentRunActive ? <div className={NOTICE} role="status">
        <strong className="block mb-1 font-semibold">牛客岗位正在后台查找</strong>
        <span className="block">{latestRun.status === "queued" ? "任务已排队。可以先浏览已保存岗位，稍后再回来。" : "正在逐条核对公开岗位，查询频率受招聘平台限速。"}</span>
        {!nowcoderLoading ? <span className="block">已暂停自动刷新。稍后可以手动检查进度。</span> : null}
        <Button variant="link" asChild><Link href="/roles?view=saved">查看我的岗位</Link></Button>
      </div> : null}
      {nowcoder && nowcoder.last_success_run && (nowcoder.last_success_run.query !== target || nowcoder.last_success_run.city !== (city.trim() || null)) ? <p className={NOTE}>当前岗位方向还没有成功查找记录。列表仅展示上次查找的结果。</p> : null}
      {nowcoderRecords.length ? <ul className="m-0 list-none p-0">{nowcoderRecords.map((item) => (
        <li className={JOB_ROW + " border-t border-line-quiet last:border-b-0"} key={`${item.platform}:${item.platform_job_id}`}>
          <div className="grid min-w-0 gap-1.5">
            <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
              <a className={JOB_TITLE} href={item.source_url} target="_blank" rel="noreferrer">{item.title}</a>
              <span className="text-13 text-ink-secondary">{item.company || "公司信息未提供"}</span>
              <span className="text-13 text-ink-muted">{item.city || "城市未注明"}</span>
              <span className="text-13 tabular-nums text-ink-secondary">{item.salary || "薪酬未公开"}</span>
            </div>
            <div className="m-0 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-12 text-ink-muted">
              {item.recommendation_reason
                ? <span className="text-action-text">背景提到 {item.recommendation_reason.skill} · {item.recommendation_reason.profile_title}</span>
                : <span>未匹配到背景关键词</span>}
              <span>牛客 · {new Date(item.fetched_at).toLocaleDateString("zh-CN")}</span>
              <details className="text-12 text-ink-secondary [&_summary]:w-fit [&_summary]:cursor-pointer [&_summary]:max-md:inline-flex [&_summary]:max-md:min-h-(--touch-min) [&_summary]:max-md:items-center [&_p]:mt-1 [&_p]:whitespace-pre-wrap [&_p]:leading-[1.6]"><summary>岗位要求</summary><p>{item.requirements || "招聘页面未提供明确要求。"}</p>{item.duties ? <p>{item.duties}</p> : null}</details>
            </div>
          </div>
          <div className="flex flex-none flex-wrap items-center justify-end gap-x-4 gap-y-2 self-center max-md:justify-start">
            {actions(item)}
          </div>
        </li>
      ))}</ul> : records.length ? <EmptyState title="没有匹配筛选的岗位"
        actions={<Button variant="secondary" type="button" onClick={() => { setQuery(""); setLocation(""); filterChanged(); }}>清除筛选</Button>}
      >试试其他岗位名称或地区。</EmptyState> : nowcoder && !nowcoderLoading && !currentRunActive ? <EmptyState
        title={nowcoder.latest_run?.status === "failed" ? "暂时没有可显示的牛客岗位" : "当前方向还没有匹配岗位"}
        actions={<><Button variant="secondary" type="button" onClick={onAdd}>添加心仪岗位</Button><Button variant="link" asChild><Link href="/roles?view=saved">查看我的岗位</Link></Button></>}
      >可以粘贴招聘链接，或手动填写岗位信息。</EmptyState> : null}
      {hiddenCount > 0 ? <Button variant="link" className="max-md:min-h-(--touch-min)" type="button" onClick={() => setShowAllNowcoder(true)}>查看全部 {matchedRecords.length} 个岗位</Button> : null}
      {nowcoder?.last_success_at ? <p className="m-0 flex flex-wrap items-baseline gap-x-3 border-t border-line-quiet py-2.5 text-11 text-ink-muted">
        来自最近一次成功查找 · 职位状态以牛客原页为准
        {latestRun?.status === "partial" ? <span className="tabular-nums">· 本次可读 {latestRun.scanned_count} / 未读 {latestRun.skipped_count}</span> : null}
      </p> : null}
    </Surface>
    <aside className="flex min-w-0 flex-col gap-4 border-t border-line pt-4 xl:border-t-0 xl:pt-0" aria-label="本次查找范围">
      <div className="flex items-center gap-2 text-12 text-ink-muted">
        <span className={`size-1.5 rounded-full ${nowcoder?.status === "available" ? "bg-success" : "bg-line-strong"}`} aria-hidden="true" />
        {!ready || !intentReady ? "正在读取求职方向…" : nowcoderStatus}
      </div>
      <dl className="m-0 grid gap-3">
        <div className="min-w-0 border-b border-line-quiet pb-3">
          <dt className="text-11 text-ink-muted">查找方向</dt>
          <dd className="m-0 mt-0.5 text-13 leading-[1.5] text-ink [overflow-wrap:anywhere]">{target}</dd>
        </div>
        <div className="min-w-0 border-b border-line-quiet pb-3">
          <dt className="text-11 text-ink-muted">城市</dt>
          <dd className="m-0 mt-0.5 text-13 leading-[1.5] text-ink">{city || "不限"}</dd>
        </div>
        <div className="min-w-0 border-b border-line-quiet pb-3">
          <dt className="text-11 text-ink-muted">来源</dt>
          <dd className="m-0 mt-0.5 text-13 leading-[1.5] text-ink">牛客公开岗位</dd>
        </div>
        <div className="min-w-0 border-b border-line-quiet pb-3">
          <dt className="text-11 text-ink-muted">上次成功查找</dt>
          <dd className="m-0 mt-0.5 text-13 leading-[1.5] text-ink tabular-nums">{nowcoder?.last_success_at ? new Date(nowcoder.last_success_at).toLocaleString("zh-CN") : "尚无记录"}</dd>
        </div>
        <div className="min-w-0">
          <dt className="text-11 text-ink-muted">本次读取</dt>
          <dd className="m-0 mt-0.5 text-13 leading-[1.5] text-ink tabular-nums">
            {latestRun?.status === "partial" ? `可读 ${latestRun.scanned_count} · 未读 ${latestRun.skipped_count}` : nowcoder?.status === "available" ? `${records.length} 个岗位` : "尚未完成"}
          </dd>
        </div>
      </dl>
      <Button variant="secondary" size="sm" className="w-fit" asChild><Link href="/roles?view=saved">我的岗位</Link></Button>
      <p className="m-0 text-11 leading-[1.6] text-ink-muted">推荐只展示最近一次成功查找的结果，职位是否仍在招聘以牛客原页为准。</p>
    </aside>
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
