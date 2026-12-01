import type { SavedResource } from "../../lib/saved-resources-api";

const ROW_ACTIONS = "flex flex-wrap items-center gap-x-3 gap-y-2 max-lg:gap-x-4";
const ROW_ACTION = "link-action m-0";
const SAVED_TITLE = "inline-flex min-h-(--touch-min) cursor-pointer items-center border-0 bg-transparent p-0 text-left font-(--weight-section) text-ink [overflow-wrap:anywhere] hover:text-action-hover hover:underline";
const NOTE_PREVIEW = "line-clamp-2 text-ink-secondary [overflow-wrap:anywhere] max-lg:inline";
const BATCH_SELECT = "flex w-fit min-h-(--touch-min) items-center gap-2";
const TABLE = "saved-table table-wrap min-w-0 [&>table]:min-w-0 [&>table]:table-fixed [&>table_th:first-child]:w-[30%] [&>table_th:nth-child(2)]:w-[18%] [&>table_th:nth-child(3)]:w-[14%] [&>table_th:last-child]:w-[200px] [&>table_th:first-child]:pl-4 [&>table_td:first-child]:pl-4 [&>table_th:last-child]:pr-4 [&>table_td:last-child]:pr-4 [&>table_td]:align-top [&>table_td]:text-14 [&>table_td]:[overflow-wrap:anywhere] max-lg:[&>table_thead]:absolute max-lg:[&>table_thead]:h-px max-lg:[&>table_thead]:w-px max-lg:[&>table_thead]:overflow-hidden max-lg:[&>table_thead]:[clip-path:inset(50%)] max-lg:[&_table]:block max-lg:[&_table_tbody]:block max-lg:[&_table_tbody_tr]:block max-lg:[&_table_tbody_tr]:w-full max-lg:[&_table_tbody_tr]:border-b max-lg:[&_table_tbody_tr]:border-line max-lg:[&_table_tbody_tr]:p-4 max-lg:[&_table_tbody_td]:block max-lg:[&_table_tbody_td]:h-auto max-lg:[&_table_tbody_td]:border-0 max-lg:[&_table_tbody_td]:px-0 max-lg:[&_table_tbody_td]:py-1 max-lg:[&_table_tbody_td[data-label]]:before:mr-1 max-lg:[&_table_tbody_td[data-label]]:before:text-ink-secondary max-lg:[&_table_tbody_td[data-label]]:before:content-[attr(data-label)_'：']";

export default function SavedList({ rows, onOpen, onRemove, onDownloadFile, onDeleteFile, onReplaceFile, selectedIds, onToggleSelection }: {
  rows: SavedResource[]; onOpen: (row: SavedResource) => void; onRemove: (row: SavedResource) => void;
  onDownloadFile: (row: SavedResource) => void; onDeleteFile: (row: SavedResource) => void;
  onReplaceFile: (row: SavedResource) => void;
  selectedIds: string[] | null;
  onToggleSelection: (row: SavedResource) => void;
}) {
  return <div className={TABLE}><table className="data">
    <thead><tr><th scope="col">资料</th><th scope="col">添加方式</th><th scope="col">分类</th><th scope="col">备注</th><th scope="col">操作</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id}>
      <td>{selectedIds !== null ? <label className={BATCH_SELECT}>
          <input type="checkbox" aria-label={"选择收藏：" + row.title} checked={selectedIds.includes(row.id)}
            className="size-[18px] accent-(--color-action)"
            disabled={row.file_available} onChange={() => onToggleSelection(row)} />
          <span>{row.file_available ? "先删除附件" : "选择"}</span>
        </label> : null}
        <button className={SAVED_TITLE} type="button" onClick={() => onOpen(row)}>{row.title}</button>
        <span className="row-sub">{row.file_name ? "文件 · " + row.file_name : row.url ? new URL(row.url).hostname : "我的笔记"}</span>
        {row.tags.length ? <span className="row-sub">{row.tags.join(" · ")}</span> : null}
      </td>
      <td data-label="添加方式">{row.source_version_id ? "来自任务引用" : row.file_name ? "我上传的文件" : row.url ? "我添加的链接" : "我写的笔记"}</td>
      <td data-label="分类">{row.category || "未分类"}</td>
      <td data-label="备注"><span className={NOTE_PREVIEW}>{row.note || "—"}</span></td>
      <td className={ROW_ACTIONS}>
        <button className={ROW_ACTION} type="button" onClick={() => onOpen(row)} aria-label={"查看与编辑：" + row.title}>查看</button>
        {row.file_available ? <button className={ROW_ACTION} type="button" onClick={() => onDownloadFile(row)} aria-label={"下载文件：" + row.title}>下载</button> : null}
        {row.file_available ? <button className={ROW_ACTION} type="button" onClick={() => onDeleteFile(row)} aria-label={"删除文件：" + row.title}>删除文件</button> : null}
        {row.file_name && !row.file_available ? <button className={ROW_ACTION} type="button" onClick={() => onReplaceFile(row)} aria-label={"重新上传文件：" + row.title}>重新上传</button> : null}
        <button className={ROW_ACTION} type="button" disabled={row.file_available} title={row.file_available ? "请先单独删除文件" : undefined}
          onClick={() => onRemove(row)} aria-label={"移除收藏：" + row.title}>{row.file_available ? "先删文件" : "移除"}</button>
      </td>
    </tr>)}</tbody>
  </table></div>;
}
