import { Button } from "../ui/shadcn";
import Icon from "../ui/icon";
import { safeResourceUrl, type SavedResource } from "../../lib/saved-resources-api";

const ROW = "grid grid-cols-[minmax(0,1fr)_auto] content-start items-start gap-x-8 gap-y-2 border-b border-line-quiet py-4 last:border-b-0 max-md:grid-cols-[minmax(0,1fr)]";
/* 标题是这一行唯一的主入口，但它只有 22px 高，比 WCAG 2.5.8 的 24px 下限还矮，
   长标题换行后更难点中。给到 28px 的最小高度，不改变它与下面元信息的间距。 */
const TITLE = "min-h-7 cursor-pointer border-0 bg-transparent p-0 text-left text-15 font-(--weight-section) leading-[1.4] text-ink [overflow-wrap:anywhere] hover:text-action-hover hover:underline";
const META = "m-0 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-12 text-ink-muted [overflow-wrap:anywhere]";
/* 一行只保留「打开原文 / 编辑」两个常驻动作，
   文件与发布类的低频操作收进「更多」，避免每条收藏平铺一排按钮。 */
/* 「更多」和同一行的「打开原文」「编辑」是同一种东西——可以点的控件。
   原来只是一行没有边界的灰字，夹在两个有边界的按钮中间，读起来像说明文字；
   高度也差 2px，三个控件不在一条基线上。改成与 sm 按钮同高、同边框，并带一个箭头表示"会展开"。 */
const MENU_SUMMARY = "flex h-(--control-h-sm) cursor-pointer list-none items-center gap-1 rounded-control border border-line-strong bg-paper px-2 text-12 font-(--weight-control) text-ink transition-colors hover:border-action hover:text-action-text [&::-webkit-details-marker]:hidden";
const MENU_ITEM = "cursor-pointer rounded-control px-3 py-2 text-left text-12 text-ink hover:bg-surface-muted disabled:opacity-50";
const MENU_ITEM_DANGER = "cursor-pointer rounded-control px-3 py-2 text-left text-12 text-danger hover:bg-danger-tint disabled:opacity-50";

function hostOf(url: string): string {
  try { return new URL(url).hostname; } catch { return url; }
}

export function githubRepositoryOf(url: string | null): string | null {
  if (!url) return null;
  const match = /^https:\/\/github\.com\/([A-Za-z0-9-]{1,100}\/[A-Za-z0-9_.-]{1,100})\/?$/.exec(url);
  return match ? match[1]! : null;
}

export default function SavedList({ rows, onOpen, onRemove, onDownloadFile, onDeleteFile, onReplaceFile, onPublish, publishing, selectedIds, onToggleSelection }: {
  rows: SavedResource[]; onOpen: (row: SavedResource) => void; onRemove: (row: SavedResource) => void;
  onDownloadFile: (row: SavedResource) => void; onDeleteFile: (row: SavedResource) => void;
  onReplaceFile: (row: SavedResource) => void;
  onPublish?: (row: SavedResource) => void; publishing?: string | null;
  selectedIds: string[] | null;
  onToggleSelection: (row: SavedResource) => void;
}) {
  return <ul className="m-0 list-none p-0">{rows.map((row) => {
    const kind = row.file_name ? "文件" : row.url ? "链接" : "笔记";
    const origin = row.source_version_id ? null : row.file_name ? "我上传的" : row.url ? "我添加的" : "我写的";
    const link = row.url && safeResourceUrl(row.url) ? row.url : null;
    const host = row.url ? hostOf(row.url) : null;
    return <li key={row.id} className={ROW}>
      <div className="grid min-w-0 gap-1.5">
        <div className="flex min-w-0 items-start gap-2.5">
          {selectedIds !== null ? <label className="flex flex-none cursor-pointer items-center gap-1.5 pt-0.5 text-12 text-ink-secondary">
            <input type="checkbox" aria-label={"选择收藏：" + row.title} checked={selectedIds.includes(row.id)}
              className="size-[16px] accent-(--color-action)"
              disabled={row.file_available} onChange={() => onToggleSelection(row)} />
            {row.file_available ? <span className="text-ink-muted">先删文件</span> : null}
          </label> : null}
          <button className={TITLE} type="button" onClick={() => onOpen(row)}>{row.title}</button>
        </div>
        <p className={META}>
          <span className="rounded-[3px] border border-line px-1.5 py-px text-11 text-ink-secondary">{kind}</span>
          {row.file_name ? <span className="[overflow-wrap:anywhere]">{row.file_name}{row.file_available ? "" : " · 文件已删除"}</span> :
            host ? <span>{host}</span> : null}
          {row.category ? <span>{row.category}</span> : null}
          {origin ? <span>{origin}</span> : null}
          {row.tags.length ? <span>{row.tags.join(" · ")}</span> : null}
          {/* 这是状态说明而不是入口。蓝色在本产品里只表示"可以点"，之前用 text-action-text
              让它看上去像链接，实际点不动。改用与左侧类型标签相同的描边标签样式。 */}
          {row.source_version_id ? <span className="rounded-[3px] border border-line px-1.5 py-px text-11 text-ink-secondary">报告可引用</span> : null}
        </p>
        {row.note ? <p className="m-0 line-clamp-2 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{row.note}</p> : null}
      </div>
      <div className="flex flex-none flex-wrap items-center justify-end gap-x-2 gap-y-2 self-center max-md:justify-start">
        {link ? <Button variant="quiet" size="sm" asChild><a href={link} target="_blank" rel="noopener noreferrer">打开原文</a></Button> : null}
        <Button variant="secondary" size="sm" type="button" onClick={() => onOpen(row)} aria-label={"编辑收藏：" + row.title}>编辑</Button>
        <details className="group relative">
          <summary className={MENU_SUMMARY}>更多<Icon name="chevron" size={12} className="rotate-90 text-ink-muted" /></summary>
          <div className="absolute right-0 z-10 mt-1 flex min-w-44 flex-col rounded-control border border-line bg-paper p-1 shadow-(--shadow-float)">
            {row.file_available ? <button type="button" className={MENU_ITEM} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); onDownloadFile(row); }}>下载文件</button> : null}
            {row.file_available ? <button type="button" className={MENU_ITEM} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); onDeleteFile(row); }}>删除文件</button> : null}
            {row.file_name && !row.file_available ? <button type="button" className={MENU_ITEM} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); onReplaceFile(row); }}>重新上传</button> : null}
            {onPublish && !row.source_version_id && githubRepositoryOf(row.url) ? <button type="button" className={MENU_ITEM} disabled={publishing !== null} onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); onPublish(row); }}>{publishing === row.id ? "正在保存…" : "存为可引用资料"}</button> : null}
            <button type="button" className={MENU_ITEM_DANGER} disabled={row.file_available} title={row.file_available ? "请先单独删除文件" : undefined}
              onClick={(event) => { event.currentTarget.closest("details")?.removeAttribute("open"); onRemove(row); }} aria-label={"移除收藏：" + row.title}>移除</button>
          </div>
        </details>
      </div>
    </li>;
  })}</ul>;
}
