"use client";

import { use, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import PageHeader from "../../../components/ui/page-header";
import SideDrawer, { ConfirmDialog } from "../../../components/ui/overlays";
import { TextAreaField, TextField } from "../../../components/ui/form";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { FilterSelect, SearchInput } from "../../../components/ui/toolbar";
import LibraryTabs, { learningSelection, type LearningSearchParams } from "../../../components/sources/library-tabs";
import SavedList from "../../../components/sources/saved-list";
import { deleteSavedResourceFile, downloadSavedResourceFile, fetchSavedResource, fetchSavedResources,
  previewSavedResourceFile, removeResource, resourceErrorMessage, ResourceApiError, safeResourceUrl, saveResource,
  uploadSavedResourceFile, type ResourcePage, type ResourceSort, type SavedFilePreview, type SavedResource } from "../../../lib/saved-resources-api";
import "../sources.css";

type Draft = { id: string; revision: number; title: string; url: string; category: string; note: string;
  tagsText: string; isLink: boolean; isFile: boolean; fileName: string | null; fileAvailable: boolean;
  sourceId: string | null; sourceVersionId: string | null };

export default function SavedResourcesPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const { roleId, draftId } = learningSelection(use(searchParams));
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
  const busy = useRef(false);
  const original = useRef("");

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

  const closeDraft = useCallback(() => {
    if (busy.current) return;
    if (draft && (JSON.stringify(draft) !== original.current || file !== null) && !window.confirm("资料或附件尚未保存，确定放弃修改吗？")) return;
    setDraft(null);
    setFile(null); setFilePreview(null); setFileError(null);
  }, [draft, file]);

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
  function change(values: Partial<Draft>) { setDraft((current) => current ? { ...current, ...values } : current); }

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

  function loadLatestVersion() {
    if (!latestVersion || !draft || !window.confirm("载入最新版本会替换当前未保存的输入，确定继续吗？")) return;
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
          ? `已移除 ${confirmed} 项收藏，历史成果引用仍保留。`
          : "已移除收藏，历史成果引用不受影响。");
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
  const allCount = categories.reduce((sum, item) => sum + item.count, 0);

  return <>
    <PageHeader title="我的收藏" subtitle="整理面试准备中的链接、笔记和文件。" actions={
      <button className="btn btn-primary" type="button" onClick={() => open()}>添加资料</button>
    } />
    <LibraryTabs saved roleId={roleId} draftId={draftId} />
    {draftId ? <Link className="link-action" href={"/research/new?" + new URLSearchParams({ draftId })}>返回准备草案</Link> : null}
    <div className="saved-toolbar toolbar">
      <SearchInput value={query} onChange={(value) => { setQuery(value.slice(0, 160)); setOffset(0); }} placeholder="搜索收藏的资料" label="搜索收藏的资料" />
      <FilterSelect label="资料分类" value={category === undefined ? "all" : JSON.stringify(category)} onChange={(value) => { setCategory(value === "all" ? undefined : JSON.parse(value) as string); setOffset(0); }}
        options={[{ value: "all", label: "全部分类" }, ...categories.map((item) => ({ value: JSON.stringify(item.name), label: item.name || "未分类" }))]} />
      <FilterSelect label="资料类型" value={kind} onChange={(value) => { setKind(value as typeof kind); setOffset(0); }}
        options={[{ value: "", label: "全部类型" }, { value: "link", label: "链接" }, { value: "note", label: "笔记" }, { value: "file", label: "文件" }]} />
      <FilterSelect label="排序方式" value={sort} onChange={(value) => { setSort(value as ResourceSort); setOffset(0); }}
        options={[{ value: "updated_desc", label: "最近更新" }, { value: "title_asc", label: "标题升序" }, { value: "title_desc", label: "标题降序" }]} />
      <label className="saved-tag-filter"><span>按标签筛选</span><input aria-label="按标签筛选" value={tag}
        onChange={(event) => { setTag(event.target.value.slice(0, 32)); setOffset(0); }}
        maxLength={32} placeholder="输入标签" /></label>
      <span className="toolbar-spacer" />
      <button className="btn btn-secondary" type="button" onClick={() => open(undefined, false, true)}>上传文件</button>
      <button className="btn btn-ghost" type="button" onClick={() => open(undefined, false)}>写笔记</button>
    </div>
    <p className="saved-notice" role="status" aria-live="polite">{loading ? "正在更新收藏…" : notice}</p>
    {listError ? <ErrorNotice title="收藏暂时无法更新">{listError}<button className="link-action" type="button" onClick={() => setRefresh((value) => value + 1)}>重新读取</button></ErrorNotice> : null}
    <section className="saved-workspace" aria-label="我的收藏" aria-busy={loading}>
      <aside className="saved-categories" aria-label="收藏分类">
        <button type="button" className={category === undefined ? "is-active" : ""} aria-pressed={category === undefined}
          onClick={() => { setCategory(undefined); setOffset(0); }}><span>全部收藏</span><span>{page ? allCount : "—"}</span></button>
        {categories.map((item) => <button type="button" key={item.name} className={category === item.name ? "is-active" : ""} aria-pressed={category === item.name}
          onClick={() => { setCategory(item.name); setOffset(0); }}><span>{item.name || "未分类"}</span><span>{item.count}</span></button>)}
      </aside>
      <div className="saved-main">
        {page === null && loading ? <LoadingRegion label="正在读取你的收藏…" /> : null}
        {page?.items.length ? <>
          <div className="saved-batch-toolbar">
            <button className="btn btn-secondary btn-sm" type="button" aria-pressed={selectedIds !== null}
              disabled={loading || Boolean(listError) || saving}
              onClick={() => setSelectedIds((current) => current === null ? [] : null)}>
              {selectedIds === null ? "批量管理" : "退出批量管理"}
            </button>
            {selectedIds !== null ? <>
              <span className="tiny muted" aria-live="polite">本页已选 {selectedRows.length} 项</span>
              <button className="btn btn-secondary btn-sm" type="button"
                disabled={!selectedRows.length || loading || Boolean(listError) || saving}
                onClick={() => confirmRemoval(selectedRows)}>移除所选收藏</button>
            </> : null}
          </div>
          <SavedList rows={page.items} onOpen={open}
          selectedIds={selectedIds} onToggleSelection={toggleSelection}
          onRemove={(row) => confirmRemoval([row])} onDownloadFile={(row) => void downloadFile(row)}
          onDeleteFile={(row) => { setDeleteFileError(null); setDeletingFile(row); }}
          onReplaceFile={(row) => open(row, false, true)} />
        </> : null}
        {page && !page.items.length && !loading && !listError ? <EmptyState title={query || category !== undefined || kind || tag ? "没有找到匹配的资料" : "把有用的资料留在这里"}
          actions={query || category !== undefined || kind || tag ? <button className="btn btn-secondary" type="button" onClick={() => { setQuery(""); setCategory(undefined); setKind(""); setTag(""); setOffset(0); }}>清除筛选</button>
            : <button className="btn btn-primary" type="button" onClick={() => open()}>添加第一个链接</button>}>
          {query || category !== undefined || kind || tag ? "试试其他关键词、标签或分类。" : "添加一个链接，或写下项目排查和面试准备中的笔记。"}
        </EmptyState> : null}
        {page && (offset > 0 || page.total > page.limit) ? <div className="saved-pagination">
          <span className="tiny muted">共 {page.total} 项 · 第 {Math.floor(offset / page.limit) + 1} 页</span>
          <button className="btn btn-secondary" type="button" disabled={loading || offset === 0} onClick={() => setOffset(Math.max(0, offset - page.limit))}>上一页</button>
          <button className="btn btn-secondary" type="button" disabled={loading || offset + page.limit >= page.total || offset + page.limit > 10000} onClick={() => setOffset(offset + page.limit)}>下一页</button>
        </div> : null}
        <p className="saved-footnote">收藏不代表已学习；移除收藏不会改写历史成果的引用。</p>
      </div>
    </section>
    <SideDrawer open={draft !== null} title={draft?.revision ? "查看与编辑资料" : draft?.isFile ? "上传学习资料" : draft?.isLink ? "添加链接" : "写笔记"}
      caption="仅你可见 · 保存后可继续调整分类和备注" onClose={closeDraft}
      footer={<><button className="btn btn-secondary" type="button" disabled={saving} onClick={closeDraft}>取消</button>
        <button className="btn btn-primary" type="submit" form="saved-resource-form"
          disabled={saving || conflict || filePreviewing || Boolean(draft?.isFile &&
            (draft.revision === 0 || file !== null) && (!file || !filePreview))}>
          {saving ? "正在保存…" : draft?.isFile && draft.revision === 0 ? "保存文件" : "保存资料"}</button></>}>
      {draft ? <form id="saved-resource-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
        {error ? <ErrorNotice title="资料尚未保存">{error}</ErrorNotice> : null}
        {conflict ? <section className="saved-conflict-review" aria-label="版本冲突恢复">
          <h3>这份资料已在别处更新</h3>
          <p>你的草稿保留在编辑框中。先核对最新已保存版本，再选择如何继续。</p>
          {conflictLoading ? <p role="status">正在读取最新版本…</p> : null}
          {conflictLoadError ? <p role="alert">{conflictLoadError} <button className="link-action" type="button" onClick={() => void readConflictVersion(draft.id)}>重试读取</button></p> : null}
          {resourceRemoved ? <p role="alert">这份资料已从收藏中移除，当前草稿未丢失，也不能覆盖已移除的资料。</p> : null}
          {latestVersion ? <>
            <div className="saved-conflict-latest">
              <strong>最新已保存版本 · 第 {latestVersion.revision} 版</strong>
              <p><span>标题</span>{latestVersion.title}</p>
              {latestVersion.url ? <p><span>链接</span><bdi>{latestVersion.url}</bdi></p> : null}
              <p><span>分类</span>{latestVersion.category || "未分类"}</p>
              <p><span>备注 / 笔记</span>{latestVersion.note || "无"}</p>
              <p><span>标签</span>{latestVersion.tags.join("、") || "无"}</p>
            </div>
            <div className="saved-conflict-actions">
              <button className="btn btn-secondary" type="button" disabled={saving} onClick={loadLatestVersion}>载入最新内容</button>
              <button className="btn btn-primary" type="button" disabled={saving} onClick={keepDraftOnLatestVersion}>保留我的草稿并继续编辑</button>
            </div>
            <p className="tiny muted">选择保留草稿不会自动保存；下一次保存仍会检查最新版本。</p>
          </> : null}
        </section> : null}
        <fieldset disabled={saving || filePreviewing} className="saved-fields">
          {!draft.revision && !draft.isFile ? <div className="saved-kind"><button className="btn btn-secondary" type="button" aria-pressed={draft.isLink} onClick={() => change({ isLink: true })}>粘贴链接</button>
            <button className="btn btn-secondary" type="button" aria-pressed={!draft.isLink} onClick={() => change({ isLink: false })}>写笔记</button></div> : null}
          <TextField label="资料标题" id="saved-title" value={draft.title} onChange={(e) => change({ title: e.target.value })} maxLength={160} required />
          {draft.isLink ? <TextField label="资料链接" id="saved-url" type="url" value={draft.url} onChange={(e) => change({ url: e.target.value })} maxLength={2048} required
            hint="保存链接不会自动抓取网页正文。" /> : null}
          {draft.revision > 0 && draft.isLink && safeResourceUrl(draft.url) ? <p><a className="link-action" href={draft.url} target="_blank" rel="noopener noreferrer">在新标签页打开链接 ↗</a></p> : null}
          <TextField label="分类（选填）" id="saved-category" value={draft.category} onChange={(e) => change({ category: e.target.value })} maxLength={48} list="saved-category-options" placeholder="例如：检索评估" />
          <datalist id="saved-category-options">{categories.filter((item) => item.name).map((item) => <option key={item.name} value={item.name} />)}</datalist>
          {draft.isFile && draft.fileAvailable ? <p className="saved-file-current">已保存附件：<strong>{draft.fileName}</strong> · 下载前会校验文件完整性。</p> : null}
          {draft.isFile && (!draft.revision || !draft.fileAvailable) ? <div className="saved-file-upload">
            <label htmlFor="saved-file-input">选择 PDF、TXT 或 Markdown 文件</label>
            <input id="saved-file-input" type="file" accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown"
              onChange={(event) => { const selected = event.target.files?.[0] ?? null; setFile(selected); setFilePreview(null); setFileError(null); }} />
            <span className="tiny muted">单个文件最大 2 MB。保存前会检查文件类型并显示内容预览。</span>
            {file ? <div className="saved-file-selected"><span>{file.name} · {(file.size / 1024).toFixed(1)} KB</span>
              <button className="btn btn-secondary" type="button" disabled={filePreviewing} onClick={() => void previewFile()}>
                {filePreviewing ? "正在预览…" : "预览文件"}</button></div> : null}
            {fileError ? <p className="field-error" role="alert">{fileError}</p> : null}
            {filePreview ? <section className="saved-file-preview" aria-label="文件内容预览">
              <strong>预览 · {filePreview.file_name} · {filePreview.file_size.toLocaleString()} 字节</strong>
              <pre>{filePreview.preview_text || "文件可读取，但没有可显示的文字内容。"}</pre>
              {filePreview.preview_truncated ? <span className="tiny muted">仅显示前 4,000 个字符</span> : null}
            </section> : null}
          </div> : null}
          <TextAreaField label={draft.isLink || draft.isFile ? "备注（选填）" : "笔记内容"} id="saved-note" value={draft.note} onChange={(e) => change({ note: e.target.value })} maxLength={12000} rows={8} required={!draft.isLink && !draft.isFile} />
          <TextField label="标签（选填）" id="saved-tags" value={draft.tagsText} onChange={(e) => change({ tagsText: e.target.value })} maxLength={270} hint="以逗号或顿号分隔，最多8个。" />
          {draft.sourceVersionId ? <p className="tiny muted">已关联固定的任务引用版本。编辑备注不会改变引用内容。</p> : null}
        </fieldset>
      </form> : null}
    </SideDrawer>
    <ConfirmDialog open={removing !== null}
      title={removing && removing.length > 1 ? `移除所选的 ${removing.length} 项收藏？` : "移除这项收藏？"}
      confirmLabel="移除收藏" danger busy={saving}
      onConfirm={() => void remove()} onClose={() => { if (!busy.current) setRemoving(null); }}>
      {removing && removing.length > 1
        ? <ul className="saved-remove-selection">{removing.map((row) => <li key={row.id}>{row.title}</li>)}</ul>
        : <p>{removing?.[0].title}</p>}
      <p>原始资料和历史成果中的引用会保留。</p>
      {removeError ? <ErrorNotice title="尚未移除">{removeError}</ErrorNotice> : null}
    </ConfirmDialog>
    <ConfirmDialog open={deletingFile !== null} title="删除这个附件？" confirmLabel="删除附件" danger busy={saving}
      onConfirm={() => void deleteFile()} onClose={() => { if (!busy.current) setDeletingFile(null); }}>
      <p>{deletingFile?.file_name}</p><p>只会删除文件内容，收藏条目、标题、备注和历史引用会保留。</p>
      {deleteFileError ? <ErrorNotice title="附件尚未删除">{deleteFileError}</ErrorNotice> : null}
    </ConfirmDialog>
  </>;
}
