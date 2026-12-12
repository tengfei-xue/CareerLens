import { Button } from "../ui/shadcn";
import { safeResourceUrl, type SavedResource } from "../../lib/saved-resources-api";

const ROW = "grid grid-cols-[minmax(0,1fr)_auto] content-start items-start gap-x-8 gap-y-2 border-b border-line-quiet py-4 last:border-b-0 max-md:grid-cols-[minmax(0,1fr)]";
const TITLE = "cursor-pointer border-0 bg-transparent p-0 text-left text-15 font-(--weight-section) leading-[1.4] text-ink [overflow-wrap:anywhere] hover:text-action hover:underline";
const META = "m-0 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-12 text-ink-muted [overflow-wrap:anywhere]";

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
          {row.source_version_id ? <span className="text-action-text">报告可引用</span> : null}
        </p>
        {row.note ? <p className="m-0 line-clamp-2 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{row.note}</p> : null}
      </div>
      <div className="flex flex-none flex-wrap items-center justify-end gap-x-2 gap-y-2 self-center max-md:justify-start">
        {link ? <Button variant="quiet" size="sm" asChild><a href={link} target="_blank" rel="noopener noreferrer">打开原文</a></Button> : null}
        {row.file_available ? <Button variant="quiet" size="sm" type="button" onClick={() => onDownloadFile(row)} aria-label={"下载文件：" + row.title}>下载</Button> : null}
        <Button variant="secondary" size="sm" type="button" onClick={() => onOpen(row)} aria-label={"编辑收藏：" + row.title}>编辑</Button>
        {row.file_available ? <Button variant="quiet" size="sm" type="button" onClick={() => onDeleteFile(row)} aria-label={"删除文件：" + row.title}>删除文件</Button> : null}
        {row.file_name && !row.file_available ? <Button variant="quiet" size="sm" type="button" onClick={() => onReplaceFile(row)} aria-label={"重新上传文件：" + row.title}>重新上传</Button> : null}
        {onPublish && !row.source_version_id && githubRepositoryOf(row.url) ? <Button variant="secondary" size="sm" type="button"
          disabled={publishing !== null} aria-busy={publishing === row.id}
          onClick={() => onPublish(row)}>{publishing === row.id ? "正在保存…" : "存为可引用资料"}</Button> : null}
        <Button variant="quiet" size="sm" type="button" disabled={row.file_available} title={row.file_available ? "请先单独删除文件" : undefined}
          onClick={() => onRemove(row)} aria-label={"移除收藏：" + row.title}>移除</Button>
      </div>
    </li>;
  })}</ul>;
}
