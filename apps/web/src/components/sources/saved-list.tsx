import { Button } from "../ui/shadcn";
import type { SavedResource } from "../../lib/saved-resources-api";

const TABLE_BASE = "w-full border-collapse text-left text-12 [&_th]:h-[38px] [&_th]:bg-surface-row [&_th]:px-3 [&_th]:border-b [&_th]:border-line [&_th]:text-ink-muted [&_th]:font-semibold [&_th]:whitespace-nowrap [&_td]:h-(--touch-min) [&_td]:border-b [&_td]:border-line-quiet [&_td]:px-3 [&_td]:py-2 [&_td]:text-ink-secondary [&_td]:align-middle [&_tbody_tr:last-child_td]:border-b-0 [&_tbody_tr:hover_td]:bg-surface-row";
const ROW_ACTIONS = "flex flex-wrap items-center gap-x-3 gap-y-2 max-lg:gap-x-4 [&>button]:h-auto";
const ROW_ACTION = "m-0 h-auto justify-start px-0";
const SAVED_TITLE = "inline-flex min-h-(--touch-min) cursor-pointer items-center border-0 bg-transparent p-0 text-left font-(--weight-section) text-ink [overflow-wrap:anywhere] hover:text-action-hover hover:underline";
const ROW_SUB = "mt-1 block text-12 text-ink-muted [overflow-wrap:anywhere]";
const NOTE_PREVIEW = "line-clamp-2 text-ink-secondary [overflow-wrap:anywhere] max-lg:inline";
const BATCH_SELECT = "flex w-fit min-h-(--touch-min) items-center gap-2";
const TABLE = "overflow-auto min-w-0 [&>table]:min-w-0 [&>table]:table-fixed [&>table_th:first-child]:w-[30%] [&>table_th:nth-child(2)]:w-[18%] [&>table_th:nth-child(3)]:w-[14%] [&>table_th:last-child]:w-[200px] [&>table_th:first-child]:pl-4 [&>table_td:first-child]:pl-4 [&>table_th:last-child]:pr-4 [&>table_td:last-child]:pr-4 [&>table_th]:max-lg:whitespace-normal [&>table_th]:max-lg:bg-transparent [&>table_th]:max-lg:px-0 [&>table_th]:max-lg:pt-3 [&>table_th]:max-lg:pb-1 [&>table_th]:max-lg:h-auto [&>table_td]:max-lg:h-auto [&>table_td]:max-lg:px-0 [&>table_td]:max-lg:py-1 [&>table_td]:max-lg:border-0 [&>table_td]:max-lg:whitespace-normal [&>table_td]:align-top [&>table_td]:text-14 [&>table_td]:[overflow-wrap:anywhere] max-lg:[&>table_thead]:absolute max-lg:[&>table_thead]:h-px max-lg:[&>table_thead]:w-px max-lg:[&>table_thead]:overflow-hidden max-lg:[&>table_thead]:[clip-path:inset(50%)] max-lg:[&_table]:block max-lg:[&_table_tbody]:block max-lg:[&_table_tbody_tr]:block max-lg:[&_table_tbody_tr]:w-full max-lg:[&_table_tbody_tr]:border-b max-lg:[&_table_tbody_tr]:border-line max-lg:[&_table_tbody_tr]:p-4 max-lg:[&_table_tbody_td]:block max-lg:[&_table_tbody_td]:h-auto max-lg:[&_table_tbody_td]:border-0 max-lg:[&_table_tbody_td]:px-0 max-lg:[&_table_tbody_td]:py-1 max-lg:[&_table_tbody_td[data-label]]:before:mr-1 max-lg:[&_table_tbody_td[data-label]]:before:text-ink-secondary max-lg:[&_table_tbody_td[data-label]]:before:content-[attr(data-label)_'：']";

export default function SavedList({ rows, onOpen, onRemove, onDownloadFile, onDeleteFile, onReplaceFile, selectedIds, onToggleSelection }: {
  rows: SavedResource[]; onOpen: (row: SavedResource) => void; onRemove: (row: SavedResource) => void;
  onDownloadFile: (row: SavedResource) => void; onDeleteFile: (row: SavedResource) => void;
  onReplaceFile: (row: SavedResource) => void;
  selectedIds: string[] | null;
  onToggleSelection: (row: SavedResource) => void;
}) {
  return <div className={TABLE}><table className={TABLE_BASE}>
    <thead><tr><th scope="col">资料</th><th scope="col">添加方式</th><th scope="col">分类</th><th scope="col">备注</th><th scope="col">操作</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id}>
      <td>{selectedIds !== null ? <label className={BATCH_SELECT}>
          <input type="checkbox" aria-label={"选择收藏：" + row.title} checked={selectedIds.includes(row.id)}
            className="size-[18px] accent-(--color-action)"
            disabled={row.file_available} onChange={() => onToggleSelection(row)} />
          <span>{row.file_available ? "先删除附件" : "选择"}</span>
        </label> : null}
        <button className={SAVED_TITLE} type="button" onClick={() => onOpen(row)}>{row.title}</button>
        <span className={ROW_SUB}>{row.file_name ? "文件 · " + row.file_name : row.url ? new URL(row.url).hostname : "我的笔记"}</span>
        {row.tags.length ? <span className={ROW_SUB}>{row.tags.join(" · ")}</span> : null}
      </td>
      <td data-label="添加方式">{row.source_version_id ? "来自任务引用" : row.file_name ? "我上传的文件" : row.url ? "我添加的链接" : "我写的笔记"}</td>
      <td data-label="分类">{row.category || "未分类"}</td>
      <td data-label="备注"><span className={NOTE_PREVIEW}>{row.note || "—"}</span></td>
      <td className={ROW_ACTIONS}>
        <Button variant="link" className={ROW_ACTION} type="button" onClick={() => onOpen(row)} aria-label={"查看与编辑：" + row.title}>查看</Button>
        {row.file_available ? <Button variant="link" className={ROW_ACTION} type="button" onClick={() => onDownloadFile(row)} aria-label={"下载文件：" + row.title}>下载</Button> : null}
        {row.file_available ? <Button variant="link" className={ROW_ACTION} type="button" onClick={() => onDeleteFile(row)} aria-label={"删除文件：" + row.title}>删除文件</Button> : null}
        {row.file_name && !row.file_available ? <Button variant="link" className={ROW_ACTION} type="button" onClick={() => onReplaceFile(row)} aria-label={"重新上传文件：" + row.title}>重新上传</Button> : null}
        <Button variant="link" className={ROW_ACTION} type="button" disabled={row.file_available} title={row.file_available ? "请先单独删除文件" : undefined}
          onClick={() => onRemove(row)} aria-label={"移除收藏：" + row.title}>{row.file_available ? "先删文件" : "移除"}</Button>
      </td>
    </tr>)}</tbody>
  </table></div>;
}
