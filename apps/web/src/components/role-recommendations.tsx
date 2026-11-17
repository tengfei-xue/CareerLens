"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { SectionHead } from "./ui/page-header";
import SideDrawer from "./ui/overlays";
import { EmptyState, ErrorNotice } from "./ui/states";
import { discoverRoles, fetchRoles, RoleApiError, saveDiscoveredRole, type DiscoveredRole, type RoleDiscovery, type RoleRecord } from "../lib/roles-api";

function failure(cause: unknown): string {
  const messages: Record<string, string> = {
    ROLE_DISCOVERY_TARGET_REQUIRED: "请先在个人背景中设置求职方向。",
    ROLE_DISCOVERY_TARGET_UNSUPPORTED: "当前来源主要覆盖技术岗位，暂时没有适合此求职方向的推荐。",
    ROLE_DISCOVERY_RATE_LIMITED: "来源请求较频繁，请稍后再试。",
    ROLE_DISCOVERY_CANDIDATE_NOT_FOUND: "此岗位已不在最新来源中，请刷新推荐或查看招聘原页。",
    ROLE_DISCOVERY_CANDIDATE_CHANGED: "招聘原文已更新，请关闭详情并更新推荐，核对新内容后再加入。",
  };
  return cause instanceof RoleApiError && cause.code && messages[cause.code]
    ? messages[cause.code]! : "暂时无法读取招聘来源，请稍后重试。";
}

export default function RoleRecommendations({ ready, target, onAdd, onSaved }: {
  ready: boolean; target: string; onAdd: () => void; onSaved: () => void;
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
  const saveBusy = useRef(false);
  const identities = useRef(new Map<string, string>());

  useEffect(() => {
    let active = true;
    void Promise.all([fetchRoles(), fetchRoles(true)]).then(([current, archived]) => {
      if (active) { setKnownRoles([...current, ...archived]); setKnownError(false); }
    }).catch(() => { if (active) setKnownError(true); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    if (!ready || !target) return;
    let active = true;
    setLoading(true); setError(null);
    void discoverRoles().then((data) => {
      if (active) { setResult(data); setLocation(""); }
    }).catch((cause) => { if (active) setError(failure(cause)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [ready, target, refresh]);

  async function save(item: DiscoveredRole) {
    if (saveBusy.current) return;
    saveBusy.current = true; setSaving(item.provider_id); setSaveError(null);
    const requestId = identities.current.get(item.provider_id) ?? crypto.randomUUID();
    identities.current.set(item.provider_id, requestId);
    try {
      const role = await saveDiscoveredRole(item.provider_id, requestId, item.candidate_sha256);
      setSaved((previous) => ({ ...previous, [item.provider_id]: role }));
      onSaved();
    } catch (cause) {
      setSaveError(cause instanceof RoleApiError && ["ROLE_DISCOVERY_CANDIDATE_NOT_FOUND", "ROLE_DISCOVERY_CANDIDATE_CHANGED"].includes(cause.code ?? "")
        ? failure(cause) : "保存结果尚未确认，请重试。重复保存不会覆盖已有岗位。");
    } finally { saveBusy.current = false; setSaving(null); }
  }

  function actions(item: DiscoveredRole) {
    const record = saved[item.provider_id] ?? knownRoles.find((role) => role.source_url === item.source_url);
    if (record?.archived) return <p className="role-discovery-saved" role="status">此岗位已归档，可在“我的岗位 → 已归档”恢复。</p>;
    return record ? <div className="role-discovery-actions">
      <span className="role-discovery-saved" role="status">已加入我的岗位</span>
      <Link className="link-action" href={"/roles/" + record.id}>查看能力差距</Link>
      <Link className="btn btn-primary btn-sm" href={"/research/new?roleId=" + record.id}>设置面试准备</Link>
    </div> : <button className="btn btn-secondary btn-sm" type="button" disabled={saving !== null} onClick={() => void save(item)}>{saving === item.provider_id ? "正在保存…" : "加入我的岗位"}</button>;
  }

  const needle = query.trim().toLocaleLowerCase();
  const visible = result?.items.filter((item) => (!location || item.location === location) &&
    (!needle || `${item.title} ${item.company}`.toLocaleLowerCase().includes(needle))) ?? [];
  const locations = [...new Set(result?.items.map((item) => item.location) ?? [])].sort();

  return <section className="recommendation-section" aria-labelledby="recommendation-title">
    <SectionHead title={<span id="recommendation-title">为你推荐的岗位</span>}
      note="先按求职方向筛选，再对照你的个人背景整理准备重点。"
      action={<button className="btn btn-secondary btn-sm" type="button" disabled={!ready || !target || loading} onClick={() => setRefresh((value) => value + 1)}>{loading ? "正在更新…" : "更新推荐"}</button>} />
    <div className="role-discovery-scope">
      <div><strong>Jobicy · 国际远程技术岗位</strong><span>保留岗位原始地区限制，尚未按你的城市或工作许可筛选。</span></div>
      <p>BOSS直聘、牛客自动推荐尚未连接。<button className="link-action" type="button" onClick={onAdd}>添加招聘链接或手动填写</button></p>
    </div>
    {result ? <p className="role-discovery-freshness">来源获取于 {new Date(result.checked_at).toLocaleString("zh-CN")} · 来源每小时缓存 · 当前仅覆盖该来源的部分公开岗位</p> : null}
    {loading ? <p className="role-list-loading" role="status">正在获取公开岗位并对照个人背景…</p> : null}
    {error ? <ErrorNotice title={result ? "本次更新未完成，以下保留上次结果" : "推荐岗位暂不可用"}>{error}</ErrorNotice> : null}
    {saveError ? <p className="field-error" role="alert">{saveError}</p> : null}
    {knownError ? <p role="status">暂时无法核对已收藏岗位，可更新推荐后重试。重复加入不会覆盖已有岗位。</p> : null}
    {!ready ? <p role="status">等待个人背景读取完成…</p> : !target ? <EmptyState title="先设置求职方向" actions={<Link className="btn btn-primary" href="/profile">完善个人背景</Link>}>保存求职方向和个人经历后，系统会自动获取相关岗位。</EmptyState> : null}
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
      </li>)}</ul> : <EmptyState title={result.items.length ? "没有匹配筛选的岗位" : "此来源暂无符合方向的岗位"} actions={result.items.length ? <button className="btn btn-secondary" type="button" onClick={() => { setQuery(""); setLocation(""); }}>清除筛选</button> : <button className="btn btn-secondary" type="button" onClick={onAdd}>添加心仪岗位</button>}>你仍可添加其他招聘平台上找到的岗位。</EmptyState>}
      <p className="local-storage-note">背景对照依据已保存文字中的关键词，不代表能力评估。“未提及”表示待确认；招聘状态请以原页为准。</p>
    </> : null}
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
