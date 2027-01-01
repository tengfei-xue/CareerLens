"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Briefcase,
  ChevronDown,
  ChevronUp,
  FolderGit2,
  GraduationCap,
  History,
  IdCard,
  Pencil,
  Plus,
  Upload,
} from "lucide-react";
import { ErrorNotice, Skeleton } from "../../components/ui/states";
import { useConfirm } from "../../components/ui/use-confirm";
import { Button } from "../../components/ui/shadcn";
import { BTN_GHOST, BTN_PRIMARY, ICON, SURFACE_CARD, TAB_LIST, tabItemClass } from "../../components/ui/saas-surface";
import MemoryManager from "../../components/profile/memory-manager";
import EntryDrawer from "../../components/profile/entry-drawer";
import BasicsDrawer from "../../components/profile/basics-drawer";
import ResumeImportDrawer from "../../components/profile/resume-import-drawer";
import { EMPTY_PROFILE, fetchProfile, fetchProfileChanges, ProfileApiError, saveProfile, type PersonalProfile, type ProfileChange, type ProfileEntry } from "../../lib/profile-api";
import {
  entryTimeLabel,
  externalHref,
  linkParts,
  profileCompleteness,
  toDraft,
  emptyDraft,
  viewEntry,
  type EntryDraft,
  type EntrySection,
} from "../../lib/profile-entry-view";
import { normalizeTaskId } from "../../lib/task-session";
import { safeReturnPath } from "../../lib/return-path";

type Filter = "all" | EntrySection;
type Editor = { section: EntrySection; draft: EntryDraft; existing: boolean } | { section: "basics" } | null;
type SaveIdentity = { revision: number; payload: string; requestId: string };

const SECTIONS: Array<{
  id: EntrySection;
  label: string;
  tab: string;
  add: string;
  icon: typeof Briefcase;
  tone: string;
}> = [
  { id: "work", label: "工作经历", tab: "工作", add: "添加工作经历", icon: Briefcase, tone: "text-[#0066ff] bg-blue-50 ring-blue-500/10" },
  { id: "projects", label: "项目经历", tab: "项目", add: "添加项目经历", icon: FolderGit2, tone: "text-indigo-600 bg-indigo-50 ring-indigo-500/10" },
  { id: "learning", label: "教育经历", tab: "教育", add: "添加教育经历", icon: GraduationCap, tone: "text-emerald-600 bg-emerald-50 ring-emerald-500/10" },
];

const TABS: Array<{ id: Filter; label: string }> = [
  { id: "all", label: "全部" },
  { id: "work", label: "工作" },
  { id: "projects", label: "项目" },
  { id: "learning", label: "教育" },
];

function formatDate(value?: string) {
  if (!value) return "尚未保存";
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function hasProfileContent(profile: PersonalProfile): boolean {
  const { city, target, summary } = profile.basics;
  return Boolean(city.trim() || target.trim() || summary.trim()
    || profile.work.length || profile.projects.length || profile.learning.length);
}

function RichText({ text }: { text: string }) {
  return (
    <>
      {linkParts(text).map((part, index) =>
        part.href ? (
          <a
            key={index}
            href={part.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[#0066ff] underline-offset-2 hover:underline"
          >
            {part.text}
          </a>
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </>
  );
}

/* 正文里的外链补齐 https:// 后按安全外链打开。 */
function EntryLink({ value }: { value: string }) {
  const href = externalHref(value);
  if (!href) return <span>{value}</span>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 text-[#0066ff] hover:underline">
      {value}
      <ArrowUpRight className="size-3" />
    </a>
  );
}

function EntryBody({ entry, section }: { entry: ProfileEntry; section: EntrySection }) {
  const [expanded, setExpanded] = useState(false);
  const view = viewEntry(entry, section);
  if (view.format === "paragraph") {
    return (
      <div className="space-y-2">
        <p className={`m-0 text-[13px] leading-relaxed text-slate-600 [overflow-wrap:anywhere] ${view.canToggle && !expanded ? "line-clamp-3" : ""}`}>
          <RichText text={view.paragraph} />
        </p>
        {view.canToggle ? (
          <button type="button" onClick={() => setExpanded(!expanded)} className="inline-flex items-center gap-0.5 text-[12px] font-medium text-[#0066ff] hover:text-[#0052cc]">
            {expanded ? view.expandedLabel : view.collapsedLabel}
            {expanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
          </button>
        ) : null}
      </div>
    );
  }
  const shown = expanded ? view.bullets : view.bullets.slice(0, view.visibleBullets);
  return (
    <div className="space-y-2">
      {view.summary ? (
        <p className="m-0 text-[13px] leading-relaxed text-slate-600 [overflow-wrap:anywhere]">
          <span className="font-medium text-slate-700">{view.summaryLabel}：</span>
          <RichText text={view.summary} />
        </p>
      ) : null}
      {shown.length ? (
        view.format === "structured" ? (
          <div className="space-y-1">
            <div className="text-[11.5px] font-medium tracking-wide text-slate-400">{view.heading}</div>
            <ul className="m-0 list-disc space-y-1.5 pl-4 text-[13px] leading-relaxed text-slate-600 marker:text-slate-300">
              {shown.map((bullet, index) => (
                <li key={index} className="[overflow-wrap:anywhere]"><RichText text={bullet} /></li>
              ))}
            </ul>
          </div>
        ) : (
          <ul className="m-0 list-disc space-y-1.5 pl-4 text-[13px] leading-relaxed text-slate-600 marker:text-slate-300">
            {shown.map((bullet, index) => (
              <li key={index} className="[overflow-wrap:anywhere]"><RichText text={bullet} /></li>
            ))}
          </ul>
        )
      ) : null}
      {view.canToggle ? (
        <button type="button" onClick={() => setExpanded(!expanded)} className="inline-flex items-center gap-0.5 text-[12px] font-medium text-[#0066ff] hover:text-[#0052cc]">
          {expanded ? view.expandedLabel : view.collapsedLabel}
          {expanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
        </button>
      ) : null}
    </div>
  );
}

export default function ProfilePage({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = use(searchParams);
  if (query.tab === "memory") return <MemoryManager returnTo={safeReturnPath(query.returnTo)} />;
  return <ProfileWorkspace query={query} />;
}

function ProfileWorkspace({ query }: { query: Record<string, string | string[] | undefined> }) {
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
  const [filter, setFilter] = useState<Filter>("all");
  const [editor, setEditor] = useState<Editor>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [importing, setImporting] = useState(false);
  const [summaryExpanded, setSummaryExpanded] = useState(false);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const busy = useRef(false);
  const saveIdentity = useRef<SaveIdentity | null>(null);
  // 保存是串行的：连点两次修改时，后一次不能因为前一次还在飞就丢掉。
  const snapshotRef = useRef(snapshot);
  const pending = useRef<PersonalProfile | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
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
  const importBlockedReason = !draft || loading
    ? "正在读取个人背景，稍候即可导入"
    : saving ? "正在保存个人背景，稍候即可导入"
    : dirty ? "先保存当前修改，再导入简历"
    : undefined;

  function openNew(section: EntrySection) {
    setEditor({ section, draft: emptyDraft(crypto.randomUUID(), section), existing: false });
  }
  function openEdit(entry: ProfileEntry, section: EntrySection) {
    setEditor({ section, draft: toDraft(entry, section), existing: true });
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

  async function saveEntry(value: ProfileEntry, section: EntrySection) {
    if (!draft) return;
    const list = draft[section];
    const exists = list.some((item) => item.id === value.id);
    const next = { ...draft, [section]: exists ? list.map((item) => item.id === value.id ? value : item) : [value, ...list] };
    setDraft(next);
    setEditor(null);
    await persist(next);
  }

  async function saveBasics(value: PersonalProfile["basics"]) {
    if (!draft) return;
    const next = { ...draft, basics: value };
    setDraft(next);
    setEditor(null);
    await persist(next);
  }

  async function removeEntry(entry: ProfileEntry, section: EntrySection) {
    if (!draft) return;
    const confirmed = await confirm({
      title: `删除「${entry.title || "这条经历"}」？`,
      description: "删除后无法恢复；已生成的准备报告会保留当时的快照，但后续新的岗位匹配与准备任务将不再引用这段经历，也不再作为准备报告依据。",
      confirmLabel: "确认删除",
      cancelLabel: "取消",
      danger: true,
    });
    if (!confirmed) return;
    const next = { ...draft, [section]: draft[section].filter((item) => item.id !== entry.id) };
    setDraft(next);
    await persist(next);
  }

  const profile = draft ?? EMPTY_PROFILE;
  const completeness = profileCompleteness(profile);
  const visibleSections = filter === "all" ? SECTIONS : SECTIONS.filter((section) => section.id === filter);

  return (
    <div className="flex w-full flex-1 flex-col">
      {/* 顶部：标题 + 副标题 + 筛选 Tab + 主操作 */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
        <div className="min-w-0">
          <h1 className="m-0 text-[22px] leading-tight font-semibold tracking-[-0.025em] text-slate-900 sm:text-[24px]">
            我的背景
          </h1>
          <p className="m-0 mt-1 text-[13px] text-slate-500">
            个人履历与求职意向档案。系统对照岗位要求、生成准备报告时会引用这里的履历；修改后作用于后续新任务。
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2 self-start sm:self-auto">
          {returnHref ? (
            <Link
              href={returnHref}
              className="text-[12.5px] font-medium text-slate-500 no-underline transition-colors hover:text-[#0066ff]"
              onClick={(event) => {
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
              }}
            >
              {returnLabel}
            </Link>
          ) : null}
          <button type="button" className={`${BTN_GHOST} h-8 px-3 text-[12.5px]`} disabled={saving || !!dirty}
            onClick={() => router.push("/profile?tab=memory")}>
            我的经历
          </button>
          <button
            type="button"
            disabled={!draft || loading || saving || !!dirty}
            title={importBlockedReason}
            onClick={() => setImporting(true)}
            className={`${BTN_PRIMARY} h-8 px-3.5 text-[12.5px] font-medium`}
          >
            <Upload className="size-3.5" />
            导入简历
          </button>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <div className={TAB_LIST} role="tablist" aria-label="筛选经历类型">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={filter === tab.id}
              onClick={() => setFilter(tab.id)}
              className={tabItemClass(filter === tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <span className="text-[12px] text-slate-400" role="status">
          {saving ? "正在保存…" : dirty ? "有尚未保存的修改" : ""}
        </span>
      </div>

      {error ? (
        <ErrorNotice actions={<Button variant="quiet" size="sm" type="button" onClick={() => void load()}>重新载入</Button>}>
          {error}
        </ErrorNotice>
      ) : null}

      <div className="mt-5 grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
        {/* 左栏：经历列表 */}
        <div className="min-w-0 space-y-4 lg:col-span-8">
          {loading ? (
            <section className={`${SURFACE_CARD} p-5`} aria-busy="true" aria-label="正在读取个人背景">
              <Skeleton className="h-4 w-32" />
              <div className="mt-4 space-y-3">
                <Skeleton className="h-3.5 w-[52%]" />
                <Skeleton className="h-3 w-[78%]" />
                <Skeleton className="h-3 w-[64%]" />
              </div>
            </section>
          ) : null}

          {!loading && draft && !hasProfileContent(draft) ? (
            <section className={`${SURFACE_CARD} p-6`}>
              <h2 className="m-0 text-[15px] font-semibold text-slate-900">先写明求职方向，再补一段经历</h2>
              <p className="m-0 mt-2 max-w-[56ch] text-[13px] leading-relaxed text-slate-600">
                系统靠这两项判断你想做什么岗位、你的经历能对上哪些岗位要求。写完这一页，岗位推荐和岗位匹配才有依据。
              </p>
              <div className="mt-5 flex flex-wrap items-center gap-2">
                <button type="button" onClick={() => setEditor({ section: "basics" })} className={`${BTN_PRIMARY} h-8 px-3.5 text-[12.5px] font-medium`}>
                  填写基本信息
                </button>
                <button type="button" onClick={() => openNew("work")} className={`${BTN_GHOST} h-8 px-3.5 text-[12.5px] font-medium`}>
                  添加一段经历
                </button>
              </div>
            </section>
          ) : null}

          {!loading && draft ? visibleSections.map((section) => {
            const Icon = section.icon;
            const list = profile[section.id];
            return (
              <section key={section.id} className={`${SURFACE_CARD} overflow-hidden`} aria-labelledby={`profile-${section.id}`}>
                <div className="flex items-center justify-between gap-3 border-b border-slate-900/[0.06] px-5 py-3.5">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <div className={`grid size-7 shrink-0 place-items-center rounded-lg ring-1 ${section.tone}`}>
                      <Icon className="size-3.5" />
                    </div>
                    <h2 id={`profile-${section.id}`} className="m-0 text-[14px] font-semibold text-slate-900">{section.label}</h2>
                    <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-500 tabular-nums">{list.length}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => openNew(section.id)}
                    className="inline-flex h-7 items-center gap-1 rounded-md px-2.5 text-[12px] font-medium text-[#0066ff] transition-colors hover:bg-blue-50/80"
                  >
                    <Plus className="size-3.5" />
                    {section.add}
                  </button>
                </div>
                {list.length === 0 ? (
                  <div className="px-5 py-8 text-center">
                    <p className="m-0 text-[13px] text-slate-400">暂无{section.label}</p>
                    <button type="button" onClick={() => openNew(section.id)} className="mt-2.5 text-[12.5px] font-medium text-[#0066ff] hover:underline">
                      + {section.add}
                    </button>
                  </div>
                ) : (
                  <div className="divide-y divide-slate-900/[0.06]">
                    {list.map((entry) => {
                      const view = viewEntry(entry, section.id);
                      const time = entryTimeLabel(entry);
                      /* 岗位匹配页的「依据来源」链接直接跳到这一条经历，所以这里给出稳定的锚点。 */
                      return (
                        <article id={`profile-entry-${entry.id}`} key={entry.id} className="scroll-mt-24 space-y-2.5 p-5 transition-colors duration-150 hover:bg-[#fafbfc]">
                          <div className="flex items-start justify-between gap-4">
                            <div className="min-w-0">
                              <h3 className="m-0 text-[14.5px] leading-snug font-semibold text-slate-900 [overflow-wrap:anywhere]">
                                {entry.title || "未命名经历"}
                              </h3>
                              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-slate-500 tabular-nums">
                                <span className="[overflow-wrap:anywhere]">{entry.organization || (section.id === "projects" ? "个人独立项目" : "未填写单位")}</span>
                                {section.id === "learning" && view.degree ? (
                                  <>
                                    <span className="text-slate-300">·</span>
                                    <span>{view.degree}</span>
                                  </>
                                ) : null}
                                {time ? (
                                  <>
                                    <span className="text-slate-300">·</span>
                                    <span>{time}</span>
                                  </>
                                ) : null}
                                {view.link ? (
                                  <>
                                    <span className="text-slate-300">·</span>
                                    <EntryLink value={view.link} />
                                  </>
                                ) : null}
                              </div>
                            </div>
                            <div className="flex shrink-0 items-center gap-1">
                              <button
                                type="button"
                                onClick={() => openEdit(entry, section.id)}
                                className="h-7 rounded-md px-2.5 text-[12px] font-medium text-slate-600 transition-colors hover:bg-blue-50/70 hover:text-[#0066ff]"
                              >
                                编辑
                              </button>
                              <button
                                type="button"
                                onClick={() => void removeEntry(entry, section.id)}
                                className="h-7 rounded-md px-2.5 text-[12px] font-medium text-slate-400 transition-colors hover:bg-red-50 hover:text-red-600"
                              >
                                删除
                              </button>
                            </div>
                          </div>

                          {view.tags.length ? (
                            <div className="flex flex-wrap items-center gap-1.5">
                              {view.tags.map((tag) => (
                                <span key={tag} className="rounded-md bg-slate-100/90 px-2 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-900/[0.04]">
                                  {tag}
                                </span>
                              ))}
                            </div>
                          ) : null}

                          {entry.description.trim() ? <EntryBody entry={entry} section={section.id} /> : null}
                        </article>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          }) : null}
        </div>

        {/* 右栏：Sticky 侧栏 */}
        <aside className="min-w-0 space-y-4 lg:sticky lg:top-[72px] lg:col-span-4">
          <section className={`${SURFACE_CARD} overflow-hidden`} aria-labelledby="profile-basics-heading">
            <div className="flex items-center justify-between gap-2 border-b border-slate-900/[0.06] px-5 py-3.5">
              <div className="flex items-center gap-2">
                <IdCard className={`${ICON} text-slate-500`} />
                <h2 id="profile-basics-heading" className="m-0 text-[14px] font-semibold tracking-tight text-slate-900">基本信息</h2>
              </div>
              <button
                type="button"
                onClick={() => setEditor({ section: "basics" })}
                disabled={!draft}
                className={`${BTN_GHOST} h-7 rounded-md px-2.5 text-[12px] font-medium text-slate-700`}
              >
                <Pencil className="size-3 text-slate-500" />
                编辑
              </button>
            </div>
            <div className="space-y-4 p-5">
              <div className="grid grid-cols-2 gap-3">
                <div className="rounded-lg bg-[#f8fafc] p-2.5 ring-1 ring-slate-900/[0.05]">
                  <div className="text-[11px] text-slate-400">所在城市</div>
                  <div className="mt-0.5 text-[13.5px] font-semibold text-slate-900 [overflow-wrap:anywhere]">
                    {loading ? "…" : profile.basics.city || "尚未填写"}
                  </div>
                </div>
                <div className="rounded-lg bg-[#f8fafc] p-2.5 ring-1 ring-slate-900/[0.05]">
                  <div className="text-[11px] text-slate-400">求职方向</div>
                  <div className="mt-0.5 truncate text-[13px] font-semibold text-slate-900" title={profile.basics.target}>
                    {loading ? "…" : profile.basics.target || "尚未填写"}
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11.5px] font-medium text-slate-500">职业概况</span>
                  {profile.basics.summary.length > 90 ? (
                    <button
                      type="button"
                      onClick={() => setSummaryExpanded(!summaryExpanded)}
                      className="text-[11.5px] font-medium text-[#0066ff] hover:text-[#0052cc]"
                    >
                      {summaryExpanded ? "收起" : "展开全文"}
                    </button>
                  ) : null}
                </div>
                <p className={`m-0 text-[12.5px] leading-relaxed text-slate-600 [overflow-wrap:anywhere] ${summaryExpanded ? "whitespace-pre-line" : "line-clamp-3"}`}>
                  {loading ? "…" : profile.basics.summary || "尚未填写"}
                </p>
              </div>

              <div className="flex items-center justify-between border-t border-slate-900/[0.06] pt-3 text-[11.5px] text-slate-400">
                <span className="inline-flex items-center gap-1">
                  <History className="size-3" />
                  {snapshot?.updatedAt ? `创建于 ${formatDate(snapshot.updatedAt)}` : "尚未保存"}
                </span>
                <span className="font-medium text-slate-500 tabular-nums">{changes.length} 次记录</span>
              </div>
            </div>
          </section>

          <section className={`${SURFACE_CARD} space-y-3 p-5`} aria-labelledby="profile-completeness">
            <div className="flex items-center justify-between">
              <h2 id="profile-completeness" className="m-0 text-[13px] font-semibold text-slate-900">档案完整度</h2>
              <span
                className={`text-[12px] font-semibold tabular-nums ${
                  completeness.percent >= 100 ? "text-emerald-600" : completeness.percent >= 60 ? "text-[#0066ff]" : "text-amber-600"
                }`}
              >
                {loading ? "…" : `${completeness.percent}%`}
              </span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-valuenow={completeness.percent} aria-valuemin={0} aria-valuemax={100} aria-label="档案完整度">
              <div
                className={`h-full rounded-full transition-all duration-300 ${
                  completeness.percent >= 100 ? "bg-emerald-500" : completeness.percent >= 60 ? "bg-[#0066ff]" : "bg-amber-500"
                }`}
                style={{ width: `${completeness.percent}%` }}
              />
            </div>
            <div className="grid grid-cols-3 gap-2 pt-1 text-center">
              {SECTIONS.map((section) => (
                <div key={section.id} className="rounded-lg bg-[#f8fafc] p-2 ring-1 ring-slate-900/[0.04]">
                  <div className="text-[14px] font-semibold text-slate-900 tabular-nums">{loading ? "…" : profile[section.id].length}</div>
                  <div className="text-[11px] text-slate-500">{section.tab}</div>
                </div>
              ))}
            </div>
            {completeness.parts.some((part) => !part.done) ? (
              <p className="m-0 text-[11.5px] leading-relaxed text-slate-400">
                还缺：{completeness.parts.filter((part) => !part.done).map((part) => part.label).join("、")}
              </p>
            ) : null}
          </section>
        </aside>
      </div>

      {editor?.section === "basics" ? (
        <BasicsDrawer basics={profile.basics} onClose={() => setEditor(null)} onSave={(value) => void saveBasics(value)} />
      ) : null}
      {editor && editor.section !== "basics" ? (
        <EntryDrawer
          section={editor.section}
          initial={editor.draft}
          existing={editor.existing}
          onClose={() => setEditor(null)}
          onSave={(value) => void saveEntry(value, editor.section)}
        />
      ) : null}
      {importing && snapshot ? (
        <ResumeImportDrawer
          base={snapshot.content}
          onClose={() => setImporting(false)}
          onSave={async (value) => { await persist(value, true); }}
          onReload={async () => {
            const current = await fetchProfile();
            const content = current.content ?? EMPTY_PROFILE;
            snapshotRef.current = { revision: current.revision, content, updatedAt: current.created_at };
            setSnapshot(snapshotRef.current);
            setDraft(structuredClone(content));
          }}
        />
      ) : null}
      {confirmDialog}
    </div>
  );
}
