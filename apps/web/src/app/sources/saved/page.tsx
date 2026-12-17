"use client";

import { use, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import PageHeader, { Surface } from "../../../components/ui/page-header";
import SideDrawer, { ConfirmDialog } from "../../../components/ui/overlays";
import { TextAreaField, TextField } from "../../../components/ui/form";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { FilterSelect, SearchInput } from "../../../components/ui/toolbar";
import { learningResourcesHref, learningSelection, type LearningSearchParams } from "../../../lib/learning-resources-path";
import SavedList from "../../../components/sources/saved-list";
import { Button } from "../../../components/ui/shadcn";
import { useConfirm } from "../../../components/ui/use-confirm";
import { deleteSavedResourceFile, downloadSavedResourceFile, fetchSavedResource, fetchSavedResources,
  previewSavedResourceFile, removeResource, resourceErrorMessage, ResourceApiError, safeResourceUrl, savedResourceSaveHint, saveResource,
  uploadSavedResourceFile, type ResourcePage, type ResourceSort, type SavedFilePreview, type SavedResource } from "../../../lib/saved-resources-api";
import { publishSavedResource } from "../../../lib/learning-resources-api";
import SourcesTabs from "../../../components/sources/sources-tabs";

type Draft = { id: string; revision: number; title: string; url: string; category: string; note: string;
  tagsText: string; isLink: boolean; isFile: boolean; fileName: string | null; fileAvailable: boolean;
  sourceId: string | null; sourceVersionId: string | null };

const TAG_FILTER_INPUT = "h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper px-3 text-12 text-ink transition-[color,box-shadow] outline-none placeholder:text-ink-muted hover:border-action focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25";
const CONFLICT_LATEST_FIELD = "m-2 my-2 grid grid-cols-[100px_minmax(0,1fr)] gap-3 text-13 leading-normal [overflow-wrap:anywhere]";

export default function SavedResourcesPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const params = use(searchParams);
  const { roleId, draftId } = learningSelection(params);
  const addRequested = params.add === "1";
  const [page, setPage] = useState<ResourcePage | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<string | undefined>();
  const [kind, setKind] = useState<"" | "link" | "note" | "file">("");
  const [tag, setTag] = useState("");
  const [sort, setSort] = useState<ResourceSort>("updated_desc");
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [latestVersion, setLatestVersion] = useState<SavedResource | null>(null);
  const [conflictLoading, setConflictLoading] = useState(false);
  const [conflictLoadError, setConflictLoadError] = useState<string | null>(null);
  const [resourceRemoved, setResourceRemoved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[] | null>(null);
  const [removing, setRemoving] = useState<SavedResource[] | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [filePreview, setFilePreview] = useState<SavedFilePreview | null>(null);
  const [filePreviewing, setFilePreviewing] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [deletingFile, setDeletingFile] = useState<SavedResource | null>(null);
  const [deleteFileError, setDeleteFileError] = useState<string | null>(null);
  const [publishing, setPublishing] = useState<string | null>(null);
  const busy = useRef(false);
  const original = useRef("");
  const addOpened = useRef(false);
  const { confirm, dialog: confirmDialog } = useConfirm();

  useEffect(() => {
    let active = true;
    setLoading(true);
    setListError(null);
    setSelectedIds(null);
    const timer = window.setTimeout(() => {
      void fetchSavedResources({ query, category, kind: kind || undefined, tag, sort, offset })
        .then((result) => { if (active) setPage(result); })
        .catch(() => { if (active) setListError("暂时无法读取收藏。已显示的内容为上次结果，请重试。"); })
        .finally(() => { if (active) setLoading(false); });
    }, 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [query, category, kind, tag, sort, offset, refresh]);

  const closeDraft = useCallback(async () => {
    if (busy.current) return;
    if (draft && (JSON.stringify(draft) !== original.current || file !== null) && !(await confirm({
      title: "放弃这份资料的修改？",
      description: "资料或附件尚未保存，放弃后这些修改会丢失。",
      confirmLabel: "放弃修改",
      danger: true,
    }))) return;
    setDraft(null);
    setFile(null); setFilePreview(null); setFileError(null);
  }, [draft, file, confirm]);

  function open(row?: SavedResource, isLink = true, isFile = false) {
    const next: Draft = row ? { id: row.id, revision: row.revision, title: row.title, url: row.url ?? "",
      category: row.category, note: row.note, tagsText: row.tags.join("、"), isLink: row.url !== null, isFile: row.file_name !== null,
      fileName: row.file_name, fileAvailable: row.file_available, sourceId: row.source_id, sourceVersionId: row.source_version_id }
      : { id: crypto.randomUUID(), revision: 0, title: "", url: "", category: category ?? "", note: "", tagsText: "",
        isLink, isFile, fileName: null, fileAvailable: false, sourceId: null, sourceVersionId: null };
    original.current = JSON.stringify(next);
    setError(null); setConflict(false); setLatestVersion(null); setConflictLoading(false);
    setConflictLoadError(null); setResourceRemoved(false); setFile(null); setFilePreview(null); setFileError(null); setDraft(next);
  }
  useEffect(() => {
    if (!addRequested || addOpened.current) return;
    addOpened.current = true;
    open(undefined, true);
    const url = new URL(window.location.href);
    url.searchParams.delete("add");
    window.history.replaceState(null, "", url.pathname + url.search);
  }, [addRequested]);
  function change(values: Partial<Draft>) { setDraft((current) => current ? { ...current, ...values } : current); }
  const saveHint = draft ? savedResourceSaveHint(original.current, draft, file !== null, draft.revision === 0) : "";

  async function readConflictVersion(id: string) {
    setConflictLoading(true); setConflictLoadError(null); setResourceRemoved(false);
    try {
      const current = await fetchSavedResource(id);
      setLatestVersion(current);
    } catch (cause) {
      if (cause instanceof ResourceApiError && cause.status === 404) setResourceRemoved(true);
      else setConflictLoadError("暂时无法读取最新版本。你的草稿仍保留，稍后可重试。");
    } finally { setConflictLoading(false); }
  }

  function draftFromResource(row: SavedResource): Draft {
    return { id: row.id, revision: row.revision, title: row.title, url: row.url ?? "",
      category: row.category, note: row.note, tagsText: row.tags.join("、"), isLink: row.url !== null, isFile: row.file_name !== null,
      fileName: row.file_name, fileAvailable: row.file_available, sourceId: row.source_id, sourceVersionId: row.source_version_id };
  }

  async function loadLatestVersion() {
    if (!latestVersion || !draft) return;
    if (!(await confirm({
      title: "载入最新已保存的版本？",
      description: "当前未保存的输入会被替换。",
      confirmLabel: "载入最新版本",
      danger: true,
    }))) return;
    const next = draftFromResource(latestVersion);
    original.current = JSON.stringify(next);
    setDraft(next); setFile(null); setFilePreview(null); setFileError(null);
    setConflict(false); setLatestVersion(null); setError(null); setNotice("已载入最新版本，请核对后保存。");
  }

  function keepDraftOnLatestVersion() {
    if (!draft || !latestVersion) return;
    setDraft({ ...draft, revision: latestVersion.revision });
    setConflict(false); setLatestVersion(null); setError(null); setNotice("草稿仍保留；点击“保存资料”后才会提交修改。");
  }

  async function save() {
    if (!draft || busy.current || conflict) return;
    if (saveHint) return;
    const tags = [...new Set(draft.tagsText.split(/[、,，]/).map((value) => value.trim()).filter(Boolean))];
    if (!draft.title.trim() || (draft.isLink && !safeResourceUrl(draft.url.trim())) ||
        (!draft.isLink && !draft.isFile && !draft.note.trim())) {
      setError(draft.isLink ? "请填写资料标题和有效的 HTTP 或 HTTPS 链接。" : "请填写资料标题和笔记内容。"); return;
    }
    if (draft.isFile && (draft.revision === 0 || file !== null) && (!file || !filePreview)) {
      setFileError("请先选择文件并生成预览。"); return;
    }
    if (tags.length > 8 || tags.some((tag) => tag.length > 32)) { setError("最多添加8个标签，每个标签不超过32字。"); return; }
    busy.current = true; setSaving(true); setError(null);
    try {
      const input = { expected_revision: draft.revision, title: draft.title.trim(),
        url: draft.isLink ? draft.url.trim() : null, category: draft.category.trim(), note: draft.note.trim(), tags,
        source_id: draft.sourceId, source_version_id: draft.sourceVersionId };
      if (draft.isFile && file && filePreview) await uploadSavedResourceFile(draft.id, file, filePreview, input);
      else await saveResource(draft.id, input);
      setDraft(null); setFile(null); setFilePreview(null); setNotice("资料已保存至我的收藏。"); setOffset(0); setRefresh((value) => value + 1);
    } catch (cause) {
      setError(resourceErrorMessage(cause));
      const revisionConflict = cause instanceof ResourceApiError && cause.status === 409 &&
        cause.code === "SAVED_RESOURCE_REVISION_CONFLICT";
      setConflict(revisionConflict);
      setLatestVersion(null); setConflictLoadError(null); setResourceRemoved(false);
      if (revisionConflict) void readConflictVersion(draft.id);
    } finally { busy.current = false; setSaving(false); }
  }
  async function previewFile() {
    if (!draft || !file || busy.current) return;
    setFilePreviewing(true); setFileError(null);
    try { setFilePreview(await previewSavedResourceFile(draft.id, file)); }
    catch (cause) { setFilePreview(null); setFileError(resourceErrorMessage(cause)); }
    finally { setFilePreviewing(false); }
  }
  async function downloadFile(row: SavedResource) {
    setNotice("正在下载并校验文件…");
    try {
      const result = await downloadSavedResourceFile(row.id);
      const href = URL.createObjectURL(result.blob);
      const anchor = document.createElement("a"); anchor.href = href; anchor.download = result.fileName;
      document.body.append(anchor); anchor.click(); anchor.remove(); window.setTimeout(() => URL.revokeObjectURL(href), 1000);
      setNotice("文件已通过 SHA-256 校验并开始下载。");
    } catch (cause) { setNotice(resourceErrorMessage(cause)); }
  }
  async function deleteFile() {
    if (!deletingFile || busy.current) return;
    busy.current = true; setSaving(true); setDeleteFileError(null);
    try {
      await deleteSavedResourceFile(deletingFile.id, deletingFile.revision);
      setDeletingFile(null); setOffset(0); setRefresh((value) => value + 1); setNotice("附件已删除；收藏条目仍保留。");
    } catch (cause) { setDeleteFileError(resourceErrorMessage(cause)); }
    finally { busy.current = false; setSaving(false); }
  }
  async function publish(row: SavedResource) {
    if (busy.current || publishing) return;
    setPublishing(row.id); setNotice("");
    try {
      await publishSavedResource(row.id);
      setNotice(`已把「${row.title}」存为可引用资料，报告可以引用它了。`);
      setRefresh((value) => value + 1);
    } catch {
      setNotice(`「${row.title}」暂时没有保存成功，请稍后重试。`);
    } finally { setPublishing(null); }
  }
  async function remove() {
    if (!removing || busy.current) return;
    busy.current = true; setSaving(true); setRemoveError(null);
    let confirmed = 0;
    let failure: unknown;
    try {
      for (const row of removing) {
        try {
          await removeResource(row.id, row.revision);
          confirmed += 1;
        } catch (cause) {
          failure = cause;
        }
      }
      if (removing.length === 1 && confirmed === 0) {
        setRemoveError(resourceErrorMessage(failure));
        return;
      }
      const unconfirmed = removing.length - confirmed;
      setNotice(unconfirmed > 0
        ? `已移除 ${confirmed} 项，${unconfirmed} 项未确认移除。请核对刷新后的收藏。`
        : removing.length > 1
          ? `已移除 ${confirmed} 项收藏，历史报告引用仍保留。`
          : "已移除收藏，历史报告引用不受影响。");
      setRemoving(null);
      setOffset(0);
      setRefresh((value) => value + 1);
    } finally { busy.current = false; setSaving(false); }
  }
  const selectedRows = page?.items.filter((row) => !row.file_available && selectedIds?.includes(row.id)) ?? [];
  function toggleSelection(row: SavedResource) {
    if (loading || listError || row.file_available) return;
    setSelectedIds((current) => {
      if (!current) return current;
      return current.includes(row.id) ? current.filter((id) => id !== row.id) : [...current, row.id];
    });
  }
  function confirmRemoval(rows: SavedResource[]) {
    if (!rows.length || rows.some((row) => row.file_available) || busy.current) return;
    setRemoveError(null);
    setRemoving(rows);
  }
  const categories = page?.categories ?? [];

  return <div className="flex flex-1 flex-col gap-4 *:min-w-0">
    <PageHeader title="我的资料" className="mb-1"
      note="你保存的链接、笔记和文件。准备时可以直接选用，报告里会保留出处。"
      actions={<>
        <details className="relative [&>summary]:list-none [&>summary]:cursor-pointer [&>summary]:marker:content-none [&>summary::-webkit-details-marker]:hidden">
          <summary className="inline-flex h-(--control-h) items-center rounded-control bg-action px-4 text-13 font-(--weight-control) text-white hover:bg-action-hover">添加资料</summary>
          <div className="absolute right-0 top-full z-20 mt-1 grid min-w-36 gap-1 rounded-card border border-line bg-paper p-1 shadow-(--shadow-float)">
            <button type="button" className="rounded-control px-3 py-2 text-left text-13 text-ink hover:bg-surface-row" onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); open(undefined, true); }}>添加链接</button>
            <button type="button" className="rounded-control px-3 py-2 text-left text-13 text-ink hover:bg-surface-row" onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); open(undefined, false); }}>写一条笔记</button>
            <button type="button" className="rounded-control px-3 py-2 text-left text-13 text-ink hover:bg-surface-row" onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); open(undefined, false, true); }}>上传文件</button>
          </div>
        </details>
        {page && page.items.length > 1 ? <Button variant="quiet" size="sm" type="button" aria-pressed={selectedIds !== null}
          disabled={loading || Boolean(listError) || saving}
          onClick={() => setSelectedIds((current) => current === null ? [] : null)}>
          {selectedIds === null ? "批量管理" : "退出批量"}
        </Button> : null}
      </>} />
    <SourcesTabs active="saved" roleId={roleId} draftId={draftId} />
    {draftId ? <Button variant="link" asChild><Link href={"/research/new?" + new URLSearchParams({ draftId })}>返回准备草案</Link></Button> : null}
    {loading || notice ? <p className="m-0 text-13 text-ink-secondary [overflow-wrap:anywhere]" role="status" aria-live="polite">{loading ? "正在更新收藏…" : notice}</p> : null}
    {listError ? <ErrorNotice title="收藏暂时无法更新" actions={<Button variant="secondary" type="button" onClick={() => setRefresh((value) => value + 1)}>重新读取</Button>}>{listError}</ErrorNotice> : null}
    <Surface as="section" labelledBy="saved-resources-heading" className="flex min-w-0 flex-col" aria-busy={loading}>
      <h2 id="saved-resources-heading" className="sr-only">收藏列表</h2>
      {selectedIds !== null ? <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line-quiet pb-3">
        <span className="text-12 text-ink-muted" aria-live="polite">本页已选 {selectedRows.length} 项</span>
        <Button variant="secondary" size="sm" type="button"
          disabled={!selectedRows.length || loading || Boolean(listError) || saving}
          onClick={() => confirmRemoval(selectedRows)}>移除所选收藏</Button>
      </div> : null}
      {page && page.total > 1 ? <div className="flex flex-wrap items-center gap-2 border-t border-b border-line-quiet py-3">
        <SearchInput fluid value={query} onChange={(value) => { setQuery(value.slice(0, 160)); setOffset(0); }} placeholder="搜索收藏的资料" label="搜索收藏的资料" />
        <FilterSelect label="资料分类" value={category === undefined ? "all" : JSON.stringify(category)} onChange={(value) => { setCategory(value === "all" ? undefined : JSON.parse(value) as string); setOffset(0); }}
          options={[{ value: "all", label: "全部分类" }, ...categories.map((item) => ({ value: JSON.stringify(item.name), label: item.name || "未分类" }))]} />
        <FilterSelect label="资料类型" value={kind} onChange={(value) => { setKind(value as typeof kind); setOffset(0); }}
          options={[{ value: "", label: "全部类型" }, { value: "link", label: "链接" }, { value: "note", label: "笔记" }, { value: "file", label: "文件" }]} />
        <FilterSelect label="排序方式" value={sort} onChange={(value) => { setSort(value as ResourceSort); setOffset(0); }}
          options={[{ value: "updated_desc", label: "最近更新" }, { value: "title_asc", label: "标题升序" }, { value: "title_desc", label: "标题降序" }]} />
        <label className="w-[140px]"><span className="sr-only">按标签筛选</span><input aria-label="按标签筛选" className={TAG_FILTER_INPUT} value={tag}
          onChange={(event) => { setTag(event.target.value.slice(0, 32)); setOffset(0); }}
          maxLength={32} placeholder="按标签筛选" /></label>
      </div> : null}
      <div className="flex min-w-0 flex-col [overflow-wrap:anywhere]">
        {page === null && loading ? <LoadingRegion label="正在读取你的收藏…" /> : null}
        {page?.items.length ? <SavedList rows={page.items} onOpen={open}
          selectedIds={selectedIds} onToggleSelection={toggleSelection}
          onPublish={(row) => void publish(row)} publishing={publishing}
          onRemove={(row) => confirmRemoval([row])} onDownloadFile={(row) => void downloadFile(row)}
          onDeleteFile={(row) => { setDeleteFileError(null); setDeletingFile(row); }}
          onReplaceFile={(row) => open(row, false, true)} />
        : null}
        {page && !page.items.length && !loading && !listError ? (query || category !== undefined || kind || tag ? <div className="flex flex-1 items-center"><EmptyState title="没有找到匹配的资料"
          actions={<Button variant="secondary" type="button" onClick={() => { setQuery(""); setCategory(undefined); setKind(""); setTag(""); setOffset(0); }}>清除筛选</Button>}>
          试试其他关键词、标签或分类。
        </EmptyState></div> : <div className="mx-auto w-full max-w-[56ch] py-10">
          <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">还没有收藏的资料</h2>
          <p className="m-0 mt-2 text-13 leading-[1.7] text-ink-secondary">保存链接、笔记或文件，下次准备这个岗位时可以直接选用，报告里会保留出处。</p>
          {/* 页头的「添加资料」收在菜单里；空态直接把三种入口摆出来，
              用户不必先发现那个菜单。 */}
          <div className="mt-5 flex flex-wrap items-center gap-2">
            <Button type="button" onClick={() => open(undefined, true)}>添加链接</Button>
            <Button variant="secondary" type="button" onClick={() => open(undefined, false)}>写一条笔记</Button>
            <Button variant="secondary" type="button" onClick={() => open(undefined, false, true)}>上传文件</Button>
          </div>
        </div>) : null}
        {page && page.total > 0 ? <div className="flex flex-wrap items-center gap-3 pt-4">
          <span className="mr-auto text-12 tabular-nums text-ink-muted">
            共 {page.total} 项{offset > 0 || page.total > page.limit ? ` · 第 ${Math.floor(offset / page.limit) + 1} 页` : ""}
          </span>
          {offset > 0 || page.total > page.limit ? <>
            <Button variant="secondary" type="button" disabled={loading || offset === 0} onClick={() => setOffset(Math.max(0, offset - page.limit))}>上一页</Button>
            <Button variant="secondary" type="button" disabled={loading || offset + page.limit >= page.total || offset + page.limit > 10000} onClick={() => setOffset(offset + page.limit)}>下一页</Button>
          </> : null}
        </div> : null}
      </div>
    </Surface>
    <SideDrawer open={draft !== null} title={draft?.revision ? "查看与编辑资料" : draft?.isFile ? "上传资料" : draft?.isLink ? "添加链接" : "写笔记"}
      caption="仅你可见 · 保存后可继续调整分类和备注" onClose={closeDraft}
      footer={<><Button variant="secondary" type="button" disabled={saving} onClick={() => void closeDraft()}>取消</Button>
        {/* 灰按钮必须紧挨着说明原因，放在表单末尾等于让用户回去找。 */}
        {saveHint ? <span className="text-12 text-ink-secondary">{saveHint}</span> : null}
        <Button type="submit" form="saved-resource-form"
          disabled={saving || conflict || filePreviewing || Boolean(saveHint) || Boolean(draft?.isFile &&
            (draft.revision === 0 || file !== null) && (!file || !filePreview))}>
          {saving ? "正在保存…" : draft?.isFile && draft.revision === 0 ? "保存文件" : "保存资料"}</Button></>}>
      {draft ? <form id="saved-resource-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
        {error ? <ErrorNotice title="资料尚未保存">{error}</ErrorNotice> : null}
        {conflict ? <section className="my-5 rounded-control border border-line bg-surface-soft p-4 [&>p]:text-13 [&>p]:leading-[1.55] [&>p]:text-ink-secondary" aria-label="版本冲突恢复">
          <h3 className="m-0 mb-2 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">这份资料已在别处更新</h3>
          <p>你的草稿保留在编辑框中。先核对最新已保存版本，再选择如何继续。</p>
          {conflictLoading ? <p role="status">正在读取最新版本…</p> : null}
          {conflictLoadError ? <p role="alert" className="m-0 text-13 leading-[1.55] text-ink-secondary">{conflictLoadError} <Button variant="link" type="button" onClick={() => void readConflictVersion(draft.id)}>重试读取</Button></p> : null}
          {resourceRemoved ? <p role="alert">这份资料已从收藏中移除，当前草稿未丢失，也不能覆盖已移除的资料。</p> : null}
          {latestVersion ? <>
            <div className="mt-3 min-w-0 rounded-control border border-line bg-paper p-4">
              <strong className="mb-3 block [overflow-wrap:anywhere]">最新已保存版本 · 第 {latestVersion.revision} 版</strong>
              <p className={CONFLICT_LATEST_FIELD}><span>标题</span>{latestVersion.title}</p>
              {latestVersion.url ? <p className={CONFLICT_LATEST_FIELD}><span>链接</span><bdi>{latestVersion.url}</bdi></p> : null}
              <p className={CONFLICT_LATEST_FIELD}><span>分类</span>{latestVersion.category || "未分类"}</p>
              <p className={CONFLICT_LATEST_FIELD}><span>备注 / 笔记</span>{latestVersion.note || "无"}</p>
              <p className={CONFLICT_LATEST_FIELD}><span>标签</span>{latestVersion.tags.join("、") || "无"}</p>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button variant="secondary" type="button" disabled={saving} onClick={() => void loadLatestVersion()}>载入最新内容</Button>
              <Button type="button" disabled={saving} onClick={keepDraftOnLatestVersion}>保留我的草稿并继续编辑</Button>
            </div>
            <p className="text-12 text-ink-muted">选择保留草稿不会自动保存；下一次保存仍会检查最新版本。</p>
          </> : null}
        </section> : null}
        <fieldset disabled={saving || filePreviewing} className="m-0 flex min-w-0 flex-col gap-4 border-0 p-0">
          {!draft.revision ? <div className="mb-5 flex flex-wrap gap-2 [&_button[aria-pressed=true]]:border-action [&_button[aria-pressed=true]]:bg-action-tint [&_button[aria-pressed=true]]:text-action-text">
            <Button variant="secondary" type="button" aria-pressed={draft.isLink && !draft.isFile} onClick={() => change({ isLink: true, isFile: false })}>粘贴链接</Button>
            <Button variant="secondary" type="button" aria-pressed={!draft.isLink && !draft.isFile} onClick={() => change({ isLink: false, isFile: false })}>写笔记</Button>
            <Button variant="secondary" type="button" aria-pressed={draft.isFile} onClick={() => change({ isLink: false, isFile: true })}>上传文件</Button></div> : null}
          <TextField label="资料标题" id="saved-title" value={draft.title} onChange={(e) => change({ title: e.target.value })} maxLength={160} required />
          {draft.isLink ? <TextField label="资料链接" id="saved-url" type="url" value={draft.url} onChange={(e) => change({ url: e.target.value })} maxLength={2048} required
            hint="保存链接不会自动抓取网页正文。" /> : null}
          {draft.revision > 0 && draft.isLink && safeResourceUrl(draft.url) ? <p className="m-0"><Button variant="link" asChild><a href={draft.url} target="_blank" rel="noopener noreferrer">在新标签页打开链接 ↗</a></Button></p> : null}
          <TextField label="分类（选填）" id="saved-category" value={draft.category} onChange={(e) => change({ category: e.target.value })} maxLength={48} list="saved-category-options" placeholder="例如：检索评估" />
          <datalist id="saved-category-options">{categories.filter((item) => item.name).map((item) => <option key={item.name} value={item.name} />)}</datalist>
          {draft.isFile && draft.fileAvailable ? <p className="p-3 text-13 text-ink-secondary [overflow-wrap:anywhere]">已保存附件：<strong>{draft.fileName}</strong> · 下载前会校验文件完整性。</p> : null}
          {draft.isFile && (!draft.revision || !draft.fileAvailable) ? <div className="my-5 grid gap-3 border-y border-line py-4">
            <label className="text-14 font-(--weight-section) text-ink" htmlFor="saved-file-input">选择 PDF、TXT 或 Markdown 文件</label>
            <input id="saved-file-input" type="file" accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown"
              className="min-h-(--touch-min) w-full font-inherit text-ink-secondary"
              onChange={(event) => { const selected = event.target.files?.[0] ?? null; setFile(selected); setFilePreview(null); setFileError(null); }} />
            <span className="text-12 text-ink-muted">单个文件最大 2 MB。保存前会检查文件类型并显示内容预览。</span>
            {file ? <div className="flex flex-wrap items-center justify-between gap-3 text-13 text-ink-secondary"><span>{file.name} · {(file.size / 1024).toFixed(1)} KB</span>
              <Button variant="secondary" type="button" disabled={filePreviewing} onClick={() => void previewFile()}>
                {filePreviewing ? "正在预览…" : "预览文件"}</Button></div> : null}
            {fileError ? <p className="m-0 text-12 text-danger" role="alert">{fileError}</p> : null}
            {filePreview ? <section className="min-w-0 border-y border-line py-3" aria-label="文件内容预览">
              <strong className="block text-13 [overflow-wrap:anywhere]">预览 · {filePreview.file_name} · {filePreview.file_size.toLocaleString()} 字节</strong>
              <pre className="mt-3 mb-0 max-h-[220px] overflow-auto whitespace-pre-wrap font-mono text-12 leading-[1.6] [overflow-wrap:anywhere]">{filePreview.preview_text || "文件可读取，但没有可显示的文字内容。"}</pre>
              {filePreview.preview_truncated ? <span className="mt-2 block text-12 text-ink-muted">仅显示前 4,000 个字符</span> : null}
            </section> : null}
          </div> : null}
          <TextAreaField label={draft.isLink || draft.isFile ? "备注（选填）" : "笔记内容"} id="saved-note" value={draft.note} onChange={(e) => change({ note: e.target.value })} maxLength={12000} rows={8} required={!draft.isLink && !draft.isFile} />
          <TextField label="标签（选填）" id="saved-tags" value={draft.tagsText} onChange={(e) => change({ tagsText: e.target.value })} maxLength={270} hint="以逗号或顿号分隔，最多8个。" />
          {draft.sourceVersionId ? <p className="text-12 text-ink-muted">已关联固定的任务引用版本。编辑备注不会改变引用内容。</p> : null}
        </fieldset>
      </form> : null}
    </SideDrawer>
    <ConfirmDialog open={removing !== null}
      title={removing && removing.length > 1 ? `移除所选的 ${removing.length} 项收藏？` : "移除这项收藏？"}
      confirmLabel="移除收藏" danger busy={saving}
      onConfirm={() => void remove()} onClose={() => { if (!busy.current) setRemoving(null); }}>
      {removing && removing.length > 1
        ? <ul className="m-0 max-h-[160px] overflow-auto pl-6 [overflow-wrap:anywhere]">{removing.map((row) => <li key={row.id}>{row.title}</li>)}</ul>
        : <p>{removing?.[0].title}</p>}
      <p>原始资料和历史报告中的引用会保留。</p>
      {removeError ? <ErrorNotice title="尚未移除">{removeError}</ErrorNotice> : null}
    </ConfirmDialog>
    <ConfirmDialog open={deletingFile !== null} title="删除这个附件？" confirmLabel="删除附件" danger busy={saving}
      onConfirm={() => void deleteFile()} onClose={() => { if (!busy.current) setDeletingFile(null); }}>
      <p>{deletingFile?.file_name}</p><p>只会删除文件内容，收藏条目、标题、备注和历史引用会保留。</p>
      {deleteFileError ? <ErrorNotice title="附件尚未删除">{deleteFileError}</ErrorNotice> : null}
    </ConfirmDialog>
    {confirmDialog}
  </div>;
}
