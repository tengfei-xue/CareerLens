"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { SectionHead } from "./ui/page-header";
import SideDrawer from "./ui/overlays";
import { EmptyState, ErrorNotice } from "./ui/states";
import { TextField } from "./ui/form";
import { createJobDiscovery, discoverRoles, fetchJobDiscovery, fetchJobDiscoveryRun, fetchRoles, RoleApiError, saveDiscoveredRole, saveNowcoderRole, type DiscoveredRole, type JobDiscoveryPlatform, type JobDiscoveryRun, type JobIntentSuggestion, type JobPostingRecommendation, type RoleDiscovery, type RoleRecord } from "../lib/roles-api";

function failure(cause: unknown): string {
  const messages: Record<string, string> = {
    ROLE_DISCOVERY_TARGET_REQUIRED: "请先在个人背景中设置求职方向。",
    ROLE_DISCOVERY_TARGET_UNSUPPORTED: "当前来源主要覆盖技术岗位，暂时没有适合此求职方向的推荐。",
    ROLE_DISCOVERY_RATE_LIMITED: "来源请求较频繁，请稍后再试。",
    ROLE_DISCOVERY_CANDIDATE_NOT_FOUND: "此岗位已不在最新来源中，请刷新推荐或查看招聘原页。",
    ROLE_DISCOVERY_CANDIDATE_CHANGED: "招聘原文已更新，请关闭详情并更新推荐，核对新内容后再加入。",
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
    unsupported_city: "BOSS直聘暂不支持这个城市代码。",
    security_check_required: "BOSS直聘本次安全校验未通过，请稍后重试。",
    access_denied: "BOSS直聘拒绝了本次读取，请稍后重试或改用链接导入。",
    verification_required: "BOSS直聘要求人工验证，本轮查找已停止。",
    no_search_results: "BOSS直聘本次没有返回岗位。",
    browser_collector_missing: "采集环境缺少浏览器组件，请联系管理员。",
  };
  return code ? messages[code] ?? "这次岗位查找没有完成。" : "这次岗位查找没有完成。";
}

const ZHIPIN_SUPPORTED_CITIES = [
  "北京", "上海", "深圳", "广州", "杭州", "成都", "南京", "武汉", "西安", "重庆",
  "苏州", "厦门", "长沙", "郑州", "天津", "合肥", "济南", "青岛", "大连", "宁波",
];

function zhipinSupportedCity(city: string): boolean {
  return ZHIPIN_SUPPORTED_CITIES.includes(city.trim()) || /^[1-9][0-9]{3,8}$/.test(city.trim());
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
  const [result, setResult] = useState<RoleDiscovery | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [query, setQuery] = useState("");
  const [location, setLocation] = useState("");
  const [selected, setSelected] = useState<DiscoveredRole | null>(null);
  const [saved, setSaved] = useState<Record<string, RoleRecord>>({});
  const [knownRoles, setKnownRoles] = useState<RoleRecord[]>([]);
  const [knownError, setKnownError] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [direction, setDirection] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [confirmation, setConfirmation] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [nowcoder, setNowcoder] = useState<JobDiscoveryPlatform | null>(null);
  const [nowcoderError, setNowcoderError] = useState<string | null>(null);
  const [nowcoderLoading, setNowcoderLoading] = useState(false);
  const [nowcoderRefresh, setNowcoderRefresh] = useState(0);
  const [zhipin, setZhipin] = useState<JobDiscoveryPlatform | null>(null);
  const [zhipinError, setZhipinError] = useState<string | null>(null);
  const [zhipinLoading, setZhipinLoading] = useState(false);
  const [zhipinRefresh, setZhipinRefresh] = useState(0);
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
    if (!ready || !intentReady || intent?.status !== "confirmed" || !target) return;
    let active = true;
    setLoading(true); setError(null);
    void discoverRoles().then((data) => {
      if (active) { setResult(data); setLocation(""); }
    }).catch((cause) => { if (active) setError(failure(cause)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [ready, intentReady, intent?.status, target, refresh]);

  useEffect(() => {
    if (!ready || !intentReady || intent?.status !== "confirmed" || !target) return;
    let active = true;
    const searchCity = city.trim() || null;
    const setRun = (run: JobDiscoveryRun) => {
      setNowcoder((current) => current ? { ...current, latest_run: run } : current);
    };
    async function poll(runId: string) {
      const startedAt = Date.now();
      const deadline = startedAt + 25 * 60 * 1000;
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

  useEffect(() => {
    if (!ready || !intentReady || intent?.status !== "confirmed" || !target) return;
    let active = true;
    const searchCity = city.trim() || null;
    const setRun = (run: JobDiscoveryRun) => {
      setZhipin((current) => current ? { ...current, latest_run: run } : current);
    };
    async function pollZhipin(runId: string) {
      const startedAt = Date.now();
      const deadline = startedAt + 25 * 60 * 1000;
      while (active && Date.now() < deadline) {
        const delay = Date.now() - startedAt < 90_000 ? 3000 : 10000;
        await new Promise((resolve) => window.setTimeout(resolve, delay));
        if (!active) return;
        const run = await fetchJobDiscoveryRun(runId);
        setRun(run);
        if (!["queued", "running"].includes(run.status)) {
          const latest = await fetchJobDiscovery();
          if (active) setZhipin(latest.platforms.find((item) => item.platform === "zhipin") ?? null);
          return;
        }
      }
    }
    async function loadZhipin() {
      setZhipinLoading(true);
      setZhipinError(null);
      try {
        const snapshot = await fetchJobDiscovery();
        if (!active) return;
        const platform = snapshot.platforms.find((item) => item.platform === "zhipin") ?? null;
        setZhipin(platform);
        const latest = platform?.latest_run ?? null;
        if (latest && ["queued", "running"].includes(latest.status)) {
          await pollZhipin(latest.id);
          return;
        }
        const previousSuccess = platform?.last_success_run ?? null;
        const matches = previousSuccess?.query === target && previousSuccess.city === searchCity;
        const recent = matches && previousSuccess !== null &&
          Date.now() - Date.parse(previousSuccess.updated_at) < 24 * 60 * 60 * 1000;
        const latestFailedForCurrentSearch = latest?.query === target && latest.city === searchCity &&
          ["failed", "partial"].includes(latest.status);
        if (recent && zhipinRefresh === 0) return;
        if (latestFailedForCurrentSearch && zhipinRefresh === 0) return;
        if (searchCity && !zhipinSupportedCity(searchCity) && zhipinRefresh === 0) return;

        const started = await createJobDiscovery(target, searchCity, "zhipin");
        setRun(started);
        await pollZhipin(started.id);
      } catch (cause) {
        if (cause instanceof RoleApiError && cause.code === "DISCOVERY_IN_PROGRESS") {
          try {
            const latest = await fetchJobDiscovery();
            const platform = latest.platforms.find((item) => item.platform === "zhipin") ?? null;
            if (active) setZhipin(platform);
            if (active && platform?.latest_run && ["queued", "running"].includes(platform.latest_run.status)) {
              await pollZhipin(platform.latest_run.id);
            }
            return;
          } catch { /* Show the regular status error if the active run cannot be read. */ }
        }
        if (active) setZhipinError("暂时无法读取 BOSS直聘岗位状态。已保存的岗位仍可使用，你也可以稍后重试或手动添加岗位。");
      } finally {
        if (active) setZhipinLoading(false);
      }
    }
    void loadZhipin();
    return () => { active = false; };
  }, [ready, intentReady, intent?.status, target, city, zhipinRefresh]);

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

  async function save(item: DiscoveredRole | JobPostingRecommendation) {
    if (saveBusy.current) return;
    const key = item.source_url;
    saveBusy.current = true; setSaving(key); setSaveError(null);
    const requestId = identities.current.get(key) ?? crypto.randomUUID();
    identities.current.set(key, requestId);
    try {
      const role = "platform_job_id" in item
        ? await saveNowcoderRole(item, requestId)
        : await saveDiscoveredRole(item.provider_id, requestId, item.candidate_sha256);
      setSaved((previous) => ({ ...previous, [key]: role }));
      onSaved();
    } catch (cause) {
      setSaveError(cause instanceof RoleApiError && ["ROLE_DISCOVERY_CANDIDATE_NOT_FOUND", "ROLE_DISCOVERY_CANDIDATE_CHANGED", "JOB_POSTING_NOT_FOUND", "JOB_POSTING_VERSION_CONFLICT"].includes(cause.code ?? "")
        ? failure(cause) : "保存结果尚未确认，请重试。重复保存不会覆盖已有岗位。");
    } finally { saveBusy.current = false; setSaving(null); }
  }

  function actions(item: DiscoveredRole | JobPostingRecommendation) {
    const record = saved[item.source_url] ?? knownRoles.find((role) => role.source_url === item.source_url);
    if (record?.archived) return <p className="role-discovery-saved" role="status">此岗位已归档，可在“我的岗位 → 已归档”恢复。</p>;
    return record ? <div className="role-discovery-actions">
      <span className="role-discovery-saved" role="status">已加入我的岗位</span>
      <Link className="link-action" href={"/roles/" + record.id}>查看能力差距</Link>
      <Link className="btn btn-primary btn-sm" href={"/research/new?roleId=" + record.id}>设置面试准备</Link>
    </div> : <button className="btn btn-secondary btn-sm" type="button" disabled={saving !== null} onClick={() => void save(item)}>{saving === item.source_url ? "正在保存…" : "加入我的岗位"}</button>;
  }

  const needle = query.trim().toLocaleLowerCase();
  const visible = result?.items.filter((item) => (!location || item.location === location) &&
    (!needle || `${item.title} ${item.company}`.toLocaleLowerCase().includes(needle))) ?? [];
  const locations = [...new Set(result?.items.map((item) => item.location) ?? [])].sort();
  const nowcoderRecords = nowcoder?.records.filter((item) => (!location || item.city === location) &&
    (!needle || `${item.title} ${item.company ?? ""} ${item.career ?? ""}`.toLocaleLowerCase().includes(needle))) ?? [];
  const zhipinRecords = zhipin?.records.filter((item) => (!location || item.city === location) &&
    (!needle || `${item.title} ${item.company ?? ""} ${item.career ?? ""}`.toLocaleLowerCase().includes(needle))) ?? [];
  const latestRun = nowcoder?.latest_run ?? null;
  const currentRunActive = latestRun !== null && ["queued", "running"].includes(latestRun.status);
  const nowcoderStatus = nowcoderLoading || currentRunActive ? "正在查找" :
    nowcoder?.status === "available" ? "已连接" :
    nowcoder?.status === "temporarily_unavailable" ? "暂时不可用" : "等待查找";
  const zhipinLatestRun = zhipin?.latest_run ?? null;
  const zhipinRunActive = zhipinLatestRun !== null && ["queued", "running"].includes(zhipinLatestRun.status);
  const cityUsable = !city.trim() || zhipinSupportedCity(city);
  const zhipinStatus = zhipinLoading || zhipinRunActive ? "正在查找" :
    zhipin?.status === "available" ? "已连接" :
    zhipin?.status === "temporarily_unavailable" ? "暂时不可用" : "等待查找";

  return <section className="recommendation-section" aria-labelledby="recommendation-title">
    <SectionHead title={<span id="recommendation-title">为你推荐的岗位</span>}
      note="先按求职方向筛选，再对照你的个人背景整理准备重点。"
      action={<button className="btn btn-secondary btn-sm" type="button" disabled={!ready || !intentReady || intent?.status !== "confirmed" || !target || loading || nowcoderLoading || zhipinLoading} onClick={() => { setRefresh((value) => value + 1); setNowcoderRefresh((value) => value + 1); setZhipinRefresh((value) => value + 1); }}>{loading || nowcoderLoading || zhipinLoading ? "正在更新…" : "更新推荐"}</button>} />
    <div className="role-discovery-scope">
      <div><strong>Jobicy · 国际远程技术岗位</strong><span>保留岗位原始地区限制，尚未按你的城市或工作许可筛选。</span></div>
      <p><button className="link-action" type="button" onClick={onAdd}>添加招聘链接或手动填写</button></p>
    </div>
    <div className="role-platform-statuses" aria-label="招聘来源状态">
      <div className="role-platform-status" data-state={nowcoder?.status ?? "user_action_required"}>
        <div><strong>牛客</strong><span>公开岗位自动查找</span></div>
        <div><strong>{nowcoderStatus}</strong><small>{nowcoder?.last_success_at ? `上次成功：${new Date(nowcoder.last_success_at).toLocaleString("zh-CN")}` : "尚无成功查找记录"}</small></div>
      </div>
      <div className="role-platform-status" data-state={zhipin?.status ?? (cityUsable ? "user_action_required" : "not-connected")}>
        <div><strong>BOSS直聘</strong><span>{cityUsable ? "公开岗位浏览器采集" : "该城市暂不支持自动查找"}</span></div>
        <div>
          {cityUsable ? <>
            <strong>{zhipinStatus}</strong>
            <small>{zhipin?.last_success_at ? `上次成功：${new Date(zhipin.last_success_at).toLocaleString("zh-CN")}` : "尚无成功查找记录"}</small>
          </> : <button className="link-action" type="button" onClick={onAdd}>粘贴岗位链接</button>}
        </div>
      </div>
    </div>
    {result ? <p className="role-discovery-freshness">来源获取于 {new Date(result.checked_at).toLocaleString("zh-CN")} · 来源每小时缓存 · 当前仅覆盖该来源的部分公开岗位</p> : null}
    {loading ? <p className="role-list-loading" role="status">正在获取公开岗位并对照个人背景…</p> : null}
    {error ? <ErrorNotice title={result ? "Jobicy 本次更新未完成，以下保留上次结果" : "Jobicy 岗位暂不可用"}>{error}</ErrorNotice> : null}
    {nowcoderError ? <ErrorNotice title="牛客岗位状态暂不可用" actions={<button className="btn btn-secondary" type="button" onClick={() => setNowcoderRefresh((value) => value + 1)}>重试</button>}>{nowcoderError}</ErrorNotice> : null}
    {zhipinError ? <ErrorNotice title="BOSS直聘岗位状态暂不可用" actions={<button className="btn btn-secondary" type="button" onClick={() => setZhipinRefresh((value) => value + 1)}>重试</button>}>{zhipinError}</ErrorNotice> : null}
    {latestRun?.status === "partial" ? <p className="role-discovery-freshness" role="status">本次查找部分完成：已读取 {latestRun.scanned_count} 条，跳过 {latestRun.skipped_count} 条异常页面；其余岗位仍可查看。</p> : null}
    {latestRun?.status === "failed" ? <ErrorNotice title="牛客本次查找未完成" actions={<button className="btn btn-secondary" type="button" onClick={() => setNowcoderRefresh((value) => value + 1)}>重新查找</button>}>{discoveryFailure(latestRun.error_code)}{nowcoder?.last_success_at ? ` 已保留 ${new Date(nowcoder.last_success_at).toLocaleString("zh-CN")} 的成功结果。` : ""}</ErrorNotice> : null}
    {saveError ? <p className="field-error" role="alert">{saveError}</p> : null}
    {knownError ? <p role="status">暂时无法核对已收藏岗位，可更新推荐后重试。重复加入不会覆盖已有岗位。</p> : null}
    {!ready ? <p role="status">等待个人背景读取完成…</p> : !intentReady ? <p role="status">正在根据个人背景整理求职方向…</p> : intentError ? <ErrorNotice
      title="暂时无法读取求职方向"
      actions={<><button className="btn btn-secondary" type="button" onClick={onRetryIntent}>重新读取</button><Link className="btn btn-secondary" href="/profile">查看个人背景</Link></>}
    >系统不会在方向确认前请求岗位推荐。你仍可通过上方按钮添加招聘链接或手动填写岗位。</ErrorNotice> : intent?.status === "suggested" ? <section className="saved-roles-section" aria-labelledby="job-intent-suggestion-title">
      <SectionHead title={<span id="job-intent-suggestion-title">确认求职方向</span>} note="系统根据已保存的经历整理出以下方向。你可以选择建议、修改名称，确认后再开始岗位推荐。" />
      <div className="job-intent-confirm">
        <div className="job-intent-candidates" role="group" aria-label="系统整理的求职方向建议">
          {intent.candidates.map((candidate, index) => <button
            key={`${candidate.target}-${index}`}
            className="btn btn-secondary"
            type="button"
            aria-pressed={direction === candidate.target}
            onClick={() => { setDirection(candidate.target); setConfirmation(null); }}
          >
            建议 {index + 1} · {candidate.target}
          </button>)}
        </div>
        <TextField
          label="确认求职方向"
          maxLength={160}
          value={direction}
          onChange={(event) => { setDirection(event.target.value); setConfirmation(null); }}
          placeholder="例如：后端工程师"
        />
        <div className="job-intent-evidence">
          {intent.candidates.map((candidate) => <div key={`evidence-${candidate.target}`}>
            <strong>{candidate.target}</strong>
            <ul>
              {candidate.evidence.map((evidence, index) => <li key={`${evidence.section}-${evidence.title}-${index}`}>
                {evidence.section === "basics" ? "基本信息" : evidence.section === "work" ? "工作经历" : evidence.section === "projects" ? "项目经历" : "学习经历"} · {evidence.title}
                {evidence.matched_terms.length ? <span className="muted">（{evidence.matched_terms.join("、")}）</span> : null}
              </li>)}
            </ul>
          </div>)}
        </div>
        {confirmation ? <p className={confirmation.tone === "error" ? "field-error" : undefined} role={confirmation.tone === "error" ? "alert" : "status"}>{confirmation.message}</p> : null}
        <div className="job-intent-actions">
          <button className="btn btn-primary" type="button" disabled={!direction.trim() || confirming} onClick={() => void confirmDirection()}>{confirming ? "正在确认…" : "确认并推荐岗位"}</button>
          <Link className="link-action" href="/profile">回到个人背景调整经历</Link>
        </div>
      </div>
    </section> : intent?.status === "insufficient" ? <EmptyState
      title="还不能可靠判断求职方向"
      actions={<Link className="btn btn-primary" href="/profile">完善个人背景</Link>}
    >请补充求职目标、工作或项目经历。系统不会在依据不足时猜测方向，也不会提前发起岗位推荐。</EmptyState> : null}
    {result ? <>
      <div className="role-discovery-filters">
        <label className="role-search"><input type="search" aria-label="搜索推荐岗位或公司" placeholder="搜索岗位或公司" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
        <label>岗位地区<select aria-label="岗位地区" value={location} onChange={(event) => setLocation(event.target.value)}><option value="">全部地区</option>{locations.map((value) => <option key={value}>{value}</option>)}</select></label>
        <span aria-live="polite">{visible.length} 个岗位</span>
      </div>
      {visible.length ? <ul className="role-discovery-list">{visible.map((item) => <li key={item.provider_id}>
        <div className="role-discovery-job"><button className="role-discovery-title" type="button" onClick={() => { setSelected(item); setSaveError(null); }}>{item.title}</button><span>{item.company} · {item.location}</span><small>来源：<a href={item.source_url} target="_blank" rel="noreferrer">Jobicy · 查看招聘原页 ↗</a> · 发布于 {new Date(item.published_at).toLocaleDateString("zh-CN")}</small></div>
        <div className="role-discovery-reason"><span>符合你的{item.recommendation_reasons.join("、")}方向</span><p>{item.comparison.summary.related_background_count} 项要求有相关背景 · {item.comparison.summary.not_mentioned_count} 项个人背景未提及</p><button type="button" className="link-action" onClick={() => { setSelected(item); setSaveError(null); }}>查看岗位与背景对照</button></div>
        <div className="role-discovery-row-actions">{actions(item)}</div>
      </li>)}</ul> : result.items.length ? <EmptyState title="没有匹配筛选的岗位" actions={<button className="btn btn-secondary" type="button" onClick={() => { setQuery(""); setLocation(""); }}>清除筛选</button>}>试试其他岗位名称或地区。</EmptyState> : nowcoderRecords.length ? <p className="role-source-empty-note">Jobicy 暂无符合方向的岗位，下面显示牛客公开岗位。</p> : <EmptyState title="此来源暂无符合方向的岗位" actions={<button className="btn btn-secondary" type="button" onClick={onAdd}>添加心仪岗位</button>}>你仍可添加其他招聘平台上找到的岗位。</EmptyState>}
      <p className="local-storage-note">背景对照依据已保存文字中的关键词，不代表能力评估。“未提及”表示待确认；招聘状态请以原页为准。</p>
    </> : null}
    <section className="nowcoder-recommendations" aria-labelledby="nowcoder-recommendations-title">
      <SectionHead title={<span id="nowcoder-recommendations-title">牛客公开岗位</span>}
        note={target ? `按“${target}”${city ? ` · ${city}` : ""}查找，匹配理由以公开岗位信息为准。` : "确认求职方向后，系统会自动查找公开岗位。"}
        action={<button className="btn btn-secondary btn-sm" type="button" disabled={!ready || !intentReady || intent?.status !== "confirmed" || !target || nowcoderLoading} onClick={() => setNowcoderRefresh((value) => value + 1)}>
          {nowcoderLoading ? "正在查找…" : currentRunActive ? "检查进度" : "重新查找"}
        </button>} />
      {nowcoderLoading || currentRunActive ? <p className="role-list-loading" role="status">
        {nowcoderLoading ? "牛客岗位正在后台查找，结果会在完成后自动更新。" : "牛客岗位仍在后台查找，你可以点击检查进度。"}
      </p> : null}
      {!ready || !intentReady ? <p className="role-list-loading" role="status">正在读取个人背景和求职方向…</p> : null}
      {intent?.status === "suggested" ? <p className="local-storage-note">确认上方系统整理的求职方向后，将开始牛客岗位查找。</p> : null}
      {intent?.status === "insufficient" ? <p className="local-storage-note">补充个人背景并确认求职方向后，系统才能开始查找。</p> : null}
      {nowcoder && nowcoder.last_success_run && (nowcoder.last_success_run.query !== target || nowcoder.last_success_run.city !== (city.trim() || null)) ? <p className="local-storage-note">当前岗位方向还没有成功查找记录。列表仅展示上次查找的结果。</p> : null}
      {nowcoderRecords.length ? <ul className="nowcoder-job-list">{nowcoderRecords.map((item) => (
        <li className="nowcoder-job-row" key={`${item.platform}:${item.platform_job_id}`}>
          <div className="nowcoder-job-main">
            <a className="role-discovery-title" href={item.source_url} target="_blank" rel="noreferrer">{item.title}</a>
            <span>{item.company || "公司信息未提供"} · {item.city || "城市未注明"}</span>
            <small>来源：牛客公开招聘 · 系统发现 · 更新于 {new Date(item.fetched_at).toLocaleDateString("zh-CN")}</small>
            <details><summary>查看岗位要求</summary><p>{item.requirements || "招聘页面未提供明确要求。"}</p>{item.duties ? <p>{item.duties}</p> : null}</details>
          </div>
          <div className="nowcoder-job-match"><strong>匹配方向：{nowcoder?.last_success_run?.query || target || "未记录"}</strong><span>薪酬：{item.salary || "招聘方未公开"}</span></div>
          <div className="role-discovery-row-actions">{actions(item)}</div>
        </li>
      ))}</ul> : nowcoder && !nowcoderLoading && !currentRunActive ? <EmptyState
        title={nowcoder.latest_run?.status === "failed" ? "暂时没有可显示的牛客岗位" : "当前方向还没有匹配岗位"}
        actions={<button className="btn btn-secondary" type="button" onClick={onAdd}>添加心仪岗位</button>}
      >系统会保留用户添加的岗位；也可以粘贴招聘链接，或手动填写岗位信息。</EmptyState> : null}
      {nowcoder?.last_success_at ? <p className="local-storage-note">岗位来自最近一次成功查找。职位状态和完整信息请以牛客招聘原页为准。</p> : null}
    </section>
    {cityUsable ? <section className="nowcoder-recommendations" aria-labelledby="zhipin-recommendations-title">
      <SectionHead title={<span id="zhipin-recommendations-title">BOSS直聘公开岗位</span>}
        note={target ? `按“${target}”${city ? ` · ${city}` : ""}通过本机浏览器读取公开岗位列表。` : "确认求职方向后，系统会通过本机浏览器查找公开岗位。"}
        action={<button className="btn btn-secondary btn-sm" type="button" disabled={!ready || !intentReady || intent?.status !== "confirmed" || !target || zhipinLoading || zhipinRunActive} onClick={() => setZhipinRefresh((value) => value + 1)}>
          {zhipinLoading ? "正在查找…" : zhipinRunActive ? "检查进度" : "重新查找"}
        </button>} />
      {zhipinLoading || zhipinRunActive ? <p className="role-list-loading" role="status">
        {zhipinLoading ? "BOSS直聘岗位正在后台查找，结果会在完成后自动更新。" : "BOSS直聘岗位仍在后台查找，你可以点击检查进度。"}
      </p> : null}
      {zhipinLatestRun?.status === "partial" ? <p className="role-discovery-freshness" role="status">本次查找部分完成：已读取 {zhipinLatestRun.scanned_count} 条，跳过 {zhipinLatestRun.skipped_count} 条异常数据；其余岗位仍可查看。</p> : null}
      {zhipinLatestRun?.status === "failed" ? <ErrorNotice title="BOSS直聘本次查找未完成" actions={<button className="btn btn-secondary" type="button" onClick={() => setZhipinRefresh((value) => value + 1)}>重新查找</button>}>{discoveryFailure(zhipinLatestRun.error_code)}{zhipin?.last_success_at ? ` 已保留 ${new Date(zhipin.last_success_at).toLocaleString("zh-CN")} 的成功结果。` : ""}</ErrorNotice> : null}
      {zhipin && zhipin.last_success_run && (zhipin.last_success_run.query !== target || zhipin.last_success_run.city !== (city.trim() || null)) ? <p className="local-storage-note">当前岗位方向还没有成功查找记录。列表仅展示上次查找的结果。</p> : null}
      {zhipinRecords.length ? <ul className="nowcoder-job-list">{zhipinRecords.map((item) => (
        <li className="nowcoder-job-row" key={`${item.platform}:${item.platform_job_id}`}>
          <div className="nowcoder-job-main">
            <a className="role-discovery-title" href={item.source_url} target="_blank" rel="noreferrer">{item.title}</a>
            <span>{item.company || "公司信息未提供"} · {item.city || "城市未注明"}</span>
            <small>来源：BOSS直聘公开岗位 · 系统发现 · 更新于 {new Date(item.fetched_at).toLocaleDateString("zh-CN")}</small>
            <details><summary>查看岗位要求</summary><p>{item.requirements || "招聘页面未提供明确要求。"}</p>{item.duties ? <p>{item.duties}</p> : null}</details>
          </div>
          <div className="nowcoder-job-match"><strong>匹配方向：{zhipin?.last_success_run?.query || target || "未记录"}</strong><span>薪酬：{item.salary || "招聘方未公开"}</span></div>
          <div className="role-discovery-row-actions"><button className="btn btn-secondary btn-sm" type="button" onClick={onAdd}>从原页保存岗位</button></div>
        </li>
      ))}</ul> : zhipin && !zhipinLoading && !zhipinRunActive ? <EmptyState
        title={zhipin.latest_run?.status === "failed" ? "暂时没有可显示的 BOSS直聘岗位" : "当前方向还没有匹配岗位"}
        actions={<button className="btn btn-secondary" type="button" onClick={onAdd}>添加心仪岗位</button>}
      >也可以粘贴 BOSS直聘岗位链接，或手动填写岗位信息。</EmptyState> : null}
      {zhipin?.last_success_at ? <p className="local-storage-note">岗位来自最近一次成功查找，通过本机浏览器读取公开列表。职位状态和完整信息请以 BOSS直聘原页为准。</p> : null}
    </section> : null}
    <SideDrawer open={Boolean(selected)} title={selected?.title ?? "岗位详情"} caption={selected ? `${selected.company} · ${selected.location}` : undefined} labelledBy="discovery-drawer-title" onClose={() => { if (!saveBusy.current) setSelected(null); }}
      footer={selected ? actions(selected) : undefined}>
      {selected ? <div className="role-discovery-detail">
        <a className="link-action" href={selected.source_url} target="_blank" rel="noreferrer">查看 Jobicy 招聘原页 ↗</a>
        <p>此岗位在获取时出现在来源列表中，当前是否仍招聘请查看原页。</p>
        {saveError ? <p className="field-error" role="alert">{saveError}</p> : null}
        <h3>岗位与个人背景对照</h3><p>依据个人背景第 {selected.comparison.profile_revision} 版的文字关联。“未提及”表示待确认，不能据此认定你不具备该能力。</p>
        <ol className="role-discovery-requirements">{selected.comparison.requirements.map((item) => <li key={item.line}><span className={item.status === "related_background" ? "role-discovery-saved" : "muted"}>{item.status === "related_background" ? "有相关背景" : "个人背景未提及"}</span><p>{item.text}</p>{item.profile_entries.length ? <small>关联：{item.profile_entries.map((entry) => entry.title).join("、")}</small> : null}</li>)}</ol>
        <details><summary>完整岗位原文</summary><p className="role-discovery-original">{selected.description}</p></details>
      </div> : null}
    </SideDrawer>
  </section>;
}
