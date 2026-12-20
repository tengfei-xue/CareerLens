"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { fetchCitationSources, type CitationSourceGroup } from "../../lib/research-api";
import { locatorEntries } from "../../lib/report-view";
import {
  deleteSavedResourceFile, downloadSavedResourceFile, fetchSavedResources, removeResource,
  resourceErrorMessage, safeResourceUrl, saveResource, type SavedResource,
} from "../../lib/saved-resources-api";
import { cn } from "../ui/lib/utils";
import SourcesDrawer, { SourcesConfirmModal } from "./sources-dialog";
import SourcesMarkdown from "./sources-markdown";
import { useSourcesWorkspace } from "./sources-context";
import {
  BTN_SECONDARY_SM, BTN_TEXT, BTN_TEXT_DANGER, EMPTY, ROW, ROW_ACTIONS, ROW_META, ROW_TITLE, SEARCH_INPUT,
  SELECT, SELECT_ARROW, TAG_BLUE, TAG_RED,
} from "./sources-surface";

type SourceFilter = "all" | "manual" | "discover" | "report";
type ReportRow = { key: string; title: string; link: string | null; chunks: number; tasks: number; sourceId: string; versionId: string };
type PreviewState =
  | { row: SavedResource; status: "loading" }
  | { row: SavedResource; status: "ready"; body: { kind: "markdown" | "text" | "pdf"; text: string; download: string | null } }
  | { row: SavedResource; status: "error"; message: string };

const PAGE_SIZE = 50;

function hostOf(url: string): string {
  try { return new URL(url).hostname; } catch { return url; }
}
function kindOf(row: SavedResource): string {
  return row.file_name ? "文件" : row.url ? "链接" : "笔记";
}
function dateLabel(value: string): string {
  const date = new Date(value);
  return Number.isFinite(date.getTime())
    ? date.toLocaleDateString("zh-CN", { month: "long", day: "numeric" })
    : value.slice(0, 10);
}

export default function SavedPanel() {
  const { roleId, savedRefresh, refreshSaved, showToast } = useSourcesWorkspace();
  const [page, setPage] = useState<{ items: SavedResource[]; total: number; limit: number; offset: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState<SourceFilter>("all");
  const [offset, setOffset] = useState(0);
  const [reportRows, setReportRows] = useState<ReportRow[] | null>(null);
  const [reportNote, setReportNote] = useState<string | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set());
  const [failed, setFailed] = useState<ReadonlySet<string>>(() => new Set());
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const [pendingDelete, setPendingDelete] = useState<SavedResource[] | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const selectAll = useRef<HTMLInputElement>(null);
  const busy = useRef(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setListError(null);
    const timer = window.setTimeout(() => {
      void fetchSavedResources({ query, offset, limit: PAGE_SIZE, sort: "updated_desc" })
        .then((result) => { if (active) setPage(result); })
        .catch(() => { if (active) setListError("暂时无法读取收藏，请重试。"); })
        .finally(() => { if (active) setLoading(false); });
    }, 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [query, offset, savedRefresh]);

  /* 报告引用汇总：真实的 /v1/research-results/citation-sources。
     它决定哪些收藏条目带「来自报告」标记，以及哪些报告引用资料还没被收藏。 */
  useEffect(() => {
    let active = true;
    setReportRows(null);
    setReportNote(null);
    void fetchCitationSources(roleId).then((summary) => {
      if (!active) return;
      const { reports_scanned: scanned, reports_unreadable: unreadable, truncated } = summary;
      setReportRows(summary.items.map((item: CitationSourceGroup) => {
        const locator = locatorEntries(item.locator_json);
        return {
          key: `${item.source_id}|${item.source_version_id}`,
          title: item.file,
          link: locator.find((entry) => entry.label === "源码链接")?.href ?? null,
          chunks: item.citation_count,
          tasks: item.tasks.length,
          sourceId: item.source_id,
          versionId: item.source_version_id,
        };
      }));
      if (unreadable > 0) setReportNote(scanned === 0 ? "暂时无法读取报告的引用。" : `有 ${unreadable} 份报告暂不可读，已显示成功读取的引用。`);
      else if (truncated) setReportNote("仅汇总了最近一部分报告的引用。");
    }).catch(() => {
      if (!active) return;
      setReportRows([]);
      setReportNote("暂时无法读取报告引用，「来自报告」筛选暂不可用。");
    });
    return () => { active = false; };
  }, [roleId, savedRefresh]);

  const reportKeys = useMemo(() => new Set((reportRows ?? []).map((row) => row.key)), [reportRows]);
  const fromReport = useCallback(
    (row: SavedResource) => row.source === "report" || (row.source_id !== null && row.source_version_id !== null && reportKeys.has(`${row.source_id}|${row.source_version_id}`)),
    [reportKeys],
  );
  const hasSourceEnum = useMemo(() => (page?.items ?? []).some((row) => row.source !== undefined), [page]);

  const savedRows = useMemo(() => {
    const rows = page?.items ?? [];
    if (source === "all") return rows;
    if (source === "report") return rows.filter(fromReport);
    return rows.filter((row) => row.source === source);
  }, [page, source, fromReport]);

  const unsavedReportRows = useMemo(() => {
    if (source !== "all" && source !== "report") return [];
    const savedVersions = new Set((page?.items ?? []).map((row) => `${row.source_id}|${row.source_version_id}`));
    return (reportRows ?? []).filter((row) => !savedVersions.has(row.key));
  }, [page, reportRows, source]);

  const selectableIds = useMemo(() => savedRows.map((row) => row.id), [savedRows]);
  const selectedInView = useMemo(() => selectableIds.filter((id) => selected.has(id)).length, [selectableIds, selected]);

  useEffect(() => {
    if (!selectAll.current) return;
    selectAll.current.indeterminate = selectedInView > 0 && selectedInView < selectableIds.length;
  }, [selectedInView, selectableIds.length]);

  function toggleAll(checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      for (const id of selectableIds) { if (checked) next.add(id); else next.delete(id); }
      return next;
    });
  }
  function toggleOne(id: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  }

  /* 删除走真实接口。带附件的条目后端要求先删附件再删资料，这里按顺序调用两步，
     任一步失败都如实报告，不假装成功。 */
  async function confirmDelete() {
    if (!pendingDelete || busy.current) return;
    busy.current = true; setDeleteBusy(true); setDeleteError(null);
    let removed = 0;
    let failure: unknown = null;
    try {
      for (const row of pendingDelete) {
        try {
          let revision = row.revision;
          if (row.file_available) {
            await deleteSavedResourceFile(row.id, revision);
            revision += 1;
          }
          await removeResource(row.id, revision);
          removed += 1;
        } catch (cause) { failure = cause; }
      }
      if (removed === pendingDelete.length) {
        setPendingDelete(null);
        setSelected(new Set());
        refreshSaved();
        showToast(pendingDelete.length > 1 ? `已删除 ${removed} 项` : "已删除");
      } else {
        setDeleteError(`已删除 ${removed} 项，其余 ${pendingDelete.length - removed} 项未删除成功。${resourceErrorMessage(failure)}`);
        refreshSaved();
      }
    } finally { busy.current = false; setDeleteBusy(false); }
  }

  const closePreview = useCallback(() => setPreview(null), []);

  async function openPreview(row: SavedResource) {
    setPreview({ row, status: "loading" });
    if (!row.file_name) {
      /* 没有附件的条目正文就是它的备注；备注为空时如实展示链接原文，不改写成摘要。 */
      setPreview({ row, status: "ready", body: { kind: "text", text: row.note || row.url || "", download: null } });
      return;
    }
    try {
      const result = await downloadSavedResourceFile(row.id);
      if (row.file_content_type === "application/pdf") {
        setPreview({ row, status: "ready", body: { kind: "pdf", text: "", download: URL.createObjectURL(result.blob) } });
      } else {
        const text = await result.blob.text();
        setPreview({
          row,
          status: "ready",
          body: { kind: row.file_content_type === "text/markdown" ? "markdown" : "text", text, download: null },
        });
      }
      setFailed((current) => { const next = new Set(current); next.delete(row.id); return next; });
    } catch (cause) {
      setFailed((current) => new Set(current).add(row.id));
      setPreview({ row, status: "error", message: cause instanceof Error ? cause.message : "暂时无法读取这份附件。" });
    }
  }

  async function saveReportRow(row: ReportRow) {
    if (!row.link || savingKey) return;
    setSavingKey(row.key);
    try {
      await saveResource(crypto.randomUUID(), {
        expected_revision: 0, title: row.title.slice(0, 160), url: row.link, category: "", note: "", tags: [],
        source_id: row.sourceId, source_version_id: row.versionId,
      });
      refreshSaved();
      showToast("已加入我的收藏");
    } catch (cause) {
      showToast(resourceErrorMessage(cause));
    } finally { setSavingKey(null); }
  }

  const total = page?.total ?? 0;
  const showPager = Boolean(page && (page.offset > 0 || total > page.limit));

  return (
    <section aria-label="我的收藏">
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-slate-900/[0.08] py-3.5">
        <span className="relative inline-flex items-center">
          <select
            className={SELECT}
            value={source}
            aria-label="资料来源"
            onChange={(event) => setSource(event.target.value as SourceFilter)}
          >
            <option value="all">全部来源</option>
            <option value="manual" disabled={!hasSourceEnum}>手动添加</option>
            <option value="discover" disabled={!hasSourceEnum}>发现收藏</option>
            <option value="report">来自报告</option>
          </select>
          <svg className={SELECT_ARROW} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </span>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[#64748b]" aria-hidden="true" />
          <input
            type="search"
            className={cn(SEARCH_INPUT, "w-[220px]")}
            value={query}
            onChange={(event) => { setQuery(event.target.value.slice(0, 160)); setOffset(0); }}
            placeholder="搜索标题或内容"
            aria-label="搜索标题或内容"
          />
        </div>
      </div>

      {!hasSourceEnum && source === "all" ? (
        <p className="m-0 pt-2.5 text-[12px] text-[#64748b]">
          后端暂未返回来源分类，目前只能按「来自报告」筛选。
        </p>
      ) : null}
      {reportNote ? <p className="m-0 pt-2.5 text-[12px] text-[#64748b]" role="status">{reportNote}</p> : null}
      {listError ? (
        <p className="m-0 py-4 text-[13px] text-[#dc2626]" role="alert">
          {listError}
          <button type="button" className={cn(BTN_TEXT, "ml-2 text-[#0066ff]")} onClick={() => refreshSaved()}>重新读取</button>
        </p>
      ) : null}

      {savedRows.length || unsavedReportRows.length ? (
        <div className="flex items-center justify-between gap-3 border-b border-slate-900/[0.08] px-2 py-2.5 -mx-2 text-[12.5px] text-[#475569]">
          <label className="flex cursor-pointer items-center gap-2.5 select-none">
            <input
              ref={selectAll}
              type="checkbox"
              className="size-[15px] cursor-pointer accent-[#0066ff]"
              checked={selectableIds.length > 0 && selectedInView === selectableIds.length}
              disabled={!selectableIds.length}
              onChange={(event) => toggleAll(event.target.checked)}
            />
            <span className="tabular-nums">
              {selectedInView > 0 ? `已选 ${selectedInView} / ${selectableIds.length} 项` : `全选（共 ${selectableIds.length} 项）`}
            </span>
          </label>
          {selectedInView > 0 ? (
            <button
              type="button"
              className={BTN_TEXT_DANGER}
              onClick={() => {
                const rows = savedRows.filter((row) => selected.has(row.id));
                if (rows.length) { setDeleteError(null); setPendingDelete(rows); }
              }}
            >
              删除所选 ({selectedInView})
            </button>
          ) : null}
        </div>
      ) : null}

      {loading && !page ? <p className="m-0 py-6 text-[13px] text-[#64748b]" role="status">正在读取收藏…</p> : null}

      {savedRows.length ? (
        <ul className="m-0 list-none p-0">
          {savedRows.map((row) => (
            <li key={row.id} className={ROW}>
              <div className="flex min-w-0 flex-1 items-start gap-3">
                <input
                  type="checkbox"
                  className="mt-1 size-[15px] shrink-0 cursor-pointer accent-[#0066ff]"
                  checked={selected.has(row.id)}
                  onChange={(event) => toggleOne(row.id, event.target.checked)}
                  aria-label={`选择 ${row.title}`}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={ROW_TITLE}>{row.title}</span>
                    {fromReport(row) ? <span className={TAG_BLUE}>来自报告</span> : null}
                    {failed.has(row.id) ? <span className={TAG_RED}>读取失败</span> : null}
                  </div>
                  <div className={ROW_META}>
                    <span>{row.source === "manual" ? "手动添加" : row.source === "discover" ? "发现收藏" : kindOf(row)}</span>
                    <span aria-hidden="true">·</span>
                    <span className="[overflow-wrap:anywhere]">
                      {row.file_name
                        ? `${row.file_name}${row.file_available ? "" : " · 附件已删除"}`
                        : row.url ? hostOf(row.url) : "文字笔记"}
                    </span>
                    <span aria-hidden="true">·</span>
                    <span className="tabular-nums">{dateLabel(row.updated_at)}</span>
                  </div>
                </div>
              </div>
              <div className={ROW_ACTIONS}>
                <button type="button" className={BTN_TEXT} onClick={() => void openPreview(row)}>
                  {failed.has(row.id) ? "重试" : "预览"}
                </button>
                <button
                  type="button"
                  className={BTN_TEXT_DANGER}
                  onClick={() => { setDeleteError(null); setPendingDelete([row]); }}
                  aria-label={`删除 ${row.title}`}
                >
                  删除
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}

      {unsavedReportRows.length ? (
        <div>
          <p className="m-0 border-b border-slate-900/[0.08] py-2.5 text-[12px] text-[#64748b]">
            报告引用的资料 · 尚未收藏（{unsavedReportRows.length}）
          </p>
          <ul className="m-0 list-none p-0">
            {unsavedReportRows.map((row) => (
              <li key={row.key} className={ROW}>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={ROW_TITLE}>{row.title}</span>
                    <span className={TAG_BLUE}>来自报告</span>
                  </div>
                  <div className={ROW_META}>
                    <span className="tabular-nums">{row.chunks} 处引用</span>
                    <span aria-hidden="true">·</span>
                    <span className="tabular-nums">{row.tasks} 份报告</span>
                    {row.link ? null : (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>无原文链接，暂无法收藏</span>
                      </>
                    )}
                  </div>
                </div>
                <div className={ROW_ACTIONS}>
                  {row.link ? (
                    <>
                      <a className={cn(BTN_TEXT, "no-underline")} href={row.link} target="_blank" rel="noopener noreferrer">
                        打开原网页
                        <ExternalLink className="size-3" aria-hidden="true" />
                      </a>
                      <button type="button" className={BTN_SECONDARY_SM} disabled={savingKey !== null} onClick={() => void saveReportRow(row)}>
                        {savingKey === row.key ? "正在收藏…" : "收藏"}
                      </button>
                    </>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {!loading && !listError && !savedRows.length && !unsavedReportRows.length ? (
        <div className={EMPTY}>
          <p className="m-0">{query.trim() || source !== "all" ? "没有匹配的收藏资料" : "还没有收藏的资料"}</p>
        </div>
      ) : null}

      {showPager && page ? (
        <nav className="flex flex-wrap items-center justify-between gap-2.5 pt-4 pb-1 text-[12.5px] text-[#64748b]" aria-label="分页">
          <span className="tabular-nums">共 {total} 条 · 第 {Math.floor(page.offset / page.limit) + 1} / {Math.max(1, Math.ceil(total / page.limit))} 页</span>
          <div className="flex items-center gap-1.5">
            <button type="button" className={BTN_SECONDARY_SM} disabled={loading || page.offset === 0} onClick={() => setOffset(Math.max(0, page.offset - page.limit))}>上一页</button>
            <button type="button" className={BTN_SECONDARY_SM} disabled={loading || page.offset + page.limit >= total} onClick={() => setOffset(page.offset + page.limit)}>下一页</button>
          </div>
        </nav>
      ) : null}

      <SourcesDrawer
        open={preview !== null}
        title={preview?.row.title ?? ""}
        sub={preview ? `${kindOf(preview.row)} · ${dateLabel(preview.row.updated_at)}` : undefined}
        onClose={closePreview}
        footer={preview ? (
          <>
            {preview.row.url && safeResourceUrl(preview.row.url) ? (
              <a className={cn(BTN_SECONDARY_SM, "no-underline")} href={preview.row.url} target="_blank" rel="noopener noreferrer">
                打开原网页
                <ExternalLink className="size-3" aria-hidden="true" />
              </a>
            ) : <span />}
            <button type="button" className={BTN_SECONDARY_SM} onClick={closePreview}>关闭</button>
          </>
        ) : null}
      >
        {preview?.status === "loading" ? <p className="m-0 text-[13px] text-[#64748b]" role="status">正在读取内容…</p> : null}
        {preview?.status === "error" ? (
          <p className="m-0 text-[13.5px] leading-[1.6] text-[#475569]">{preview.message}</p>
        ) : null}
        {preview?.status === "ready" && preview.body.kind === "markdown" ? <SourcesMarkdown markdown={preview.body.text} /> : null}
        {preview?.status === "ready" && preview.body.kind === "text" ? (
          preview.body.text
            ? <p className="m-0 text-[13.5px] leading-[1.65] whitespace-pre-wrap text-[#1f2328] [overflow-wrap:anywhere]">{preview.body.text}</p>
            : <p className="m-0 text-[13.5px] text-[#475569]">这条资料没有可显示的正文。</p>
        ) : null}
        {preview?.status === "ready" && preview.body.kind === "pdf" ? (
          <div className="grid gap-3">
            <p className="m-0 text-[13.5px] leading-[1.6] text-[#475569]">PDF 附件无法在页面内预览，可以下载后查看。</p>
            {preview.body.download ? (
              <a className={cn(BTN_SECONDARY_SM, "w-fit no-underline")} href={preview.body.download} download={preview.row.file_name ?? undefined}>下载附件</a>
            ) : null}
          </div>
        ) : null}
      </SourcesDrawer>

      <SourcesConfirmModal
        open={pendingDelete !== null}
        title={pendingDelete && pendingDelete.length > 1 ? `删除选中的 ${pendingDelete.length} 项？` : "删除这条资料？"}
        description={
          <>
            {pendingDelete && pendingDelete.length === 1
              ? <p className="m-0">确定删除「{pendingDelete[0].title}」吗？{pendingDelete[0].file_available ? "这条资料带有附件，删除会先删除附件。" : ""}</p>
              : <p className="m-0">删除后需要重新添加或收藏。带附件的条目会先删除附件。</p>}
            {deleteError ? <p className="m-0 mt-2 text-[#dc2626]" role="alert">{deleteError}</p> : null}
          </>
        }
        busy={deleteBusy}
        onConfirm={() => void confirmDelete()}
        onClose={() => { if (!deleteBusy) { setPendingDelete(null); setDeleteError(null); } }}
      />
    </section>
  );
}
