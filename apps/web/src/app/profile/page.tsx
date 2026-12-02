"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import PageHeader from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import ResumeImportDrawer from "../../components/resume-import-drawer";
import { Button, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, Input, Textarea } from "../../components/ui/shadcn";
import { EMPTY_PROFILE, fetchProfile, fetchProfileChanges, ProfileApiError, saveProfile, type PersonalProfile, type ProfileChange, type ProfileEntry } from "../../lib/profile-api";

import { normalizeTaskId } from "../../lib/task-session";

type Section = "work" | "projects" | "learning";
type Editor = { section: Section; entry: ProfileEntry | null } | { section: "basics" };
type SaveIdentity = { revision: number; payload: string; requestId: string };
const sections: Array<{ id: Section; label: string }> = [
  { id: "work", label: "工作经历" },
  { id: "projects", label: "项目经历" },
  { id: "learning", label: "教育经历" },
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
  const sectionLabel = sections.find((item) => item.id === section)?.label ?? "经历";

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
    <div className="mx-auto max-w-(--measure-form) pb-16 max-md:pb-0">
      <PageHeader
        eyebrow={returnHref ? <Link href={returnHref} onNavigate={(event) => {
          if (dirty && !window.confirm("个人背景有未保存的修改。仍要返回吗？")) event.preventDefault();
        }}>{preparationHref ? "返回面试准备" : "返回岗位对照"}</Link> : null}
        title="个人背景"
        subtitle="维护你的经历，让面试准备更贴合你。"
        actions={<>
          <span className="text-13 whitespace-nowrap text-ink-muted max-md:whitespace-normal" role="status">{dirty ? "有尚未保存的修改" : "所有修改均已保存"}</span>
          <Button type="button" onClick={() => void persist()} disabled={!dirty || saving || loading}>{saving ? "正在保存…" : "保存个人背景"}</Button>
          <span className="inline-flex items-center gap-1 text-12 whitespace-nowrap text-ink-secondary max-md:whitespace-normal"><Icon name="clock" size={15} /> 最近保存：{formatDate(snapshot?.updatedAt)}</span>
          <Button variant="secondary" type="button" disabled={!draft || loading || saving || !!dirty} title={dirty ? "请先保存当前修改，再导入简历" : undefined} onClick={() => setImporting(true)}>
            <Icon name="download" size={16} /> 导入简历
          </Button>
        </>}
      />

      {error ? <ErrorNotice actions={<Button variant="quiet" size="sm" type="button" onClick={() => { if (!dirty || window.confirm("重新载入会放弃当前未保存的修改，继续吗？")) void load(); }}>重新载入</Button>}>{error}</ErrorNotice> : null}
      {notice ? <p className="m-0 my-4 rounded-control border-l-3 border-l-line-strong bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary" role="status">{notice}</p> : null}

      <fieldset className="m-0 min-w-0 border-0 p-0" disabled={saving}>
      <section className="min-w-0 rounded-control border border-line bg-paper [overflow-wrap:anywhere]" aria-labelledby="profile-basics">
        <div className="flex flex-wrap items-center justify-between gap-4 px-6 pt-5 pb-3 max-md:px-4 max-md:pt-4"><h2 className="m-0 text-20 leading-(--line-heading) text-ink max-md:text-16" id="profile-basics">基本信息</h2><Button variant="secondary" size="sm" type="button" onClick={() => setEditor({ section: "basics" })} disabled={!draft}><Icon name="person" size={16} /> 编辑基本信息</Button></div>
        <dl className="m-0 mt-1 mb-5 grid gap-4 px-6 max-md:px-4">
          <div className="grid grid-cols-[104px_minmax(0,1fr)] gap-3 max-md:grid-cols-[76px_minmax(0,1fr)] max-md:gap-2"><dt className="text-13 text-ink-muted">所在城市</dt><dd className="m-0 text-14 leading-[1.55] text-ink [overflow-wrap:anywhere]">{draft?.basics.city || "尚未填写"}</dd></div>
          <div className="grid grid-cols-[104px_minmax(0,1fr)] gap-3 max-md:grid-cols-[76px_minmax(0,1fr)] max-md:gap-2"><dt className="text-13 text-ink-muted">求职方向</dt><dd className="m-0 text-14 leading-[1.55] text-ink [overflow-wrap:anywhere]">{draft?.basics.target || "尚未填写"}</dd></div>
          <div className="grid grid-cols-[104px_minmax(0,1fr)] gap-3 max-md:grid-cols-1 max-md:gap-1"><dt className="text-13 text-ink-muted">职业概况</dt><dd className="m-0 text-14 leading-[1.55] text-ink [overflow-wrap:anywhere]">{draft?.basics.summary || "尚未填写"}</dd></div>
        </dl>
      </section>
      <section className="mt-4 min-w-0 rounded-control border border-line bg-paper [overflow-wrap:anywhere]" aria-labelledby="profile-experiences">
        <div className="flex flex-wrap items-center justify-between gap-4 px-6 pt-5 pb-3 max-md:px-4 max-md:pt-4">
          <h2 className="m-0 text-20 leading-(--line-heading) text-ink max-md:text-16" id="profile-experiences">我的经历</h2>
          <Button variant="secondary" size="sm" type="button" onClick={() => editEntry(null)} disabled={!draft || loading}><Icon name="plus" size={16} /> 添加{sectionLabel}</Button>
        </div>
        <div className="flex gap-5 overflow-x-auto border-b border-line-quiet px-6 max-md:gap-3 max-md:px-4" role="tablist" aria-label="经历类型">
          {sections.map((item) => <button key={item.id} type="button" role="tab" aria-selected={section === item.id} className="inline-flex min-h-(--control-h) flex-none cursor-pointer items-center gap-2 border-0 border-b-2 border-b-transparent bg-transparent px-1 text-14 text-ink-secondary aria-selected:border-b-action aria-selected:font-(--weight-section) aria-selected:text-action-text max-md:min-h-(--touch-min) max-md:text-13" onClick={() => { setSection(item.id); setEditor(null); }}>{item.label}<span className="text-12 text-ink-muted">{draft?.[item.id].length ?? 0}</span></button>)}
        </div>
        {loading ? <LoadingRegion label="正在读取个人背景…" /> : null}
        {!loading && !error && entries.length === 0 ? <div className="px-6 py-8 text-left max-md:px-4"><h3 className="m-0 mb-2 text-16">还没有{sectionLabel}</h3><p className="m-0 text-13 leading-normal text-ink-secondary">可以导入简历后确认分段，也可以直接添加一段经历。</p></div> : null}
        {!loading && entries.length > 0 ? <div className="min-w-0 px-6 pt-1 max-md:px-4">{entries.map((item) => <article className="grid grid-cols-[42px_minmax(0,3fr)_minmax(0,2fr)_auto] items-center gap-4 border-b border-line-quiet py-4 last:border-b-0 max-lg:grid-cols-[40px_minmax(0,3fr)_minmax(0,2fr)] max-md:grid-cols-[36px_minmax(0,1fr)_auto] max-md:gap-2 max-md:py-3" key={item.id}>
          <div className="grid size-10 place-items-center rounded-control bg-action-tint text-action-text max-md:size-8.5" aria-hidden="true"><Icon name={section === "work" ? "briefcase" : section === "projects" ? "overview" : "file"} size={20} /></div>
          <div className="min-w-0"><h3 className="m-0 text-16 leading-[1.4] text-ink [overflow-wrap:anywhere] max-md:text-14">{item.title || "未命名经历"}</h3><p className="mt-1 mb-0 text-13 text-ink-muted [overflow-wrap:anywhere] max-md:text-12">{[item.organization, item.period].filter(Boolean).join(" · ") || "尚未补充单位或时间"}</p></div>
          <p className="m-0 text-14 leading-[1.55] text-ink-secondary [overflow-wrap:anywhere] max-md:col-[2/-1] max-md:text-13">{item.description || "尚未填写经历描述"}</p>
          <div className="flex items-center gap-2 max-lg:col-[2/-1] max-lg:justify-end max-lg:pb-3 max-md:justify-start"><Button variant="secondary" size="sm" type="button" onClick={() => editEntry(item)}>编辑</Button><Button variant="quiet" size="sm" type="button" className="text-danger hover:bg-danger-tint hover:text-danger" onClick={() => removeEntry(item)}>删除</Button></div>
        </article>)}</div> : null}
      </section>

      {changes.length ? <details className="mt-4 min-w-0 rounded-control border border-line bg-paper [overflow-wrap:anywhere]">
          <summary className="flex cursor-pointer list-item px-6 pt-5 pb-3 font-(--weight-section) text-ink max-md:px-4 max-md:pt-4">最近更新</summary>
            <ol className="m-0 grid list-none px-6 pb-2 max-md:px-4">
              {changes.slice(0, 5).map((change) => (
                <li key={change.revision} className="flex items-baseline justify-between gap-4 border-b border-line-quiet py-3 last:border-b-0 max-md:flex-col max-md:items-start max-md:gap-1">
                  <span className="text-14 text-ink [overflow-wrap:anywhere]">{change.revision === 1 ? "创建个人背景" : `更新了${change.changed_sections.map((name) => name === "学习经历" ? "教育经历" : name).join("、") || "个人背景"}`}</span>
                  <time className="flex-none text-12 text-ink-secondary" dateTime={change.created_at}>{formatDate(change.created_at)}</time>
                </li>
              ))}
            </ol>
        </details> : null}

      </fieldset>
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
  const FIELD = "grid min-w-0 gap-1 text-13 text-ink-secondary";
  return <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
    <DialogContent className="max-w-[560px] max-h-[min(760px,calc(100vh-40px))] overflow-auto gap-0 p-0 max-md:top-auto max-md:bottom-0 max-md:max-h-[88vh] max-md:translate-y-0 max-md:rounded-b-none">
      <DialogHeader className="flex-row items-center justify-between gap-4 border-b border-line-quiet px-5 py-4">
        <div>
          <p className="m-0 mb-1 text-12 text-ink-secondary [overflow-wrap:anywhere]">个人背景</p>
          <DialogTitle>{isBasics ? "编辑基本信息" : entry?.title ? "编辑经历" : "添加经历"}</DialogTitle>
        </div>
      </DialogHeader>
      {isBasics ? <div className="grid gap-4 p-5">
        <label className={FIELD}>所在城市<Input autoFocus maxLength={80} value={basicDraft.city} onChange={(event) => setBasicDraft({ ...basicDraft, city: event.target.value })} /></label>
        <label className={FIELD}>期望方向<Input maxLength={160} value={basicDraft.target} onChange={(event) => setBasicDraft({ ...basicDraft, target: event.target.value })} /></label>
        <label className={FIELD}>职业概况<Textarea className="min-h-[100px]" rows={4} maxLength={1200} value={basicDraft.summary} onChange={(event) => setBasicDraft({ ...basicDraft, summary: event.target.value })} /></label>
      </div> : <div className="grid gap-4 p-5">
        <label className={FIELD}>名称<Input autoFocus maxLength={160} required value={entry?.title ?? ""} onChange={(event) => setEntry({ ...entry!, title: event.target.value })} /></label>
        <label className={FIELD}>单位 / 组织<Input maxLength={160} value={entry?.organization ?? ""} onChange={(event) => setEntry({ ...entry!, organization: event.target.value })} /></label>
        <label className={FIELD}>时间<Input maxLength={80} placeholder="例如：2022.06 – 2024.03" value={entry?.period ?? ""} onChange={(event) => setEntry({ ...entry!, period: event.target.value })} /></label>
        <label className={FIELD}>经历描述<Textarea className="min-h-[120px]" rows={5} maxLength={2400} value={entry?.description ?? ""} onChange={(event) => setEntry({ ...entry!, description: event.target.value })} /></label>
      </div>}
      <DialogFooter className="border-t border-line-quiet px-5 py-3">
        <Button variant="secondary" type="button" onClick={onClose}>取消</Button>
        <Button type="button" disabled={!isBasics && !entry?.title.trim()} onClick={() => isBasics ? onSaveBasics(basicDraft) : entry?.title.trim() ? onSaveEntry(entry) : undefined}>{isBasics ? "完成" : "保存经历"}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
