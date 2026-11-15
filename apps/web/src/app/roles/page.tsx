"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import PageHeader, { SectionHead } from "../../components/ui/page-header";
import SideDrawer from "../../components/ui/overlays";
import { TextAreaField, TextField } from "../../components/ui/form";
import { Callout, EmptyState } from "../../components/ui/states";
import { deleteRole, readRoles, saveRole, type RoleSnapshot } from "../../lib/roles";
import { fetchProfile, type PersonalProfile } from "../../lib/profile-api";

type Draft = { id: string | null; title: string; company: string; text: string; url: string };
type Tab = "recommended" | "saved";
const EMPTY: Draft = { id: null, title: "", company: "", text: "", url: "" };

export default function RolesPage() {
  const [roles, setRoles] = useState<RoleSnapshot[] | null>(null);
  const [profile, setProfile] = useState<PersonalProfile | null>(null);
  const [profileReady, setProfileReady] = useState(false);
  const [profileUnavailable, setProfileUnavailable] = useState(false);
  const [tab, setTab] = useState<Tab>("recommended");
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [manual, setManual] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setRoles(readRoles());
    void fetchProfile().then((snapshot) => setProfile(snapshot.content)).catch(() => { setProfile(null); setProfileUnavailable(true); }).finally(() => setProfileReady(true));
  }, []);

  const visible = useMemo(() => {
    const list = roles ?? [];
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return list;
    return list.filter((role) => role.title.toLocaleLowerCase().includes(needle) || (role.company ?? "").toLocaleLowerCase().includes(needle));
  }, [roles, query]);

  function save() {
    if (!draft) return;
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
    const next = saveRole({ id: draft.id ?? undefined, title: draft.title, company: draft.company || null, text: draft.text, sourceUrl: draft.url || null });
    setRoles(next);
    setDraft(null);
    setError(null);
    setTab("saved");
  }

  function openDraft() {
    setDraft({ ...EMPTY });
    setManual(false);
    setError(null);
  }

  const target = profile?.basics.target.trim();
  const background = profile?.basics.summary.trim() || profile?.work[0]?.description.trim();

  return (
    <div className="roles-workspace">
      <PageHeader title="目标岗位" subtitle="围绕你的求职方向查看岗位，逐个了解需要准备的能力。" actions={<button className="btn btn-primary" type="button" onClick={openDraft}>添加岗位</button>} />

      <section className="career-intent" aria-label="求职方向">
        <div className="career-intent-main">
          <span className="career-intent-label">求职方向</span>
          <strong>{profileReady ? (profileUnavailable ? "个人背景暂不可用" : target || "尚未设置") : "正在读取个人背景…"}</strong>
          <span className="career-intent-separator" aria-hidden="true">/</span>
          <span>{profileReady ? (profile?.basics.city || "城市未设置") : ""}</span>
        </div>
        <Link className="link-action" href="/profile">调整个人背景</Link>
      </section>
      {profileReady && background ? <p className="role-background-summary"><span>个人背景</span>{background}</p> : null}
      {profileReady && !profile && !profileUnavailable ? <Callout tone="warning" title="先完善个人背景">系统需要了解你的经历和求职方向，才能推荐相关岗位并整理每个岗位的准备重点。<Link href="/profile">完善个人背景</Link></Callout> : null}
      {profileReady && profileUnavailable ? <Callout tone="warning" title="暂时无法读取个人背景">岗位仍可手动添加。个人背景服务恢复后，系统才能结合你的经历整理岗位建议。<Link href="/profile">打开个人背景</Link></Callout> : null}

      <div className="role-tabs" aria-label="岗位列表">
        <button type="button" aria-pressed={tab === "recommended"} onClick={() => setTab("recommended")}>岗位推荐</button>
        <button type="button" aria-pressed={tab === "saved"} onClick={() => setTab("saved")}>我的岗位{roles?.length ? <span>{roles.length}</span> : null}</button>
      </div>

      {tab === "recommended" ? (
        <section className="recommendation-section" aria-labelledby="recommendation-title">
          <SectionHead title={<span id="recommendation-title">为你寻找合适的岗位</span>} note="岗位方向确认后，推荐将结合个人背景与真实招聘信息。" />
          <div className="recommendation-unavailable">
            <div className="recommendation-mark" aria-hidden="true">CR</div>
            <div>
              <h2>{profileReady && target ? `正在准备 ${target} 方向的岗位推荐` : "岗位推荐暂未连接"}</h2>
              <p>{profileReady && target ? "招聘平台采集服务尚未接入。你可以先添加招聘页面链接或手动录入岗位，保存后查看岗位准备入口。" : "完善个人背景并连接招聘平台后，这里会显示真实岗位、招聘来源和推荐理由。"}</p>
              <span className="integration-state"><i aria-hidden="true" />招聘平台连接待配置</span>
            </div>
            <button className="btn btn-secondary" type="button" onClick={openDraft}>添加一个岗位</button>
          </div>
          <div className="recommendation-columns" aria-hidden="true">
            <span>岗位</span><span>公司与地点</span><span>招聘来源</span><span>岗位准备</span>
          </div>
          <EmptyState title="暂无可展示的推荐岗位">连接真实招聘来源后，岗位及其来源状态会显示在这里。也可以添加你已找到的岗位。</EmptyState>
        </section>
      ) : (
        <section className="saved-roles-section" aria-labelledby="saved-roles-title">
          <SectionHead title={<span id="saved-roles-title">我的岗位</span>} note="你通过链接或手动方式添加的岗位。" action={<label className="role-search"><span aria-hidden="true">⌕</span><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索岗位或公司" aria-label="搜索岗位或公司" /></label>} />
          {!roles ? <div className="role-list-loading" role="status">正在读取本机保存的岗位…</div> : null}
          {roles?.length === 0 ? <EmptyState title="还没有添加岗位" actions={<button className="btn btn-primary" type="button" onClick={openDraft}>添加岗位</button>}>粘贴招聘链接，或手动填写岗位信息。</EmptyState> : null}
          {roles?.length && !visible.length ? <EmptyState title="没有匹配的岗位">试试其他岗位名称或公司名。</EmptyState> : null}
          {visible.length ? <div className="saved-role-list">{visible.map((role) => (
            <article className="saved-role-row" key={role.id}>
              <div className="saved-role-title"><strong>{role.title}</strong><span>{role.company || "公司未填写"}</span></div>
              <div className="saved-role-source"><span>用户添加</span><small>{role.sourceUrl ? <a href={role.sourceUrl} target="_blank" rel="noreferrer">查看招聘原页</a> : "手动填写的岗位"}</small></div>
              <div className="saved-role-updated">更新于 {new Date(role.updatedAt).toLocaleDateString("zh-CN")}</div>
              <div className="saved-role-actions">
                <span className="role-gap-unavailable" title="单岗位能力差距服务尚未接入">能力差距待接入</span>
                <button className="link-action" type="button" onClick={() => { setDraft({ id: role.id, title: role.title, company: role.company ?? "", text: role.text, url: role.sourceUrl ?? "" }); setManual(true); setError(null); }}>编辑</button>
                <button className="link-action is-danger" type="button" onClick={() => { setRoles(deleteRole(role.id)); }}>移除</button>
              </div>
            </article>
          ))}</div> : null}
          <button className="btn btn-secondary role-add-inline" type="button" onClick={openDraft}>添加岗位</button>
          <p className="local-storage-note">这些岗位目前仅保存在此浏览器中。账号同步与招聘链接解析服务尚未接入。</p>
        </section>
      )}

      <SideDrawer open={Boolean(draft)} title={draft?.id ? "编辑岗位" : "添加岗位"} caption="粘贴链接后可继续手动填写岗位信息" onClose={() => setDraft(null)} labelledBy="role-drawer-title" footer={<><button className="btn btn-secondary" type="button" onClick={() => setDraft(null)}>取消</button><button className="btn btn-primary" type="button" onClick={save}>保存岗位</button></>}>
        {draft ? <div className="role-drawer-form">
          <div className="role-entry-tabs" aria-label="添加方式">
            <button type="button" aria-pressed={!manual} onClick={() => setManual(false)}>粘贴招聘链接</button>
            <button type="button" aria-pressed={manual} onClick={() => setManual(true)}>手动填写</button>
          </div>
          {!manual ? <div className="role-url-field"><TextField id="role-url" label="招聘页面链接" type="url" placeholder="https://…" value={draft.url} onChange={(event) => setDraft({ ...draft, url: event.target.value })} /><p>链接解析服务尚未接入。请切换到「手动填写」，将页面中的岗位要求粘贴到下方。</p></div> : null}
          <TextField id="role-title" label="岗位名称" maxLength={120} value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
          <TextField id="role-company" label="公司（选填）" maxLength={120} value={draft.company} onChange={(event) => setDraft({ ...draft, company: event.target.value })} />
          <TextAreaField id="role-text" label="岗位要求" hint={`${draft.text.length} / 12000`} maxLength={12000} rows={10} value={draft.text} onChange={(event) => setDraft({ ...draft, text: event.target.value })} />
          {error ? <p className="field-error" role="alert">{error}</p> : null}
        </div> : null}
      </SideDrawer>
    </div>
  );
}
