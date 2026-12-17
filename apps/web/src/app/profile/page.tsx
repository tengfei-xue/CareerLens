"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useCallback, useEffect, useRef, useState } from "react";
import PageHeader, { Surface, SurfaceHead } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import WorkspaceEmpty from "../../components/ui/workspace-empty";
import { useConfirm } from "../../components/ui/use-confirm";
import ResumeImportDrawer from "../../components/resume-import-drawer";
import { Button, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, Input, Textarea } from "../../components/ui/shadcn";
import { EMPTY_PROFILE, fetchProfile, fetchProfileChanges, ProfileApiError, profileDraftSaveHint, saveProfile, type PersonalProfile, type ProfileChange, type ProfileEntry } from "../../lib/profile-api";
import { stripRedundantDescription } from "../../lib/resume-import";

import { normalizeTaskId } from "../../lib/task-session";
import { safeReturnPath } from "../../lib/return-path";

type Section = "work" | "projects" | "learning";
/* existing 标明这个弹窗是编辑已有经历还是新增：新增时没有「原值」可比，
   不该因为表单刚打开还是空的就被当成「没改动」。 */
type Editor = { section: Section; entry: ProfileEntry | null; existing: boolean } | { section: "basics" };
type SaveIdentity = { revision: number; payload: string; requestId: string };
const sections: Array<{ id: Section; label: string }> = [
  { id: "work", label: "工作经历" },
  { id: "projects", label: "项目经历" },
  { id: "learning", label: "教育经历" },
];

// 三种经历的同一段内容，用户叫法不同；用统一字段名会让“名称/单位”读起来不知所云。
const ENTRY_FIELDS: Record<Section, { title: string; organization: string }> = {
  work: { title: "职位", organization: "公司" },
  projects: { title: "项目名称", organization: "所属组织" },
  learning: { title: "专业与学位", organization: "学校" },
};

function newEntry(): ProfileEntry {
  return { id: crypto.randomUUID(), title: "", organization: "", period: "", description: "" };
}

function hasProfileContent(profile: PersonalProfile): boolean {
  const { city, target, summary } = profile.basics;
  return Boolean(city.trim() || target.trim() || summary.trim()
    || profile.work.length || profile.projects.length || profile.learning.length);
}

function formatDate(value?: string) {
  if (!value) return "尚未保存";
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}


function EntryDescription({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
  const long = lines.length > 4 || text.length > 260;
  const shown = expanded || !long ? lines : lines.slice(0, 3);
  return (
    <div className="m-0 mt-1.5 max-w-[78ch] text-13 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]">
      {shown.map((line, index) => <p key={index} className={`m-0 ${index > 0 ? "mt-1.5" : ""}`}>{line}</p>)}
      {long ? (
        <button type="button" onClick={() => setExpanded(!expanded)} className="mt-1.5 inline-flex min-h-7 cursor-pointer items-center border-0 bg-none p-0 text-12 font-(--weight-control) text-action-text hover:underline">
          {expanded ? "收起" : "展开全文"}
        </button>
      ) : null}
    </div>
  );
}

export default function ProfilePage({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = use(searchParams);
  const preparationRole = typeof query.preparationRole === "string" ? normalizeTaskId(query.preparationRole) : null;
  const draftId = typeof query.preparationDraft === "string" ? normalizeTaskId(query.preparationDraft) : null;
  const comparisonRole = typeof query.comparisonRole === "string" ? normalizeTaskId(query.comparisonRole) : null;
  /* 从岗位对比页过来时带的是 returnTo：回到对比页并且保留原来选中的那几个岗位，
     否则用户补完背景回来，对比的是另一组岗位。 */
  const returnTo = safeReturnPath(query.returnTo);
  const preparationHref = preparationRole ? "/research/new?" + new URLSearchParams({
    roleId: preparationRole,
    ...(draftId ? { draftId } : {}),
  }) : null;
  const returnHref = preparationHref ?? returnTo ?? (comparisonRole ? "/roles/" + comparisonRole : null);
  const returnLabel = preparationHref ? "返回开始准备" : returnTo ? "返回岗位对比" : "返回岗位对照";
  const router = useRouter();

  const [snapshot, setSnapshot] = useState<{ revision: number; content: PersonalProfile; updatedAt?: string } | null>(null);
  const [changes, setChanges] = useState<ProfileChange[]>([]);
  const [draft, setDraft] = useState<PersonalProfile | null>(null);
  const [section, setSection] = useState<Section>("work");
  const [editor, setEditor] = useState<Editor | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [importing, setImporting] = useState(false);
  // “已保存”只在本次确实保存过之后才成立；页面刚打开时只说明内容已载入。
  const [savedNow, setSavedNow] = useState(false);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const busy = useRef(false);
  const saveIdentity = useRef<SaveIdentity | null>(null);
  // 保存是串行的：连点两次修改时，后一次不能因为前一次还在飞就丢掉。
  const snapshotRef = useRef(snapshot);
  const pending = useRef<PersonalProfile | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setSavedNow(false);
    try {
      const result = await fetchProfile();
      const content = result.content ?? EMPTY_PROFILE;
      snapshotRef.current = { revision: result.revision, content, updatedAt: result.created_at };
      setSnapshot(snapshotRef.current);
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

  const dirty = snapshot && draft ? JSON.stringify(snapshot.content) !== JSON.stringify(draft) : false;
  // 置灰的按钮必须说明原因，否则用户只看到按钮不可点、不知道什么时候能点。
  const importBlockedReason = !draft || loading
    ? "正在读取个人背景，稍候即可导入"
    : saving ? "正在保存个人背景，稍候即可导入"
    : dirty ? "先保存当前修改，再导入简历"
    : undefined;
  function editEntry(entry: ProfileEntry | null, target: Section = section) {
    setSection(target);
    setEditor({ section: target, entry: entry ? { ...entry } : newEntry(), existing: entry !== null });
  }

  // 弹窗里点「保存」就落库。原实现只写进草稿，用户还得再点一次页面顶部的
  // 「保存个人背景」，而且按钮名字叫保存却没有保存。
  async function saveEntry(value: ProfileEntry) {
    if (!draft) return;
    const list = draft[section];
    const exists = list.some((item) => item.id === value.id);
    const next = { ...draft, [section]: exists ? list.map((item) => item.id === value.id ? value : item) : [value, ...list] };
    setDraft(next);
    setEditor(null);
    await persist(next);
  }

  async function removeEntry(entry: ProfileEntry, target: Section = section) {
    if (!draft) return;
    const confirmed = await confirm({
      title: `删除「${entry.title || "这条经历"}」？`,
      description: "删除后无法恢复。",
      confirmLabel: "删除",
      danger: true,
    });
    if (!confirmed) return;
    const next = { ...draft, [target]: draft[target].filter((item) => item.id !== entry.id) };
    setDraft(next);
    await persist(next);
  }

  async function persist(content = draft, bubbleError = false) {
    if (!content) return;
    if (busy.current) { pending.current = content; return; }
    const base = snapshotRef.current;
    if (!base) return;
    busy.current = true; setSaving(true);
    setError(null);
    try {
      const payload = JSON.stringify(content);
      if (saveIdentity.current?.revision !== base.revision || saveIdentity.current.payload !== payload) {
        saveIdentity.current = { revision: base.revision, payload, requestId: crypto.randomUUID() };
      }
      const result = await saveProfile(base.revision, content, saveIdentity.current.requestId, bubbleError);
      saveIdentity.current = null;
      const savedContent = result.content ?? content;
      snapshotRef.current = { revision: result.revision, content: savedContent, updatedAt: result.created_at };
      setSnapshot(snapshotRef.current);
      setDraft(structuredClone(savedContent));
      setSavedNow(true);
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
      const queued = pending.current;
      pending.current = null;
      if (queued) void persist(queued, bubbleError);
    }
  }

  async function saveBasics(value: PersonalProfile["basics"]) {
    if (!draft) return;
    const next = { ...draft, basics: value };
    setDraft(next);
    setEditor(null);
    await persist(next);
  }

  return (
    <div className="flex max-w-[1240px] flex-1 flex-col">
      <PageHeader
        eyebrow={returnHref ? <Link href={returnHref} onNavigate={(event) => {
          if (!dirty) return;
          /* 导航必须当场拦下，再问用户；先放行再弹窗会让未保存的修改直接丢失。 */
          event.preventDefault();
          void (async () => {
            if (await confirm({
              title: "放弃未保存的个人背景修改？",
              description: "当前修改还没有保存，返回后会丢失。",
              confirmLabel: "放弃修改并返回",
              danger: true,
            })) router.push(returnHref);
          })();
        }}>{returnLabel}</Link> : null}
        title="我的背景"
        note="系统对照岗位要求时引用的经历都在这里；先补齐基本信息，再补充工作、项目或教育经历。"
        actions={<>
          {saving || dirty || savedNow ? <span className={"text-12 max-md:whitespace-normal " + (dirty ? "text-warning" : "text-ink-muted")} role="status">{saving ? "正在保存…" : dirty ? "有尚未保存的修改" : "已保存"}</span> : null}
          <Button variant="secondary" type="button" disabled={!draft || loading || saving || !!dirty} title={importBlockedReason} onClick={() => setImporting(true)}>
            <Icon name="download" size={16} /> 导入简历
          </Button>
          {dirty
            ? <Button type="button" onClick={() => void persist()} disabled={saving || loading}>{saving ? "正在保存…" : "保存个人背景"}</Button>
            : null}
        </>}
      />

      {error ? <ErrorNotice actions={<Button variant="quiet" size="sm" type="button" onClick={() => void (async () => {
        if (dirty && !(await confirm({
          title: "重新载入个人背景？",
          description: "当前未保存的修改会被放弃。",
          confirmLabel: "放弃修改并重新载入",
        }))) return;
        void load();
      })()}>重新载入</Button>}>{error}</ErrorNotice> : null}
      <fieldset className="m-0 grid min-w-0 items-start gap-x-12 gap-y-8 border-0 p-0 pt-6 lg:grid-cols-[minmax(0,1fr)_300px]">
      <div className="flex min-w-0 flex-col gap-6">
          {/* 空态给一条明确的下一步：先写求职方向，再补一段经历。
              原来的橙色提示条只陈述缺什么，没有说该点哪里。 */}
          {draft && !hasProfileContent(draft) ? <WorkspaceEmpty
            title="先写明求职方向，再补一段经历"
            description="系统靠这两项判断你想做什么岗位、你的经历能对上哪些岗位要求。写完这一页，岗位推荐和岗位匹配才有依据。"
            action={<Button type="button" onClick={() => setEditor({ section: "basics" })}>填写基本信息</Button>}
            secondary={<Button variant="secondary" type="button" onClick={() => setImporting(true)}>导入简历自动填写</Button>}
            preview={[
              { title: "求职方向", detail: "想做的岗位方向，例如「前端工程师」。" },
              { title: "一段经历", detail: "工作或项目经历均可，写清做了什么、解决了什么问题。" },
            ]}
          /> : null}
          {loading ? <Surface labelledBy="profile-experiences"><LoadingRegion label="正在读取个人背景…" /></Surface> : null}
          {!loading && !error ? <Surface labelledBy="profile-experiences" className="flex min-w-0 flex-col">
            {/* 这一个标题原先是 sr-only：屏读能听到「工作、项目与教育经历」这一层，
                视觉上却直接看到三个同字号的子标题，没有「这三块是一组」的信号。
                字号体系是 13/16/18/22/30 五档，类名与实际字号不是一一对应（text-16/17/18 都是 18px），
                所以这里按实际档位选：22 / 18 / 16 三层递减。 */}
            <h2 id="profile-experiences" className="m-0 pb-4 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.012em]">工作、项目与教育经历</h2>
            <div className="flex min-w-0 flex-col">
              {sections.map((group) => {
                const list = draft?.[group.id] ?? [];
                return <section key={group.id} className="min-w-0 border-t border-line-quiet pt-4 first:border-t-0 first:pt-0" aria-labelledby={`profile-${group.id}`}>
                  <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
                    <h3 className="m-0 text-ink text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]" id={`profile-${group.id}`}>{group.label}</h3>
                    <Button variant="quiet" size="sm" type="button" onClick={() => editEntry(null, group.id)} disabled={!draft}><Icon name="plus" size={14} /> 添加{group.label}</Button>
                  </div>
                  {list.length === 0
                    ? <p className="m-0 mt-2 text-13 leading-[1.65] text-ink-muted">还没有{group.label}。</p>
                    : <div className="flex min-w-0 flex-col">{list.map((item) => {
                      const body = stripRedundantDescription(item);
                      return <article className="group min-w-0 border-b border-line-quiet py-4 last:border-b-0" key={item.id}>
                      <div className="flex min-w-0 items-baseline justify-between gap-4">
                        <div className="min-w-0">
                          <h4 className="m-0 text-ink [overflow-wrap:anywhere] text-14 font-(--weight-section) leading-[1.4]">{item.title || "未命名经历"}</h4>
                          <p className="mt-0.5 mb-0 text-12 text-ink-muted [overflow-wrap:anywhere]">{[item.organization, item.period].filter(Boolean).join(" · ") || "尚未补充单位或时间"}</p>
                        </div>
                        <div className="flex flex-none items-center gap-1">
                          {/* 灰色无边框的文字和旁边的说明文字长得一样，看不出能点。
                              可点元素统一用蓝色文字，层级靠字号和边框区分。 */}
                          <Button variant="link" size="sm" type="button" onClick={() => editEntry(item, group.id)}>编辑</Button>
                          <Button variant="quiet" size="sm" type="button" className="text-danger hover:bg-danger-tint hover:text-danger" onClick={() => removeEntry(item, group.id)}>删除</Button>
                        </div>
                      </div>
                      {body ? <EntryDescription text={body} /> : null}
                    </article>;})}</div>}
                </section>;
              })}
            </div>
          </Surface> : null}
      </div>

      <aside className="flex min-w-0 flex-col xl:sticky xl:top-6">
        <Surface labelledBy="profile-basics-heading">
          <SurfaceHead id="profile-basics-heading" title="基本信息" action={
            <Button variant="secondary" size="sm" type="button" onClick={() => setEditor({ section: "basics" })} disabled={!draft}>编辑</Button>
          } />
          <dl className="m-0 grid grid-cols-[64px_minmax(0,1fr)] gap-x-4 gap-y-2.5">
            <dt className="text-12 text-ink-muted">所在城市</dt>
            <dd className="m-0 text-13 leading-[1.5] text-ink [overflow-wrap:anywhere]">{draft?.basics.city || "尚未填写"}</dd>
            <dt className="text-12 text-ink-muted">求职方向</dt>
            <dd className="m-0 text-13 leading-[1.5] text-ink [overflow-wrap:anywhere]">{draft?.basics.target || "尚未填写"}</dd>
            <dt className="text-12 text-ink-muted">职业概况</dt>
            <dd className="m-0 text-13 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]">
              {draft?.basics.summary
                ? draft.basics.summary.length > 220
                  ? <details>
                    <summary className="w-fit cursor-pointer list-none text-12 text-action-text marker:content-none hover:underline [&::-webkit-details-marker]:hidden">
                      展开完整内容
                    </summary>
                    <p className="m-0 mt-1.5 whitespace-pre-line">{draft.basics.summary}</p>
                  </details>
                  : <p className="m-0 whitespace-pre-line">{draft.basics.summary}</p>
                : "尚未填写"}
            </dd>
          </dl>
          {changes.length ? <details className="mt-4">
            <summary className="inline-flex min-h-7 w-fit cursor-pointer list-none items-center text-12 font-(--weight-control) text-action-text marker:content-none hover:text-action-hover hover:underline [&::-webkit-details-marker]:hidden">最近更新 · {changes.length} 次</summary>
            <ol className="m-0 mt-2 grid list-none gap-0 p-0">
              {changes.slice(0, 4).map((change) => (
                <li key={change.revision} className="flex min-w-0 items-baseline gap-4 border-b border-line-quiet py-2 last:border-b-0">
                  <span className="min-w-0 flex-1 text-12 leading-[1.5] text-ink-secondary [overflow-wrap:anywhere]">{change.revision === 1 ? "创建个人背景" : `更新了${change.changed_sections.map((name) => name === "学习经历" ? "教育经历" : name).join("、") || "个人背景"}`}</span>
                  <time className="flex-none text-11 text-ink-muted tabular-nums" dateTime={change.created_at}>{formatDate(change.created_at)}</time>
                </li>
              ))}
            </ol>
          </details> : null}
        </Surface>
      </aside>
      </fieldset>
      {editor ? <ProfileEditor editor={editor} onClose={() => setEditor(null)} onSaveEntry={saveEntry} onSaveBasics={saveBasics} basics={draft?.basics ?? EMPTY_PROFILE.basics} /> : null}
      {importing && snapshot ? <ResumeImportDrawer base={snapshot.content} onClose={() => setImporting(false)} onSave={async (value) => { await persist(value, true); }} onReload={async () => {
        const current = await fetchProfile();
        const content = current.content ?? EMPTY_PROFILE;
        setSnapshot({ revision: current.revision, content, updatedAt: current.created_at });
        setDraft(structuredClone(content));
      }} /> : null}
      {confirmDialog}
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
  const fields = ENTRY_FIELDS[editor.section === "basics" ? "work" : editor.section];
  const FIELD = "grid min-w-0 gap-1 text-13 text-ink-secondary";
  /* 新增经历时没有「原值」可比：刚打开的空白表单不能被当成「没改动」，
     否则用户连必填提示都看不到。 */
  const saveHint = isBasics ? profileDraftSaveHint(basics, basicDraft) : profileDraftSaveHint(editor.existing ? editor.entry : null, entry);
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
        <label className={FIELD}>求职方向<Input maxLength={160} value={basicDraft.target} onChange={(event) => setBasicDraft({ ...basicDraft, target: event.target.value })} /></label>
        <label className={FIELD}>职业概况<Textarea className="min-h-[100px]" rows={4} maxLength={1200} value={basicDraft.summary} onChange={(event) => setBasicDraft({ ...basicDraft, summary: event.target.value })} /></label>
      </div> : <div className="grid gap-4 p-5">
        <label className={FIELD}>{fields.title}<Input autoFocus maxLength={160} required value={entry?.title ?? ""} onChange={(event) => setEntry({ ...entry!, title: event.target.value })} /></label>
        <label className={FIELD}>{fields.organization}<Input maxLength={160} value={entry?.organization ?? ""} onChange={(event) => setEntry({ ...entry!, organization: event.target.value })} /></label>
        <label className={FIELD}>时间<Input maxLength={80} placeholder="例如：2022.06 – 2024.03" value={entry?.period ?? ""} onChange={(event) => setEntry({ ...entry!, period: event.target.value })} /></label>
        <label className={FIELD}>经历描述<Textarea className="min-h-[120px]" rows={5} maxLength={2400} value={entry?.description ?? ""} onChange={(event) => setEntry({ ...entry!, description: event.target.value })} /></label>
      </div>}
      <DialogFooter className="border-t border-line-quiet px-5 py-3">
        <Button variant="secondary" type="button" onClick={onClose}>取消</Button>
        {/* 灰按钮必须紧挨着说明原因，放在表单末尾等于让用户回去找。 */}
        {saveHint ? <span className="text-12 text-ink-secondary">{saveHint}</span> : null}
        <Button type="button" disabled={(!isBasics && !entry?.title.trim()) || Boolean(saveHint)} onClick={() => isBasics ? onSaveBasics(basicDraft) : entry?.title.trim() ? onSaveEntry(entry) : undefined}>{isBasics ? "完成" : "保存经历"}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
