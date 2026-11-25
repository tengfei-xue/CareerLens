"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Icon from "../../components/ui/icon";
import ResumeImportDrawer from "../../components/resume-import-drawer";
import { EMPTY_PROFILE, fetchProfile, fetchProfileChanges, ProfileApiError, saveProfile, type PersonalProfile, type ProfileChange, type ProfileEntry } from "../../lib/profile-api";

import { normalizeTaskId } from "../../lib/task-session";

type Section = "work" | "projects" | "learning";
type Editor = { section: Section; entry: ProfileEntry | null } | { section: "basics" };
type SaveIdentity = { revision: number; payload: string; requestId: string };
const sections: Array<{ id: Section; label: string }> = [
  { id: "work", label: "工作经历" },
  { id: "projects", label: "项目经历" },
  { id: "learning", label: "学习经历" },
];

function newEntry(): ProfileEntry {
  return { id: crypto.randomUUID(), title: "", organization: "", period: "", description: "" };
}

function formatDate(value?: string) {
  if (!value) return "尚未保存";
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export default function ProfilePage({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = use(searchParams);
  const preparationRole = typeof query.preparationRole === "string" ? normalizeTaskId(query.preparationRole) : null;
  const draftId = typeof query.preparationDraft === "string" ? normalizeTaskId(query.preparationDraft) : null;
  const comparisonRole = typeof query.comparisonRole === "string" ? normalizeTaskId(query.comparisonRole) : null;
  const preparationHref = preparationRole ? "/research/new?" + new URLSearchParams({
    roleId: preparationRole,
    ...(draftId ? { draftId } : {}),
  }) : null;
  const returnHref = preparationHref ?? (comparisonRole ? "/roles/" + comparisonRole : null);

  const [snapshot, setSnapshot] = useState<{ revision: number; content: PersonalProfile; updatedAt?: string } | null>(null);
  const [changes, setChanges] = useState<ProfileChange[]>([]);
  const [draft, setDraft] = useState<PersonalProfile | null>(null);
  const [section, setSection] = useState<Section>("work");
  const [editor, setEditor] = useState<Editor | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [importing, setImporting] = useState(false);
  const busy = useRef(false);
  const saveIdentity = useRef<SaveIdentity | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await fetchProfile();
      const content = result.content ?? EMPTY_PROFILE;
      setSnapshot({ revision: result.revision, content, updatedAt: result.created_at });
      setDraft(structuredClone(content));
      try {
        setChanges(await fetchProfileChanges());
      } catch {
        setChanges([]);
      }
    } catch {
      setError("暂时无法读取个人背景，请检查服务连接后重试。");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const entries = useMemo(() => draft?.[section] ?? [], [draft, section]);
  const dirty = snapshot && draft ? JSON.stringify(snapshot.content) !== JSON.stringify(draft) : false;

  function editEntry(entry: ProfileEntry | null) {
    setEditor({ section, entry: entry ? { ...entry } : newEntry() });
    setNotice(null);
  }

  function saveEntry(value: ProfileEntry) {
    if (!draft) return;
    const list = draft[section];
    const exists = list.some((item) => item.id === value.id);
    setDraft({ ...draft, [section]: exists ? list.map((item) => item.id === value.id ? value : item) : [value, ...list] });
    setEditor(null);
  }

  function removeEntry(entry: ProfileEntry) {
    if (!draft || !window.confirm(`删除「${entry.title || "这条经历"}」？`)) return;
    setDraft({ ...draft, [section]: draft[section].filter((item) => item.id !== entry.id) });
    setNotice("经历已从待保存内容中移除。");
  }

  async function persist(content = draft, bubbleError = false) {
    if (!content || !snapshot || busy.current) return;
    busy.current = true; setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const payload = JSON.stringify(content);
      if (saveIdentity.current?.revision !== snapshot.revision || saveIdentity.current.payload !== payload) {
        saveIdentity.current = { revision: snapshot.revision, payload, requestId: crypto.randomUUID() };
      }
      const result = await saveProfile(snapshot.revision, content, saveIdentity.current.requestId, bubbleError);
      saveIdentity.current = null;
      const savedContent = result.content ?? content;
      setSnapshot({ revision: result.revision, content: savedContent, updatedAt: result.created_at });
      setDraft(structuredClone(savedContent));
      setNotice("个人背景已保存。");
      try {
        setChanges(await fetchProfileChanges());
      } catch {
        // The profile save has already succeeded; history can refresh on the next load.
      }
    } catch (cause) {
      if (bubbleError) throw cause;
      if (cause instanceof ProfileApiError && cause.status === 409) {
        setError("个人背景已在其他位置更新。请重新载入最新版本后再编辑。");
      } else {
        setError("保存失败，当前修改仍保留在页面中。请重试。");
      }
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }

  function saveBasics(value: PersonalProfile["basics"]) {
    if (!draft) return;
    setDraft({ ...draft, basics: value });
    setEditor(null);
  }

  return (
    <div className="profile-page">
      <header className="profile-heading">
        <div>
          <p className="profile-kicker">{returnHref ? <Link href={returnHref} onNavigate={(event) => {
            if (dirty && !window.confirm("个人背景有未保存的修改。仍要返回吗？")) event.preventDefault();
          }}>{preparationHref ? "返回面试准备" : "返回岗位对照"}</Link> : "职业资料"}</p>
          <h1>个人背景</h1>
          <p className="profile-subtitle">维护你的经历，让面试准备更贴合你。</p>
        </div>
        <div className="profile-heading-actions">
          <span className="profile-updated"><Icon name="clock" size={15} /> 最近保存：{formatDate(snapshot?.updatedAt)}</span>
          <button className="btn btn-secondary" type="button" disabled={!draft || loading || saving || !!dirty} title={dirty ? "请先保存当前修改，再导入简历" : undefined} onClick={() => setImporting(true)}>
            <Icon name="download" size={16} /> 导入简历
          </button>
          <button className="btn btn-primary" type="button" onClick={() => editEntry(null)} disabled={!draft || loading}>
            <Icon name="plus" size={16} /> 添加经历
          </button>
        </div>
      </header>

      {error ? <div className="profile-notice is-error" role="alert">{error}<button type="button" onClick={() => { if (!dirty || window.confirm("重新载入会放弃当前未保存的修改，继续吗？")) void load(); }}>重新载入</button></div> : null}
      {notice ? <div className="profile-notice is-success" role="status">{notice}</div> : null}

      {dirty ? <p className="profile-import-hint">请先保存当前修改，再导入简历。</p> : null}
      <fieldset className="profile-editable" disabled={saving}>
      <section className="profile-section" aria-labelledby="profile-experiences">
        <div className="profile-section-head">
          <div><p className="profile-kicker">经历</p><h2 id="profile-experiences">我的经历</h2></div>
          <button className="btn btn-primary profile-add-mobile" type="button" onClick={() => editEntry(null)} disabled={!draft || loading}><Icon name="plus" size={16} /> 添加经历</button>
        </div>
        <div className="profile-tabs" role="tablist" aria-label="经历类型">
          {sections.map((item) => <button key={item.id} type="button" role="tab" aria-selected={section === item.id} onClick={() => { setSection(item.id); setEditor(null); }}>{item.label}<span>{draft?.[item.id].length ?? 0}</span></button>)}
        </div>
        {loading ? <div className="profile-loading" role="status">正在读取个人背景…</div> : null}
        {!loading && !error && entries.length === 0 ? <div className="profile-empty"><h3>还没有{sections.find((item) => item.id === section)?.label}</h3><p>添加一段相关经历，之后可以在准备过程中随时补充和修改。</p><button className="btn btn-secondary" type="button" onClick={() => editEntry(null)}><Icon name="plus" size={16} /> 添加经历</button></div> : null}
        {!loading && entries.length > 0 ? <div className="profile-entry-list">{entries.map((item) => <article className="profile-entry" key={item.id}>
          <div className="profile-entry-mark" aria-hidden="true"><Icon name={section === "work" ? "briefcase" : section === "projects" ? "overview" : "file"} size={20} /></div>
          <div className="profile-entry-title"><h3>{item.title || "未命名经历"}</h3><p>{[item.organization, item.period].filter(Boolean).join(" · ") || "尚未补充单位或时间"}</p></div>
          <p className="profile-entry-description">{item.description || "尚未填写经历描述"}</p>
          <div className="profile-entry-actions"><button className="btn btn-secondary" type="button" onClick={() => editEntry(item)}>编辑</button><button className="btn btn-quiet-danger" type="button" onClick={() => removeEntry(item)}>删除</button></div>
        </article>)}</div> : null}
        <button className="profile-add-row" type="button" onClick={() => editEntry(null)} disabled={!draft || loading}><Icon name="plus" size={16} /> 添加{sections.find((item) => item.id === section)?.label}</button>
      </section>

      <div className="profile-lower-grid">
        <section className="profile-section profile-basics">
          <div className="profile-section-head"><div><p className="profile-kicker">概况</p><h2>基本信息</h2></div><button className="btn btn-secondary" type="button" onClick={() => setEditor({ section: "basics" })} disabled={!draft}><Icon name="person" size={16} /> 编辑</button></div>
          <dl><div><dt>所在城市</dt><dd>{draft?.basics.city || "尚未填写"}</dd></div><div><dt>期望方向</dt><dd>{draft?.basics.target || "尚未填写"}</dd></div><div className="profile-summary-line"><dt>职业概况</dt><dd>{draft?.basics.summary || "补充一段职业概况，帮助系统更好理解你的经历。"}</dd></div></dl>
          <p className="profile-reuse-note"><Icon name="info" size={15} /> 个人背景会用于后续的面试准备。</p>
        </section>
        <section className="profile-section profile-recent">
          <div className="profile-section-head"><div><h2>最近更新</h2></div></div>
          {changes.length ? (
            <ol className="profile-change-list">
              {changes.slice(0, 5).map((change) => (
                <li key={change.revision}>
                  <span>{change.revision === 1 ? "创建个人背景" : `更新了${change.changed_sections.join("、") || "个人背景"}`}</span>
                  <time dateTime={change.created_at}>{formatDate(change.created_at)}</time>
                </li>
              ))}
            </ol>
          ) : <p className="profile-recent-empty">保存个人背景后，更新记录会显示在这里。</p>}
        </section>
      </div>

      </fieldset>
      <footer className="profile-savebar"><span>{dirty ? "有尚未保存的修改" : "所有修改均已保存"}</span><button className="btn btn-primary" type="button" onClick={() => void persist()} disabled={!dirty || saving || loading}>{saving ? "正在保存…" : "保存个人背景"}</button></footer>

      {editor ? <ProfileEditor editor={editor} onClose={() => setEditor(null)} onSaveEntry={saveEntry} onSaveBasics={saveBasics} basics={draft?.basics ?? EMPTY_PROFILE.basics} /> : null}
      {importing && snapshot ? <ResumeImportDrawer base={snapshot.content} onClose={() => setImporting(false)} onSave={async (value) => { await persist(value, true); }} onReload={async () => {
        const current = await fetchProfile();
        const content = current.content ?? EMPTY_PROFILE;
        setSnapshot({ revision: current.revision, content, updatedAt: current.created_at });
        setDraft(structuredClone(content));
      }} /> : null}
    </div>
  );
}

function ProfileEditor({ editor, basics, onClose, onSaveEntry, onSaveBasics }: {
  editor: Editor; basics: PersonalProfile["basics"]; onClose: () => void;
  onSaveEntry: (entry: ProfileEntry) => void; onSaveBasics: (basics: PersonalProfile["basics"]) => void;
}) {
  const [entry, setEntry] = useState<ProfileEntry | null>(editor.section === "basics" ? null : { ...editor.entry! });
  const [basicDraft, setBasicDraft] = useState(basics);
  const isBasics = editor.section === "basics";
  return <div className="profile-modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="profile-modal" role="dialog" aria-modal="true" aria-labelledby="profile-modal-title">
      <header><div><p className="profile-kicker">个人背景</p><h2 id="profile-modal-title">{isBasics ? "编辑基本信息" : entry?.title ? "编辑经历" : "添加经历"}</h2></div><button className="btn btn-icon" type="button" aria-label="关闭" onClick={onClose}><Icon name="close" /></button></header>
      {isBasics ? <div className="profile-modal-fields"><label>所在城市<input autoFocus maxLength={80} value={basicDraft.city} onChange={(event) => setBasicDraft({ ...basicDraft, city: event.target.value })} /></label><label>期望方向<input maxLength={160} value={basicDraft.target} onChange={(event) => setBasicDraft({ ...basicDraft, target: event.target.value })} /></label><label>职业概况<textarea rows={4} maxLength={1200} value={basicDraft.summary} onChange={(event) => setBasicDraft({ ...basicDraft, summary: event.target.value })} /></label></div> : <div className="profile-modal-fields"><label>名称<input autoFocus maxLength={160} required value={entry?.title ?? ""} onChange={(event) => setEntry({ ...entry!, title: event.target.value })} /></label><label>单位 / 组织<input maxLength={160} value={entry?.organization ?? ""} onChange={(event) => setEntry({ ...entry!, organization: event.target.value })} /></label><label>时间<input maxLength={80} placeholder="例如：2022.06 – 2024.03" value={entry?.period ?? ""} onChange={(event) => setEntry({ ...entry!, period: event.target.value })} /></label><label>经历描述<textarea rows={5} maxLength={2400} value={entry?.description ?? ""} onChange={(event) => setEntry({ ...entry!, description: event.target.value })} /></label></div>}
      <footer><button className="btn btn-secondary" type="button" onClick={onClose}>取消</button><button className="btn btn-primary" type="button" disabled={!isBasics && !entry?.title.trim()} onClick={() => isBasics ? onSaveBasics(basicDraft) : entry?.title.trim() ? onSaveEntry(entry) : undefined}>{isBasics ? "完成" : "保存经历"}</button></footer>
    </section>
  </div>;
}
